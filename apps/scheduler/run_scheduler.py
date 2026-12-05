#!/usr/bin/env python3
"""
통합 스케줄러 - M2 맥 미니 24시간 운영용
- arXiv 파이프라인: 매일 **01:00** (기본) — ``ARXIV_PIPELINE_SCHEDULE_AT`` (Gemini 키 있을 때만 등록).
  성공 시 ``.cron/arxiv_pipeline_ok_YYYY-MM-DD.marker`` 기록. 오후 기동 시 당일 미실행이면 보충 실행.
- LLM 토론 배치: ``LLM_DEBATE_SCHEDULE_ENABLED=1`` 일 때만 월~금 02:00 (기본 **꺼짐**).
  ``LLM_DEBATE_BATCH_DURATION_SEC``: 0=무제한 시 백그라운드 기동.
- Phase35 YES 심사: 매일 **08:00** (기본) — 하루 1회 스폰(``.cron/phase35_spawned_*.marker``). 오후 기동 시 보충.
- morning_scraper: 매일 **07:30** (기본) — ``MORNING_SCRAPER_SCHEDULE_AT`` (Phase35와 같은 마스터 스위치)
- Boardroom(자율 R&D 회의): 기본 **매일(월~일)** 동일 시각 — ``BOARDROOM_SCHEDULE_DAILY=0`` 이면 **월~금만**
  - ``BOARDROOM_SCHEDULE_AT`` / ``BOARDROOM_SCHEDULE_ENABLED`` / ``BOARDROOM_SCHEDULE_SKIP_IF_NO_YES`` (swarm_meeting 자식)
- 주일 찬양 가사(apps.church_lyrics): 수 08:35 ``rename`` · 토 08:30 ``pp-sync`` · 토 09:00 ``lyrics`` (종료 코드 2=콘티 없음이면 토 11~21시 2시간마다 · 주일 07:00 다시) · 매시 10분 ``harvest`` (사역 일정 담당 → 주일 페이지) · 2분마다 ``roster-sync`` (사역 일정 DB 가 바뀌었을 때만 표 다시 그림, 불가 · 중복 칸 알림) · 실패는 텔레그램(같은 작업 6시간에 한 번).
  방송팀 사역 일정: 일 15:00 ``roster-open`` · 목 09:00 ``roster-make`` — 둘 다 그 달 마지막 주일 다음 주에만 동작.
  ``NOTION_TOKEN`` 있고 ``CHURCH_LYRICS_SCHEDULE_ENABLED``≠0 일 때. 결과는 ``.cron/job_runs.jsonl`` (event=church_lyrics_run).
- 주간 점검(docs/experiments/foundation_1031 §6): 일 **05:00** ``scripts/weekly_check.sh`` 백그라운드 → ``foundation_1031/weekly.md`` 에 한 줄.
- cron_engine: 1분마다 due job 체크 → LangGraph 트리거 → 텔레그램 선톡 (agent_bot 단독 실행 시에도 동일 worker 가 뜸, 락으로 중복 방지)
- 메인 루프: ``SCHEDULER_POLL_SEC``(기본 30초) 간격으로 ``run_pending`` — 예약 시각 부근 재김이 더 촘촘함.
- 프로세스 기동 직후: 서울 당일·각 작업 시각+grace 이후면 ``morning_scraper`` / Phase35 / arXiv / Boardroom 보충 시도(LLM 토론 배치 제외).
- 메인 봇(agent_bot.py)은 별도 프로세스로 실행
"""

import os
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import schedule
from dotenv import load_dotenv

from core.execution.retry_utils import with_scheduler_retry

# cron/nohup 환경에서 부모 stdio가 닫혀 있으면 자식(main.py 등)이 exit 1·Bad file descriptor 낼 수 있음
_SUBPROCESS_KWARGS = {"stdin": subprocess.DEVNULL}

# 프로젝트 루트 (mini/)
PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env", override=True)
load_dotenv()

sys.path.insert(0, str(PROJECT_ROOT))


def _subprocess_env() -> dict:
    env = os.environ.copy()
    root = str(PROJECT_ROOT)
    prev = (env.get("PYTHONPATH") or "").strip()
    env["PYTHONPATH"] = f"{root}:{prev}" if prev else root
    return env
from core.config.agent_config import get_gemini_api_keys  # noqa: E402
from apps.scheduler.agent_cron_worker import start_cron_worker_daemon  # noqa: E402
from pipelines.debate.llm_debate_spawn_guard import (  # noqa: E402
    clear_debate_child_pid_if_matches,
    debate_spawn_lock,
    get_running_debate_scheduler_child_pid,
    register_debate_child_pid,
)
# llm_debate_scheduler.DEBATE_SCHEDULE_WEEKDAYS 와 동일하게 유지
_DEBATE_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday")

_CRON_DIR = PROJECT_ROOT / ".cron"
_BOARDROOM_CHILD_PID_PATH = _CRON_DIR / "boardroom_child.pid"

