#!/usr/bin/env python3
"""
텔레그램 전용 프로세스: getUpdates 폴링 + SQLite 브리지(ai_worker) + 아웃바운드 폴링.
일반 대화는 브리지·그래프로, 명시적 ``/rag 질문`` 은 Phase 3.0 ``rag_engine``(Chroma+Ollama) 백그라운드 워커로 처리합니다.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

import telebot
from telebot.types import ReplyKeyboardRemove

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
_TBOT_DIR = Path(__file__).resolve().parent

from core.bridge.agent_bridge_queue import (
    bump_chat_thread,
    clear_approval_session,
    effective_graph_thread_id,
    enqueue_job,
    fetch_outbound_for_receiver,
    get_approval_session,
    get_job,
    init_bridge_db,
    mark_approval_sent,
    mark_delivered,
)
from core.config.agent_config import (
    ALLOWED_CHAT_ID,
    BACKFILL_LOG_PATH,
    LLM_DEBATE_TELEGRAM_LOG_PATH,
    PROJECT_ROOT,
    TELEGRAM_TOKEN,
)
from apps.telegram_bot.agent_telegram import (
    CANCEL_RESTART_CMDS,
    linkify_arxiv_html,
    main_keyboard,
    no_link_preview,
    safe_telegram_edit,
    safe_telegram_send,
    strip_wake_word,
)
from core.bridge import progress
from apps.telegram_bot import answer_feedback, rag_engine
from apps.telegram_bot.paper_list_light import list_stored_papers_text as papers_list_stdlib


def _call_with_retry(fn, waits=(2, 4, 8), sleep=time.sleep):
    """``fn()`` 이 실패하면 ``waits`` 초 간격으로 다시 부른다(마지막 실패는 그대로 올린다).
    12-09 17:29 재시작 때 delete_webhook 이 TLS 연결 재설정 한 번으로 receiver 를 죽였다(launchd KeepAlive 꺼짐)."""
    for w in waits:
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 — 네트워크 오류 종류가 여럿이다
            print(f"[receiver] 시작 요청 실패, {w}s 뒤 다시: {type(e).__name__}: {str(e)[:120]}", flush=True)
            sleep(w)
    return fn()


def _acquire_receiver_lock():
    if sys.platform == "win32":
        return None
    import fcntl

    path = PROJECT_ROOT / ".telegram_receiver.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fp = open(path, "a+", encoding="utf-8")
    try:
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fp.close()
        print("❌ telegram_receiver.py 가 이미 실행 중입니다.")
        sys.exit(1)
    fp.seek(0)
    fp.truncate()
    fp.write(str(os.getpid()))
    fp.flush()
    return fp


# 진행 메시지 (BOT_PROGRESS): job_id → [chat_id, '접수' 메시지 id, 마지막 문구, 접수 시각]
_PROGRESS_MSGS: dict[int, list] = {}


def _update_progress(bot) -> None:
    for jid, v in list(_PROGRESS_MSGS.items()):
        txt = progress.read(jid)
        if txt and txt != v[2]:
            v[2] = txt
            safe_telegram_edit(bot, f"⏳ {txt}", v[0], v[1])


def _finish_progress(bot, jid: int, ok: bool) -> None:
    v = _PROGRESS_MSGS.pop(jid, None)
    progress.clear(jid)
    if v:
        safe_telegram_edit(bot, f"✅ 답변 완료 ({time.time() - v[3]:.0f}초)" if ok else "⚠️ 처리 실패", v[0], v[1])


def _split_telegram_chunks(text: str, limit: int = 3800) -> list[str]:
    text = (text or "").strip()
    if not text:
        return ["(내용 없음)"]
    if len(text) <= limit:
        return [text]
    lines = text.split("\n")
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in lines:
        add_len = len(line) + (1 if cur else 0)
        if cur and cur_len + add_len > limit:
            chunks.append("\n".join(cur))
            cur = [line]
            cur_len = len(line)
        else:
            if cur:
                cur_len += 1
            cur.append(line)
            cur_len += len(line)
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def _telegram_slash_command_token(text: str) -> str:
    t = unicodedata.normalize("NFKC", (text or "").strip()).lstrip("\ufeff\u200e\u200f").strip()
    if not t:
        return ""
    return t.split()[0].lower()


def _should_notify_auto_cancel(new_text: str) -> bool:
    t = (new_text or "").strip()
    if not t:
        return False
    compact = t.replace(" ", "")
    return len(compact) <= 6 and any(k in compact for k in ("?", "왜", "뭐", "어"))


def _clear_session_subprocess(chat_id: str) -> None:
    try:
        subprocess.run(
            [
                sys.executable,
                "-c",
                f"from core.session.agent_session import clear_session; clear_session({chat_id!r})",
            ],
            cwd=str(PROJECT_ROOT),
            timeout=120,
            capture_output=True,
            text=True,
        )
    except Exception as e:
        print(f"[receiver] clear_session subprocess: {e}")


def _outbound_poller(bot: telebot.TeleBot, allowed_ids: list[str]) -> None:
    init_bridge_db()
    gap = 0.12
    try:
        gap = float((os.environ.get("BRIDGE_OUTBOUND_MESSAGE_GAP_SEC") or "0.12").strip())
    except ValueError:
        gap = 0.12
    gap = max(0.0, min(gap, 5.0))
    while True:
        try:
            _update_progress(bot)
            rows = fetch_outbound_for_receiver(30)
            for row in rows:
                jid = int(row["id"])
                chat_id = str(row["chat_id"])
                if chat_id not in allowed_ids:
                    mark_delivered(jid)
                    mark_approval_sent(jid)
                    continue
                st = row["status"]
                if st == "approval_pending":
                    plan = row["plan_text"] or ""
                    if plan:
                        safe_telegram_send(bot, chat_id, plan[:4000], parse_mode="Markdown") or safe_telegram_send(
                            bot, chat_id, plan.replace("**", "")[:4000], parse_mode=None
                        )
                        if gap:
                            time.sleep(gap)
                    mark_approval_sent(jid)
                    continue
                if st == "failed":
                    err = (row["error_text"] or "오류")[:4000]
                    safe_telegram_send(bot, chat_id, f"⚠️ {err}", parse_mode=None)
                    mark_delivered(jid)
                    _finish_progress(bot, jid, False)
                    if gap:
                        time.sleep(gap)
                    continue
                if st == "completed":
                    body = row["result_text"] or ""
                    pm = row["result_parse_mode"]
                    # 답변 👍/👎 — 마지막 메시지에만 (answer_feedback.py)
                    fb, sent = {}, None
                    if answer_feedback.enabled() and row.get("job_kind") == "graph" and body.strip():
                        fb = {"reply_markup": answer_feedback.markup(jid)}
                    if pm == "Markdown":
                        sent = safe_telegram_send(bot, chat_id, body[:4000], parse_mode="Markdown", **fb) or \
                            safe_telegram_send(bot, chat_id, body[:4000], parse_mode=None, **fb)
                        if gap:
                            time.sleep(gap)
                    elif pm == "HTML":
                        # 인용한 arXiv ID 를 누르면 논문 페이지로 (전송 직전에만 링크 — 세션 기록은 그대로)
                        linked = linkify_arxiv_html(body)
                        if len(linked) > 4000:
                            linked = body[:4000]
                        sent = safe_telegram_send(bot, chat_id, linked, parse_mode="HTML", **fb, **no_link_preview()) or \
                            safe_telegram_send(bot, chat_id, body[:4000], parse_mode=None, **fb)
                        if gap:
                            time.sleep(gap)
                    else:
                        parts = _split_telegram_chunks(body, 4000)
                        for k, part in enumerate(parts):
                            sent = safe_telegram_send(bot, chat_id, part, parse_mode=None, **(fb if k == len(parts) - 1 else {}))
                            if gap:
                                time.sleep(gap)
                    mark_delivered(jid)
                    _finish_progress(bot, jid, True)
                    if fb and getattr(sent, "message_id", None):  # 이모지 반응을 이 답에 잇는다
                        answer_feedback.remember(chat_id, sent.message_id, jid)
        except Exception as e:
            print(f"[outbound_poller] {e}\n{traceback.format_exc()}")
        time.sleep(0.22)


def main() -> None:
    if not TELEGRAM_TOKEN or not ALLOWED_CHAT_ID:
        print("❌ TELEGRAM_TOKEN, ALLOWED_CHAT_ID 필요")
        sys.exit(1)

    _acquire_receiver_lock()
    init_bridge_db()

    allowed_ids = [a.strip() for a in ALLOWED_CHAT_ID.split(",")]
    bot = telebot.TeleBot(TELEGRAM_TOKEN)

    poller = threading.Thread(target=_outbound_poller, args=(bot, allowed_ids), name="outbound-poller", daemon=True)
    poller.start()

    rag_engine.ensure_rag_worker_started(TELEGRAM_TOKEN)

    @bot.message_handler(commands=["start"])
    def on_start(message):
        chat_id = str(message.chat.id)
        if chat_id not in allowed_ids:
            bot.reply_to(message, "접근 권한이 없는 사용자입니다.")
            return
        bot.reply_to(
            message,
            "🤖 **AI 에이전트 봇** (분리 모드: 수신기+워커)\n\n질문을 보내 주세요.\n"
            "📚 논문 창고만 깊게: `/rag 질문` (예: `/rag Agentic RAG 환각 완화`)",
            parse_mode="Markdown",
            reply_markup=main_keyboard(),
        )

    @bot.message_handler(commands=["reboot", "rebot"])
    def on_reboot(message):
        chat_id = str(message.chat.id)
        if chat_id not in allowed_ids:
            return
        bot.reply_to(message, "🔄 재부팅 스크립트를 호출합니다…")
        try:
            subprocess.Popen(["bash", str(PROJECT_ROOT / "restart.sh")], cwd=str(PROJECT_ROOT), start_new_session=True)
        except Exception as e:
            bot.reply_to(message, f"실패: {e}")

    @bot.message_handler(commands=["backfill_start"])
    def on_backfill_start(message):
        chat_id = str(message.chat.id)
        if chat_id not in allowed_ids:
            return
        try:
            from apps.backfill.agent_backfill_telegram import start_backfill_process
            ok, msg = start_backfill_process()
            if ok:
                bot.reply_to(message, f"✅ {msg}\n로그: `{BACKFILL_LOG_PATH.name}`", parse_mode="Markdown")
            else:
                bot.reply_to(message, f"⚠️ {msg}")
        except Exception as e:
            bot.reply_to(message, f"❌ 백필 시작 오류: {e}")

    @bot.message_handler(commands=["backfill_stop"])
    def on_backfill_stop(message):
        chat_id = str(message.chat.id)
        if chat_id not in allowed_ids:
            return
        try:
            from apps.backfill.agent_backfill_telegram import stop_backfill_process
            ok, msg = stop_backfill_process()
            bot.reply_to(message, f"{'✅' if ok else '⚠️'} {msg}", parse_mode="Markdown")
        except Exception as e:
            bot.reply_to(message, f"❌ 백필 중지 오류: {e}")

    @bot.message_handler(commands=["debate_start", "논문토론시작"])
    def on_debate_start(message):
        chat_id = str(message.chat.id)
        if chat_id not in allowed_ids:
            return
        try:
            from apps.telegram_bot.agent_debate_telegram import start_llm_debate_telegram_process
            ok, msg = start_llm_debate_telegram_process()
            if ok:
                bot.reply_to(
                    message,
                    f"✅ {msg}\n로그: `{LLM_DEBATE_TELEGRAM_LOG_PATH.name}`",
                    parse_mode="Markdown",
                )
            else:
                bot.reply_to(message, f"⚠️ {msg}")
        except Exception as e:
            bot.reply_to(message, f"❌ 토론 시작 오류: {e}")

    @bot.message_handler(commands=["debate_stop", "논문토론중지"])
    def on_debate_stop(message):
        chat_id = str(message.chat.id)
        if chat_id not in allowed_ids:
            return
        try:
            from apps.telegram_bot.agent_debate_telegram import stop_llm_debate_telegram_process
            ok, msg = stop_llm_debate_telegram_process()
            bot.reply_to(message, f"{'🛑' if ok else '⚠️'} {msg}", parse_mode="Markdown")
        except Exception as e:
            bot.reply_to(message, f"❌ 토론 중지 오류: {e}")

    @bot.message_handler(commands=["schedule", "스케줄"])
    def on_schedule(message):
        chat_id = str(message.chat.id)
        if chat_id not in allowed_ids:
            return
        tid = effective_graph_thread_id(chat_id)
        enqueue_job(
            chat_id=chat_id,
            graph_thread_id=tid,
            user_text="",
            job_kind="schedule_list",
        )
        bot.reply_to(message, "📅 스케줄 목록을 요청했습니다. 잠시만요…")

    @bot.message_handler(commands=["papers", "paperlist", "논문목록"])
    def on_papers(message):
        chat_id = str(message.chat.id)
        if chat_id not in allowed_ids:
            return
        body = papers_list_stdlib(PROJECT_ROOT)
        header = "📚 저장된 논문 (raw_data_queue/crawled_papers.jsonl)\n\n"
        full = header + body
        chunks = _split_telegram_chunks(full)
        for i, chunk in enumerate(chunks):
            prefix = f"({i + 1}/{len(chunks)})\n" if len(chunks) > 1 else ""
            if i == 0:
                bot.reply_to(message, prefix + chunk)
            else:
                bot.send_message(chat_id, prefix + chunk)
            if i < len(chunks) - 1:
                time.sleep(0.35)

    @bot.message_handler(content_types=["text", "photo"], func=lambda m: True)
    def handle(message):
        chat_id = str(message.chat.id)
        if chat_id not in allowed_ids:
            bot.reply_to(message, "접근 권한이 없습니다.")
            return

        if message.photo:
            import base64
            import uuid

            try:
                file_id = message.photo[-1].file_id
                file_info = bot.get_file(file_id)
                raw = bot.download_file(file_info.file_path)
                b64 = base64.b64encode(raw).decode("ascii")
                cap = (message.caption or "").strip()
                user_request = strip_wake_word(cap) if cap else "이 이미지를 자세히 분석하고 무엇인지 설명해 줘."
                init_bridge_db()
                BRIDGE_DIR = PROJECT_ROOT / ".bridge"
                BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
                img_path = BRIDGE_DIR / f"img_{uuid.uuid4().hex}.b64.txt"
                img_path.write_text(b64, encoding="ascii")
                tid = effective_graph_thread_id(chat_id)
                enqueue_job(
                    chat_id=chat_id,
                    graph_thread_id=tid,
                    user_text=user_request,
                    job_kind="vision",
                    image_path=str(img_path),
                )
                bot.reply_to(message, "🖼 이미지 분석 요청을 접수했습니다. 잠시만요…")
            except Exception as e:
                print(traceback.format_exc())
                bot.reply_to(message, f"사진 처리 실패: {e}"[:300])
            return

        text = strip_wake_word((message.text or "").strip())
        if not text:
            bot.reply_to(message, "메시지를 입력해 주세요.")
            return

        # --- Phase 3.0: /rag 논문 창고 RAG (브리지·그래프와 분리, 백그라운드 워커 처리) ---
        rag_body = rag_engine.try_parse_rag_command(text)
        if rag_body is not None:
            if not rag_body:
                bot.reply_to(
                    message,
                    "📚 논문 창고 RAG 사용법\n\n/rag 뒤에 질문을 적어 주세요.\n"
                    "예: /rag Agentic RAG 와 환각 완화 방법",
                    parse_mode=None,
                )
                return
            bot.reply_to(message, rag_engine.RAG_LOADING_MESSAGE, parse_mode=None)
            rag_engine.submit_rag_job(chat_id, rag_body)
            return

        cmd = text.strip().split()[0].lower() if text else ""
        if cmd == "/paper" or cmd.startswith("/paper@"):
            subprocess.run(
                [sys.executable, str(_TBOT_DIR / "paper_mode_cli.py"), chat_id, text],
                cwd=str(PROJECT_ROOT),
                timeout=60,
            )
            bot.reply_to(message, "📚 논문 모드 설정을 반영했습니다.")
            return

        cmd0 = _telegram_slash_command_token(text)
        if cmd0 in ("/debate_start", "/논문토론시작") or (cmd0.startswith("/debate_start@") and "@" in cmd0):
            subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "from apps.telegram_bot.agent_debate_telegram import start_llm_debate_telegram_process; start_llm_debate_telegram_process()",
                ],
                cwd=str(PROJECT_ROOT),
                start_new_session=True,
            )
            bot.reply_to(message, "🧪 토론 배치 기동 요청")
            return
        if cmd0 in ("/debate_stop", "/논문토론중지") or (cmd0.startswith("/debate_stop@") and "@" in cmd0):
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from apps.telegram_bot.agent_debate_telegram import stop_llm_debate_telegram_process; stop_llm_debate_telegram_process()",
                ],
                cwd=str(PROJECT_ROOT),
                timeout=120,
            )
            bot.reply_to(message, "🛑 토론 중지")
            return

        if text in CANCEL_RESTART_CMDS:
            bump_chat_thread(chat_id)
            clear_approval_session(chat_id)
            _clear_session_subprocess(chat_id)
            bot.reply_to(message, "✅ 재시작되었습니다.", reply_markup=ReplyKeyboardRemove())
            return

        sess = get_approval_session(chat_id)
        if sess:
            resume_tid, _ = sess
            if "승인" in text or "거절" in text:
                enqueue_job(
                    chat_id=chat_id,
                    graph_thread_id=resume_tid,
                    user_text=text,
                    job_kind="graph",
                    is_resume=True,
                )
                clear_approval_session(chat_id)
                bot.reply_to(message, "⚙️ 승인/거절을 처리 중입니다…")
                return
            bump_chat_thread(chat_id)
            clear_approval_session(chat_id)
            if _should_notify_auto_cancel(text):
                safe_telegram_send(bot, chat_id, "이전 계획을 정리하고 새 요청을 처리합니다.")

        # 승인 대기 세션이 없는데 "승인"/"거절"만 오면 (계획이 아직 안 나온 시점 등)
        # 새 질문으로 흘려보내지 않는다 — 같은 스레드에 새 턴이 들어가면 곧 나올 계획의 인터럽트를 덮어쓴다.
        if text.strip().strip("!.。 ") in ("승인", "거절", "approve", "reject"):
            bot.reply_to(
                message,
                "ℹ️ 지금 승인 대기 중인 계획이 없어요. 계획 메시지(📋)가 온 뒤에 승인/거절해 주세요.",
            )
            return

        tid = effective_graph_thread_id(chat_id)
        jid = enqueue_job(
            chat_id=chat_id,
            graph_thread_id=tid,
            user_text=text,
            job_kind="graph",
        )
        ack = bot.reply_to(message, "⏳ 요청을 접수했습니다. AI 워커가 처리 중입니다…")
        if progress.active() and ack is not None:
            _PROGRESS_MSGS[jid] = [chat_id, ack.message_id, "", time.time()]

    @bot.callback_query_handler(func=lambda c: answer_feedback.parse(c.data) is not None)
    def on_answer_feedback(call):
        chat_id = str(call.message.chat.id) if call.message else ""
        if chat_id not in allowed_ids:
            bot.answer_callback_query(call.id, "접근 권한이 없습니다.")
            return
        job_id, rating = answer_feedback.parse(call.data)
        try:
            answer_feedback.record(get_job(job_id), job_id, rating, chat_id)
            bot.answer_callback_query(call.id, f"{answer_feedback.RATINGS[rating]} 기록했어요")
            bot.edit_message_reply_markup(chat_id, call.message.message_id,
                                          reply_markup=answer_feedback.markup(job_id, chosen=rating))
        except Exception as e:
            print(f"[answer_feedback] {e}\n{traceback.format_exc()}", flush=True)
            try:
                bot.answer_callback_query(call.id, "기록 실패")
            except Exception:
                pass

    @bot.callback_query_handler(func=lambda c: answer_feedback.parse_digest(c.data) is not None)
    def on_digest_feedback(call):
        # 주간 다이제스트 항목별 👍/👎 (scripts/weekly_digest.py — 4주 뒤 주제별 정밀도)
        chat_id = str(call.message.chat.id) if call.message else ""
        if chat_id not in allowed_ids:
            bot.answer_callback_query(call.id, "접근 권한이 없습니다.")
            return
        day, topic, item, rating = answer_feedback.parse_digest(call.data)
        try:
            answer_feedback.record_digest(day, topic, item, rating, chat_id)
            bot.answer_callback_query(call.id, f"{item}번 {answer_feedback.RATINGS[rating]} 기록했어요")
            kb = call.message.reply_markup
            chosen = {**answer_feedback.chosen_from_markup(kb), item: rating}
            n = len(getattr(kb, "keyboard", None) or [])
            bot.edit_message_reply_markup(chat_id, call.message.message_id,
                                          reply_markup=answer_feedback.digest_markup(day, topic, n, chosen))
        except Exception as e:
            print(f"[digest_feedback] {e}\n{traceback.format_exc()}", flush=True)
            try:
                bot.answer_callback_query(call.id, "기록 실패")
            except Exception:
                pass

    @bot.message_reaction_handler(func=lambda r: answer_feedback.reactions_enabled())
    def on_answer_reaction(reaction):
        # 답에 남긴 👍/👎 이모지 반응도 버튼과 같은 기록으로 (6차 피드백 — 실사용 신호를 놓치지 않게)
        chat_id = str(reaction.chat.id)
        if chat_id not in allowed_ids:
            return
        rating = answer_feedback.rating_from_reaction(reaction.new_reaction)
        job_id = answer_feedback.job_for_message(chat_id, reaction.message_id)
        if rating and job_id:
            try:
                answer_feedback.record(get_job(job_id), job_id, rating, chat_id, source="reaction")
            except Exception as e:
                print(f"[answer_feedback] reaction {e}", flush=True)

    print("📡 telegram_receiver 시작 (infinity_polling)", flush=True)
    _call_with_retry(lambda: bot.delete_webhook(drop_pending_updates=True))
    # 이모지 반응(message_reaction)은 allowed_updates 에 넣어야 온다
    bot.infinity_polling(allowed_updates=telebot.util.update_types)


if __name__ == "__main__":
    main()