_SEOUL_TZ = ZoneInfo("Asia/Seoul")
# schedule 라이브러리는 당일 지난 시각 작업을 보통 내일로 미룸 → 오후에 스케줄러가 뜬 경우 보충 실행용
_CATCHUP_GRACE = timedelta(minutes=75)


def _scheduler_poll_sec() -> int:
    try:
        sec = int((os.getenv("SCHEDULER_POLL_SEC") or "30").strip())
    except ValueError:
        sec = 30
    return max(10, min(120, sec))


def _parse_hhmm(hhmm: str) -> tuple[int, int]:
    parts = (hhmm or "00:00").strip().split(":")
    h = int(parts[0]) if parts else 0
    m = int(parts[1]) if len(parts) > 1 else 0
    return h % 24, m % 60


def _wall_datetime_on(d: date, hhmm: str, tz: ZoneInfo = _SEOUL_TZ) -> datetime:
    h, m = _parse_hhmm(hhmm)
    return datetime(d.year, d.month, d.day, h, m, 0, tzinfo=tz)


def _seoul_now() -> datetime:
    return datetime.now(_SEOUL_TZ)


def _morning_cache_mtime_date() -> date | None:
    p = PROJECT_ROOT / "morning_cache.json"
    if not p.is_file():
        return None
    ts = p.stat().st_mtime
    return datetime.fromtimestamp(ts, tz=_SEOUL_TZ).date()


def _arxiv_ok_marker_path(d: date) -> Path:
    return _CRON_DIR / f"arxiv_pipeline_ok_{d.isoformat()}.marker"


def _touch_arxiv_ok_marker() -> None:
    try:
        _CRON_DIR.mkdir(parents=True, exist_ok=True)
        p = _arxiv_ok_marker_path(_seoul_now().date())
        p.write_text(_seoul_now().isoformat(timespec="seconds") + "\n", encoding="utf-8")
    except OSError:
        pass


def _phase35_spawn_marker_path(d: date) -> Path:
    return _CRON_DIR / f"phase35_spawned_{d.isoformat()}.marker"


def _touch_phase35_spawn_marker() -> None:
    try:
        _CRON_DIR.mkdir(parents=True, exist_ok=True)
        _phase35_spawn_marker_path(_seoul_now().date()).write_text(
            _seoul_now().isoformat(timespec="seconds") + "\n", encoding="utf-8"
        )
    except OSError:
        pass


def _boardroom_archive_exists_for_date(d: date) -> bool:
    root = PROJECT_ROOT / "archives" / "boardroom"
    if not root.is_dir():
        return False
    prefix = d.strftime("%Y%m%d") + "_"
    for p in root.iterdir():
        if p.name.startswith(prefix) and p.suffix == ".md" and "_meeting" in p.name:
            return True
    return False


def _startup_recover_missed_daily_jobs(*, has_gemini: bool) -> None:
    """
    T7 늦게 마운트되거나 스케줄러가 지정 시각 이후에야 기동된 경우, 당일 분량을 한 번 보충.
    LLM 논문 토론 배치는 포함하지 않음.
    """
    now = _seoul_now()
    today = now.date()
    _CRON_DIR.mkdir(parents=True, exist_ok=True)

    if _phase35_daily_schedule_enabled():
        ms_at = _morning_scraper_schedule_at()
        ph_at = _phase35_curator_schedule_at()
        ms_dt = _wall_datetime_on(today, ms_at)
        ph_dt = _wall_datetime_on(today, ph_at)
        cache_day = _morning_cache_mtime_date()

        if cache_day != today and now >= ms_dt + _CATCHUP_GRACE:
            print(
                f"[startup-catchup] morning_cache 서울일자={cache_day} ≠ 오늘={today} "
                f"→ morning_scraper 보충 실행",
                flush=True,
            )
            try:
                run_morning_scraper()
            except Exception as e:
                print(f"[startup-catchup] morning_scraper 실패: {e}", flush=True)

        cache_day2 = _morning_cache_mtime_date()
        sp = _phase35_spawn_marker_path(today)
        if now >= ph_dt + _CATCHUP_GRACE and not sp.is_file():
            if cache_day2 == today:
                print("[startup-catchup] Phase35 당일 미스폰 → curator 보충 기동", flush=True)
                try:
                    run_phase35_curator()
                except Exception as e:
                    print(f"[startup-catchup] Phase35 실패: {e}", flush=True)
            else:
                print(
                    "[startup-catchup] Phase35 스킵: morning_cache가 오늘 날짜가 아님",
                    flush=True,
                )

    if has_gemini:
        ax_at = _arxiv_pipeline_schedule_at()
        ax_dt = _wall_datetime_on(today, ax_at)
        ok_m = _arxiv_ok_marker_path(today)
        if now >= ax_dt + _CATCHUP_GRACE and not ok_m.is_file():
            print("[startup-catchup] arXiv 파이프라인 성공 마커 없음 → ingest 보충 실행", flush=True)
            try:
                run_arxiv_pipeline()
            except Exception as e:
                print(f"[startup-catchup] arXiv 파이프라인 실패: {e}", flush=True)

    if _boardroom_schedule_enabled():
        weekday_ok = True
        if not _boardroom_schedule_daily():
            weekday_ok = now.weekday() < 5
        bt_at = _boardroom_schedule_time()
        bt_dt = _wall_datetime_on(today, bt_at)
        if (
            weekday_ok
            and now >= bt_dt + _CATCHUP_GRACE
            and not _boardroom_archive_exists_for_date(today)
            and _boardroom_child_already_running() is None
        ):
            print("[startup-catchup] Boardroom 오늘 회의 산출 없음 → swarm 보충 기동", flush=True)
            try:
                run_boardroom()
            except Exception as e:
                print(f"[startup-catchup] Boardroom 실패: {e}", flush=True)


def _phase35_daily_schedule_enabled() -> bool:
    """YES 심사관 + 오전 캐시(morning_scraper). 기본 켜짐."""
    v = (os.getenv("PHASE35_SCHEDULE_ENABLED") or "1").strip().lower()
    return v not in ("0", "false", "no", "off", "")


def _morning_scraper_schedule_at() -> str:
    t = (os.getenv("MORNING_SCRAPER_SCHEDULE_AT") or "07:30").strip()
    return t or "07:30"


def _phase35_curator_schedule_at() -> str:
    t = (os.getenv("PHASE35_CURATOR_SCHEDULE_AT") or "08:00").strip()
    return t or "08:00"


def _arxiv_pipeline_schedule_at() -> str:
    t = (os.getenv("ARXIV_PIPELINE_SCHEDULE_AT") or "01:00").strip()
    return t or "01:00"


def _boardroom_schedule_enabled() -> bool:
    v = (os.getenv("BOARDROOM_SCHEDULE_ENABLED") or "1").strip().lower()
    return v not in ("0", "false", "no", "off", "")


def _boardroom_schedule_time() -> str:
    t = (os.getenv("BOARDROOM_SCHEDULE_AT") or "10:00").strip()
    return t or "10:00"


def _boardroom_schedule_daily() -> bool:
    """기본 주말 포함 매일. ``BOARDROOM_SCHEDULE_DAILY=0`` 이면 월~금만 run_boardroom."""
    v = (os.getenv("BOARDROOM_SCHEDULE_DAILY") or "1").strip().lower()
    return v not in ("0", "false", "no", "off")


def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except (OSError, ValueError, TypeError):
        return False
    return True


def _boardroom_child_already_running() -> int | None:
    if not _BOARDROOM_CHILD_PID_PATH.is_file():
        return None
    try:
        raw = _BOARDROOM_CHILD_PID_PATH.read_text(encoding="utf-8").strip().split()
        if not raw:
            return None
        pid = int(raw[0])
    except (OSError, ValueError):
        return None
    if _pid_is_running(pid):
        return pid
    try:
        _BOARDROOM_CHILD_PID_PATH.unlink()
    except OSError:
        pass
    return None


def _spawn_boardroom_background() -> None:
    """``swarm_meeting`` 장시간 돌릴 수 있어 Popen만 하고, YES 없으면 자식이 즉시 종료."""
    existing = _boardroom_child_already_running()
    if existing is not None:
        print(
            f"   ⏭️ Boardroom이 이미 실행 중(pid={existing}) — 중복 기동 생략",
            flush=True,
        )
        return

    _CRON_DIR.mkdir(parents=True, exist_ok=True)
    log_path = _CRON_DIR / "boardroom_stdout.log"
    env = _subprocess_env()
    env["BOARDROOM_SCHEDULE_SKIP_IF_NO_YES"] = "1"
    cmd = [sys.executable, "-u", "-m", "apps.boardroom.swarm_meeting"]
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(log_path, "a", encoding="utf-8") as logf:
        logf.write(f"\n{'=' * 60}\n[{stamp}] run_scheduler → Popen: {' '.join(cmd[2:])}\n")
        logf.flush()
        proc = subprocess.Popen(
            cmd,
            cwd=PROJECT_ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        logf.write(f"boardroom_child_pid={proc.pid}\n")
        logf.flush()
    _BOARDROOM_CHILD_PID_PATH.write_text(f"{proc.pid}\n", encoding="utf-8")
    rel = log_path.relative_to(PROJECT_ROOT)
    print(
        f"   백그라운드 Boardroom PID={proc.pid} (로그: {rel}, pid: .cron/boardroom_child.pid)\n",
        flush=True,
    )


@with_scheduler_retry("Boardroom (swarm_meeting)")
def run_boardroom() -> None:
    print("\n" + "=" * 60)
    print("🏛️  [스케줄] Boardroom (LangGraph 회의) 실행 (백그라운드)")
    print("=" * 60)
    _spawn_boardroom_background()


@with_scheduler_retry("morning_scraper")
def run_morning_scraper() -> None:
    print("\n" + "=" * 60)
    print("☀️  [스케줄] morning_scraper → morning_cache.json")
    print("=" * 60)
    subprocess.run(
        [sys.executable, "-u", "-m", "apps.backfill.morning_scraper"],
        cwd=PROJECT_ROOT,
        env=_subprocess_env(),
        check=True,
        **_SUBPROCESS_KWARGS,
    )


def _spawn_phase35_curator_background() -> None:
    """심사 루프가 길 수 있어 메인 스케줄 루프를 막지 않음."""
    today = _seoul_now().date()
    m = _phase35_spawn_marker_path(today)
    if m.is_file():
        print(
            f"   ⏭️ Phase35 curator 오늘({today.isoformat()}) 이미 스폰됨 — 중복 생략",
            flush=True,
        )
        return
    _touch_phase35_spawn_marker()
    _CRON_DIR.mkdir(parents=True, exist_ok=True)
    log_path = _CRON_DIR / "phase35_curator_stdout.log"
    cmd = [sys.executable, "-u", "-m", "apps.backfill.phase35_auto_curator"]
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(log_path, "a", encoding="utf-8") as logf:
        logf.write(f"\n{'=' * 60}\n[{stamp}] run_scheduler → Popen: {' '.join(cmd[2:])}\n")
        logf.flush()
        proc = subprocess.Popen(
            cmd,
            cwd=PROJECT_ROOT,
            env=_subprocess_env(),
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        logf.write(f"phase35_curator_child_pid={proc.pid}\n")
        logf.flush()
    rel = log_path.relative_to(PROJECT_ROOT)
    print(
        f"   백그라운드 Phase35 심사 PID={proc.pid} (로그: {rel})\n",
        flush=True,
    )


def run_phase35_curator() -> None:
    print("\n" + "=" * 60)
    print("📋 [스케줄] Phase35 YES 심사관 (백그라운드)")
    print("=" * 60)
    _spawn_phase35_curator_background()


def _llm_debate_schedule_enabled() -> bool:
    """파인튜닝용 ``llm_debate_scheduler`` 월~금 02:00 배치. 기본 꺼짐."""
    v = (os.getenv("LLM_DEBATE_SCHEDULE_ENABLED") or "0").strip().lower()
    return v in ("1", "true", "yes", "on", "y")


def _llm_debate_batch_duration_sec() -> int:
    """0 이하 = 시간 제한 없음. 미설정 시 0."""
    raw = (os.getenv("LLM_DEBATE_BATCH_DURATION_SEC") or "0").strip()
    try:
        return int(raw)
    except ValueError:
        return 0


@with_scheduler_retry("arXiv 파이프라인")
def run_arxiv_pipeline() -> None:
    """main.py 실행 (arXiv 수집 → RAG → raw_data_queue). 네트워크 에러 시 재시도 후 텔레그램 알림."""
    print("\n" + "=" * 60)
    print("📚 [스케줄] arXiv 파이프라인 실행")
    print("=" * 60)
    subprocess.run(
        [sys.executable, "-m", "pipelines.ingest.main"],
        cwd=PROJECT_ROOT,
        env=_subprocess_env(),
        check=True,
        **_SUBPROCESS_KWARGS,
    )
    _touch_arxiv_ok_marker()
    _run_hf_daily()
    _spawn_emb_cache_rebuild()


def _spawn_emb_cache_rebuild() -> None:
    """수집 뒤 로컬 임베딩 캐시 재생성 (docs/experiments/emb_cache_1015 §8). ``RAG_EMB_CACHE=1`` 일 때만.

    ~46분 걸려 Popen 으로 띄우기만 한다(스케줄 루프를 막지 않게). Chroma 는 읽기만, 원자 교체.
    봇은 5분 안에 새 캐시를 알아채 다시 연다. 이미 도는 중이면 생략.
    """
    if (os.getenv("RAG_EMB_CACHE") or "0").strip() != "1":
        return
    _CRON_DIR.mkdir(parents=True, exist_ok=True)
    pid_path = _CRON_DIR / "emb_cache_build.pid"
    try:
        old = int(pid_path.read_text().strip())
        os.kill(old, 0)
        print(f"   ⏭️ 임베딩 캐시 재생성 이미 실행 중(pid={old}) — 생략", flush=True)
        return
    except (OSError, ValueError):
        pass
    log_path = _CRON_DIR / "emb_cache_build_stdout.log"
    cmd = [sys.executable, "-u", "scripts/build_emb_cache.py"]
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(log_path, "a", encoding="utf-8") as logf:
        logf.write(f"\n{'=' * 60}\n[{stamp}] run_scheduler → Popen: {' '.join(cmd[2:])}\n")
        logf.flush()
        proc = subprocess.Popen(
            cmd,
            cwd=PROJECT_ROOT,
            env=_subprocess_env(),
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    pid_path.write_text(str(proc.pid))
    print(f"   백그라운드 임베딩 캐시 재생성 PID={proc.pid} (로그: {log_path.relative_to(PROJECT_ROOT)})", flush=True)


def _run_hf_daily() -> None:
    """HF Daily Papers 상위 N편 (docs/experiments/hf_coverage_1012). ``ARXIV_HF_DAILY_TOP`` 이 0 이면 끔.

    01:00 KST 는 UTC 전날 16:00 이라 '어제' 목록이 아직 차는 중이다 — 그제·어제 둘 다 보고 중복은 건너뛴다.
    실패해도 cs.AI 수집 성공 마커는 그대로 둔다(따로 로그만).
    """
    top = int((os.getenv("ARXIV_HF_DAILY_TOP") or "0").strip() or 0)
    if top <= 0:
        return
    today = _seoul_now().date()
    d0, d1 = (today - timedelta(days=2)).isoformat(), (today - timedelta(days=1)).isoformat()
    print(f"📚 [스케줄] HF Daily Papers {d0}~{d1} 상위 {top}편", flush=True)
    r = subprocess.run(
        [sys.executable, "-m", "pipelines.ingest.hf_daily", "--from", d0, "--to", d1, "--top", str(top)],
        cwd=PROJECT_ROOT,
        env=_subprocess_env(),
        check=False,
        **_SUBPROCESS_KWARGS,
    )
    if r.returncode != 0:
        print(f"⚠️ HF Daily 수집 rc={r.returncode}", flush=True)


def _spawn_llm_debate_batch_background(duration_sec: int) -> None:
    """
    무제한(또는 장시간) 배치는 subprocess.run으로 기다리지 않고 기동만 함.
    schedule.run_pending()·cron 1분 루프가 막히지 않도록 함.
    """
    with debate_spawn_lock():
        running = get_running_debate_scheduler_child_pid()
        if running is not None:
            print(
                f"   ⏭️ 논문 토론 배치가 이미 실행 중(pid={running}, 스케줄·텔레그램 공통) — 중복 기동 생략",
                flush=True,
            )
            return

        cmd = [
            sys.executable,
            "-u",
            "-m",
            "pipelines.debate.llm_debate_scheduler",
            "--test",
            "--duration-sec",
            str(duration_sec),
        ]
        log_path = PROJECT_ROOT / ".cron" / "llm_debate_batch_stdout.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as logf:
            logf.write(f"\n{'=' * 60}\n[{stamp}] run_scheduler → Popen: {' '.join(cmd[2:])}\n")
            logf.flush()
            proc = subprocess.Popen(
                cmd,
                cwd=PROJECT_ROOT,
                env=_subprocess_env(),
                stdin=subprocess.DEVNULL,
                stdout=logf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            logf.write(f"child_pid={proc.pid}\n")
            logf.flush()

        register_debate_child_pid(proc.pid)
        rel = log_path.relative_to(PROJECT_ROOT)
        print(
            f"   백그라운드 PID={proc.pid} (로그: {rel}, pid: .cron/llm_debate_child.pid)",
            flush=True,
        )


@with_scheduler_retry("LLM 토론 배치")
def run_llm_debate() -> None:
    """llm_debate_scheduler.py --test. duration>0 만 동기 대기(재시도 적용). duration<=0 은 백그라운드."""
    d = _llm_debate_batch_duration_sec()
    print("\n" + "=" * 60)
    print("🚀 [스케줄] LLM 토론 배치 실행")
    if d <= 0:
        print("   (시간 제한 없음 → 백그라운드 기동, LLM_DEBATE_BATCH_DURATION_SEC=0 또는 미설정)")
    else:
        print(f"   (동기 실행, 최대 {d}초 ≈ {d / 3600:.2f}시간)")
    print("=" * 60)
    if d <= 0:
        _spawn_llm_debate_batch_background(0)
        return
    cmd = [
        sys.executable,
        "-u",
        "-m",
        "pipelines.debate.llm_debate_scheduler",
        "--test",
        "--duration-sec",
        str(d),
    ]
    pid: int
    with debate_spawn_lock():
        running = get_running_debate_scheduler_child_pid()
        if running is not None:
            print(
                f"   ⏭️ 논문 토론 배치가 이미 실행 중(pid={running}) — 동기 배치 생략",
                flush=True,
            )
            return

        proc = subprocess.Popen(cmd, cwd=PROJECT_ROOT, env=_subprocess_env(), **_SUBPROCESS_KWARGS)
        pid = proc.pid
        register_debate_child_pid(pid)
    try:
        rc = proc.wait()
    finally:
        clear_debate_child_pid_if_matches(pid)
    if rc != 0:
        raise subprocess.CalledProcessError(rc, cmd)


def _church_lyrics_schedule_enabled() -> bool:
    """주일 찬양 가사 자동화. NOTION_TOKEN 이 있고 ``CHURCH_LYRICS_SCHEDULE_ENABLED``≠0 일 때 등록."""
    v = (os.getenv("CHURCH_LYRICS_SCHEDULE_ENABLED") or "1").strip().lower()
    return bool((os.getenv("NOTION_TOKEN") or "").strip()) and v not in ("0", "false", "no", "off", "")


def _church_lyrics_pending_marker() -> Path:
    """다가오는 주일 기준 마커. 토요일 재시도와 주일 아침 재시도가 같은 마커를 봅니다."""
    today = _seoul_now().date()
    sunday = today + timedelta(days=(6 - today.weekday()) % 7)
    return _CRON_DIR / f"church_lyrics_pending_{sunday.isoformat()}.marker"


def _run_church_lyrics_sync(cmd: str) -> None:
    """``python -m apps.church_lyrics <cmd>`` 실행 → 결과를 job_runs.jsonl 에 남김. 종료 코드 2(콘티 없음)면 재시도 마커."""
    from tools.cron_engine.lib.storage import append_job_run

    _CRON_DIR.mkdir(parents=True, exist_ok=True)
    log_path = _CRON_DIR / "church_lyrics_stdout.log"
    argv = [sys.executable, "-u", "-m", "apps.church_lyrics", cmd]
    started = time.time()
    rc: int | None = None
    error: str | None = None
    try:
        with open(log_path, "a", encoding="utf-8") as logf:
            logf.write(f"\n{'=' * 60}\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] run_scheduler → {' '.join(argv[2:])}\n")
            logf.flush()
            rc = subprocess.run(
                argv, cwd=PROJECT_ROOT, env=_subprocess_env(), stdout=logf, stderr=subprocess.STDOUT,
                timeout=12 * 3600, **_SUBPROCESS_KWARGS,  # 무료 키 하루 한도면 리셋(16~17시 KST)까지 기다림
            ).returncode
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
    status = {0: "succeeded", 2: "waiting_setlist"}.get(rc, "failed")
    evt = {
        "event": "church_lyrics_run",
        "job_id": f"church_lyrics_{cmd}",
        "status": status,
        "exit_code": rc,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
        "duration_ms": int((time.time() - started) * 1000),
    }
    if error:
        evt["error"] = error[:200]
    append_job_run(evt)
    print(f"   church_lyrics {cmd}: {status} (exit={rc}, 로그: .cron/church_lyrics_stdout.log)", flush=True)
    if status == "failed":
        _church_alert(cmd, f"{cmd} (exit={rc}{', ' + error[:120] if error else ''})")
    if cmd == "lyrics" and rc == 2:
        _church_lyrics_pending_marker().write_text(
            _seoul_now().isoformat(timespec="seconds") + "\n", encoding="utf-8"
        )


def _church_alert(key: str, text: str, every_h: float = 6) -> None:
    """교회 자동화 실패를 텔레그램으로. 같은 key 는 every_h 시간에 한 번만(2분 작업이 계속 실패해도 도배 안 되게)."""
    mark = _CRON_DIR / f"church_alert_{key}.marker"
    try:
        if mark.is_file() and time.time() - mark.stat().st_mtime < every_h * 3600:
            return
        from apps.church_lyrics import roster

        roster.telegram(f"🚨 교회 자동화 실패: {text}\n로그: .cron/church_lyrics_stdout.log")
        mark.write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
    except Exception as e:  # 알림 실패가 스케줄러를 멈추면 안 됨
        print(f"   교회 알림 실패: {type(e).__name__}: {e}", flush=True)


def _spawn_church_lyrics(cmd: str) -> None:
    """검색·모델 대기(429 쿨다운)가 길 수 있어 메인 루프를 막지 않도록 스레드로 실행."""
    import threading

    threading.Thread(target=_run_church_lyrics_sync, args=(cmd,), daemon=True, name=f"church_lyrics_{cmd}").start()


def run_church_rename() -> None:
    print("\n⛪ [스케줄] 주일 페이지 제목 정리 (church_lyrics rename)", flush=True)
    _spawn_church_lyrics("rename")


def run_church_lyrics() -> None:
    print("\n⛪ [스케줄] 주일 찬양 가사 게시 (church_lyrics lyrics)", flush=True)
    _spawn_church_lyrics("lyrics")


def run_church_pp_sync() -> None:
    """09:00 가사 실행 전에 교회 ProPresenter 찬양 라이브러리 사본을 새로 받음(GET 만). 실패하면 지난 사본으로 돔."""
    if (os.getenv("PROPRESENTER_URL") or "").strip():
        _spawn_church_lyrics("pp-sync")


def run_church_harvest() -> None:
    """작업자가 '확인 완료'를 체크한 가사를 가사 DB에 옮김. 노션 읽기·쓰기만 하므로 매시간."""
    _spawn_church_lyrics("harvest")


_ROSTER_SYNC_BUSY = None


def _roster_sync_quiet() -> None:
    """``roster-sync`` 를 조용히: 바뀐 게 없으면(출력 없음 · 종료 0) 로그도 남기지 않음."""
    try:
        res = subprocess.run(
            [sys.executable, "-u", "-m", "apps.church_lyrics", "roster-sync"], cwd=PROJECT_ROOT, env=_subprocess_env(),
            capture_output=True, text=True, timeout=110, **_SUBPROCESS_KWARGS,
        )
        out, rc = (res.stdout + res.stderr).strip(), res.returncode
    except Exception as e:
        out, rc = f"{type(e).__name__}: {e}", None
    finally:
        _ROSTER_SYNC_BUSY.release()
    if out or rc != 0:
        with open(_CRON_DIR / "church_lyrics_stdout.log", "a", encoding="utf-8") as logf:
            logf.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] roster-sync (exit={rc})\n{out}\n")
    if rc != 0:
        _church_alert("roster-sync", f"roster-sync (exit={rc}) {out[-120:]}")


def run_church_roster_sync() -> None:
    """사역 일정 DB 를 고치면 1~2분 안에 허브 · 주일 페이지 표에 보이게. 앞 실행이 안 끝났으면 건너뜀."""
    import threading

    global _ROSTER_SYNC_BUSY
    if _ROSTER_SYNC_BUSY is None:
        _ROSTER_SYNC_BUSY = threading.Lock()
    if not _ROSTER_SYNC_BUSY.acquire(blocking=False):
        return
    threading.Thread(target=_roster_sync_quiet, daemon=True, name="church_roster_sync").start()


def run_church_lyrics_retry() -> None:
    """직전 실행이 콘티 없음(종료 코드 2)이었을 때만 다시. 또 비어 있으면 마커가 다시 생겨 다음 재시도로 이어집니다."""
    m = _church_lyrics_pending_marker()
    if not m.is_file():
        return
    m.unlink(missing_ok=True)
    print("\n⛪ [스케줄] 콘티가 비어 있었음 → church_lyrics lyrics 재시도", flush=True)
    _spawn_church_lyrics("lyrics")


def run_weekly_check() -> None:
    """주간 점검 (docs/experiments/foundation_1031 §6) — real40 40문항을 답까지 재 ``weekly.md`` 에 한 줄.

    ~1시간 걸려 Popen 으로 띄우기만 한다. crontab 은 T7 을 못 읽어(TCC) 여기서 돌린다.
    스케줄러가 기동 때 읽어 둔 .env 값은 넘기지 않는다 — 자식이 지금의 .env 를 읽어야 운영 설정 그대로 잰다.
    """
    print("\n🧪 [스케줄] 주간 점검 (scripts/weekly_check.sh)", flush=True)
    _CRON_DIR.mkdir(parents=True, exist_ok=True)
    env = {k: os.environ[k] for k in ("HOME", "PATH", "USER", "LOGNAME", "LANG") if k in os.environ}
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    log_path = _CRON_DIR / "weekly_check_stdout.log"
    with open(log_path, "a", encoding="utf-8") as logf:
        logf.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] run_scheduler → Popen: scripts/weekly_check.sh\n")
        logf.flush()
        proc = subprocess.Popen(
            ["/bin/sh", "scripts/weekly_check.sh"],
            cwd=PROJECT_ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    print(f"   백그라운드 주간 점검 PID={proc.pid} (로그: .cron/{log_path.name})", flush=True)


def main() -> None:
    # Gemini 없어도 cron_engine(봇 스케줄)은 돌아야 함. 예전에는 여기서 return 해 Ollama 전용일 때 job이 영원히 안 돌았음.
    has_gemini = bool(get_gemini_api_keys())
    if has_gemini:
        _ax_at = _arxiv_pipeline_schedule_at()
        schedule.every().day.at(_ax_at).do(run_arxiv_pipeline)
        if _llm_debate_schedule_enabled():
            for _day in _DEBATE_WEEKDAYS:
                getattr(schedule.every(), _day).at("02:00").do(run_llm_debate)
    else:
        print(
            "⚠️ Gemini API 키 없음 — arXiv 파이프라인을 등록하지 않습니다.\n"
            "   LLM 논문 토론 배치도 등록하지 않습니다.\n"
            "   cron_engine(등록한 매일/주간 작업)은 계속 동작합니다."
        )

    if _boardroom_schedule_enabled():
        _bt = _boardroom_schedule_time()
        if _boardroom_schedule_daily():
            schedule.every().day.at(_bt).do(run_boardroom)
        else:
            for _day in _DEBATE_WEEKDAYS:
                getattr(schedule.every(), _day).at(_bt).do(run_boardroom)
    else:
        print("   Boardroom 스케줄: BOARDROOM_SCHEDULE_ENABLED=0 — 등록 생략\n", flush=True)

    if _phase35_daily_schedule_enabled():
        _ms_at = _morning_scraper_schedule_at()
        _ph_at = _phase35_curator_schedule_at()
        schedule.every().day.at(_ms_at).do(run_morning_scraper)
        schedule.every().day.at(_ph_at).do(run_phase35_curator)
    else:
        print("   Phase35 일일 심사·morning_scraper: PHASE35_SCHEDULE_ENABLED=0 — 등록 생략\n", flush=True)

    if _church_lyrics_schedule_enabled():
        schedule.every().wednesday.at("08:35").do(run_church_rename)
        schedule.every().saturday.at("08:30").do(run_church_pp_sync)
        schedule.every().saturday.at("09:00").do(run_church_lyrics)
        # 콘티가 늦게 올라와 11-15 가사가 통째로 빠졌다(11-14 09·11시 모두 콘티 없음) → 토요일 저녁까지 2시간마다 + 주일 아침
        for _at in ("11:00", "13:00", "15:00", "17:00", "19:00", "21:00"):
            schedule.every().saturday.at(_at).do(run_church_lyrics_retry)
        schedule.every().sunday.at("07:00").do(run_church_lyrics_retry)
        schedule.every().hour.at(":10").do(run_church_harvest)
        # 사역 일정: 명령이 '마지막 주일 다음 주' 인지 스스로 보고, 아니면 바로 끝남
        schedule.every().sunday.at("15:00").do(_spawn_church_lyrics, "roster-open")
        schedule.every().wednesday.at("20:00").do(_spawn_church_lyrics, "roster-remind")
        schedule.every().thursday.at("09:00").do(_spawn_church_lyrics, "roster-make")
        schedule.every(2).minutes.do(run_church_roster_sync)

    # 04:00 → 05:00 (12-06 사용자 승인): 챗봇 04:00 · 04:30 긱뉴스 35B 가 27B · 9B 와 같이 올라 스왑 · 시간 오염 위험 (12-06 은 E 측정과도 겹쳐 67.3s, 전주 35.6s)
    schedule.every().sunday.at("05:00").do(run_weekly_check)

    # cron_engine: 1분마다 due job 체크 (agent_bot 과 중복 시 파일 락으로 1곳만 실행)
    start_cron_worker_daemon(respect_agent_disable_env=False)

    print("📅 통합 스케줄러 시작")
    if has_gemini:
        print(f"   - arXiv 파이프라인: 매일 {_arxiv_pipeline_schedule_at()} · ARXIV_PIPELINE_SCHEDULE_AT")
        if _llm_debate_schedule_enabled():
            _bd = _llm_debate_batch_duration_sec()
            _bmsg = (
                "시간 제한 없음(백그라운드·.cron/llm_debate_batch_stdout.log)"
                if _bd <= 0
                else f"동기 최대 {_bd}s"
            )
            print(
                f"   - LLM 논문 토론 배치: 월~금 02:00 (주 5회, {_bmsg} · LLM_DEBATE_BATCH_DURATION_SEC)"
            )
        else:
            print(
                "   - LLM 논문 토론 배치: LLM_DEBATE_SCHEDULE_ENABLED≠1 — 등록 생략 "
                "(켜려면 .env에 LLM_DEBATE_SCHEDULE_ENABLED=1)"
            )
    if _boardroom_schedule_enabled():
        if _boardroom_schedule_daily():
            _bmode = f"매일(월~일) {_boardroom_schedule_time()}"
        else:
            _bmode = f"월~금 {_boardroom_schedule_time()}"
        print(
            f"   - Boardroom: {_bmode} (백그라운드, YES 1건만/없으면 스킵, 로그: .cron/boardroom_stdout.log)"
        )
    if _phase35_daily_schedule_enabled():
        print(
            f"   - morning_scraper: 매일 {_morning_scraper_schedule_at()} → morning_cache.json (동기)"
        )
        print(
            f"   - Phase35 YES 심사: 매일 {_phase35_curator_schedule_at()} (백그라운드, 로그: .cron/phase35_curator_stdout.log)"
        )
    else:
        print("   - Phase35/morning_scraper: PHASE35_SCHEDULE_ENABLED=0 — 등록 생략")
    if _church_lyrics_schedule_enabled():
        print(
            "   - 주일 찬양: 수 08:35 제목 정리 · 토 08:30 ProPresenter 사본 · 토 09:00 가사 게시 (콘티 없으면 토 11~21시 2시간마다 · 주일 07:00 재시도) · 매시 10분 체크된 가사 DB 저장 ("
            "로그: .cron/church_lyrics_stdout.log)"
        )
    else:
        print("   - 주일 찬양: NOTION_TOKEN 없음 또는 CHURCH_LYRICS_SCHEDULE_ENABLED=0 — 등록 생략")
    print("   - 주간 점검: 일 05:00 real40 → docs/experiments/foundation_1031/weekly.md (백그라운드, 로그: .cron/weekly_check_stdout.log)")
    print("   - cron_engine: 1분마다 due job 체크 → 텔레그램 선톡")
    poll_sec = _scheduler_poll_sec()
    print(f"   - 메인 루프 폴링: {poll_sec}s · SCHEDULER_POLL_SEC")
    print("   - 메인 봇: 별도 터미널에서 PYTHONPATH=. python3 -m apps.telegram_bot.main")
    print("   Ctrl+C로 종료\n")

    _startup_recover_missed_daily_jobs(has_gemini=has_gemini)

    while True:
        schedule.run_pending()
        time.sleep(poll_sec)


if __name__ == "__main__":
    main()
