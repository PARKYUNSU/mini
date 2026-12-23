# 운영 설정 목록 (맥미니 `.env`)

> 기준일 2026-12-03. 표의 값은 이날 `.env` 와 글자까지 대조했고, 날짜는 모두 2026년이다. `.env` 는 git 에 없다. **`.env` 를 바꾸면 이 문서도 같은 커밋에서 고친다.** 저장소가 공개이므로 비밀 값 · 개인 값은 적지 않는다.

**`.env` 를 잃으면:** `RAG_*` 는 코드 기본값으로 돌아간다. 기본값은 대부분 꺼짐(`0`)이고 나머지는 옛 값(초록 800자, 결론 v1, 답 모델은 기본 모델)이라 오류 없이 품질만 떨어진다. 복원은 이 표의 값을 다시 넣고, §3 의 키는 각 서비스에서 다시 받는다. `.env` 백업은 내장 디스크 `~/backups/mini/` 에 있다: 바꾸기 전 복사본은 `env_history/`(11-11 에 `.cron/env.bak*` 24개를 옮김 — 암호화 안 된 T7 에 비밀 값 복사본이 644 로 쌓여 있었다), 전체 백업은 [`ops/backup.sh`](backup.sh) 가 만드는 `YYYY-MM-DD/env.backup`. **앞으로 `.env` 를 바꾸기 전 복사본은 `~/backups/mini/env_history/` 에 600 으로 둔다(T7 · `.cron` 에 두지 않는다).**

## 1. RAG 기능 (57개, 켠 순서 · `RAG_METRIC_NAME_CHECK` 는 기각해 0 으로 적음)

켠 때는 라운드 문서와 `.env` 복사본(`env.bak*`, 지금은 `~/backups/mini/env_history/`) 시각으로 맞췄다. 날짜만 적은 앞쪽 4개(10-11 · 10-12)는 백업이 없던 때라 라운드 문서 기준이다. 측정 수치는 그 라운드의 dev · held-out 결과이고, 지금 다시 잰 값이 아니다.

| 설정 | 값 | 켠 때 | 하는 일 | 근거 라운드와 측정 |
|---|---|---|---|---|
| `RAG_ANSWER_MODEL` | `"yunsur_v13"` | 10-11 | 답 · 거르기 · 판정 · 결론 다시 쓰기에 쓰는 모델 | [`yunsur_v13`](../docs/experiments/yunsur_v13/README.md): 거짓 부정 41→0 (p 9e-13) |
| `RAG_CONTEXT_ABSTRACT` | `1` | 10-12 | 문서 블록마다 논문 초록을 붙인다 | [`abstract_context_1011`](../docs/experiments/abstract_context_1011/README.md): ok 127:112 (p .006), 날조 22:40 (p .011) |
| `RAG_PRESENCE_JUDGE` | `1` | 10-12 | 답 전에 정답 유무를 판정하고, '없음'이면 힌트를 준다 | [`presence_integration_1012`](../docs/experiments/presence_integration_1012/README.md): 정답 없음 일관 고지 0→12/21 (p .0005) |
| `RAG_HANZI_RETRY` | `1` | 10-12 | 답에 한자가 섞이면 한 번 다시 생성한다 | [`hanzi_retry_1012`](../docs/experiments/hanzi_retry_1012/README.md): 생성당 22.2% (기준 ≤ 25%) |
| `RAG_PRESENCE_GATE` | `1` | 10-14 23:14 | 수치 · 비교 · 목록 질문은 판정을 건너뛴다 | [`presence_gate_1014`](../docs/experiments/presence_gate_1014/README.md): '있는데 없다' 8→0 (p .0078) |
| `RAG_COMPARE_SPLIT` | `1` | 10-15 08:16 | 비교 질문의 두 대상을 따로 검색한다 | [`compare_split_1015`](../docs/experiments/compare_split_1015/README.md): 두 편 모두 검색 5→19/22 (p .0001), 비교 질문 +37초 |
| `RAG_EMB_CACHE` | `1` | 10-15 22:05 | 임베딩 로컬 캐시. 매일 수집 뒤 다시 만든다 | [`emb_cache_1015`](../docs/experiments/emb_cache_1015/README.md): 162문항 중앙 46.3→37.0초, 결과 동일 |
| `RAG_ABSTRACT_CHARS` | `2000` | 10-16 15:28 | 초록 글자 상한 (코드 기본 800) | [`abstract_full_1016`](../docs/experiments/abstract_full_1016/README.md): 수치 정답 17→25/27 (p .0078) |
| `RAG_LIST_MODE` | `1` | 10-16 18:30 | 목록 질문 전용 답 형식 | [`list_mode_1016`](../docs/experiments/list_mode_1016/README.md): 정답 인용 24→31 (p .0156) |
| `RAG_LIST_SLOTS` | `1` | 10-16 19:31 | 목록 답에 번호 칸을 준다 | [`list_slots_1016`](../docs/experiments/list_slots_1016/README.md): 정답 인용 31→59 (p .0215), +18초 |
| `RAG_HELPER_MODEL` | `"yunsur_v13"` | 10-17 06:50 | 라우터 분류 · 검색어 재작성 모델. 답 모델과 같게 두어 모델 교체를 없앤다 | [`helper_model_1016`](../docs/experiments/helper_model_1016/README.md): 응답 중앙 70.0→56.1초 |
| `RAG_JUDGE_SHARED_PREFIX` | `1` | 10-17 10:14 | 판정이 답 프롬프트 앞부분의 캐시를 함께 쓴다 | [`judge_cache_1017`](../docs/experiments/judge_cache_1017/README.md): 응답 중앙 59.2→43.4초 |
| `RAG_HISTORY_GATE` | `1` | 10-20 02:03 | 이어지는 질문에만 대화 기록을 넣는다 | [`history_gate_1019`](../docs/experiments/history_gate_1019/README.md): 오염된 답 4→0 (p .125, 유의 아님). +7초를 알고 사용자가 결정 |
| `RAG_EXTERNAL_SEARCH` | `1` | 10-20 22:48 | 판정 '없음' · 목록 질문에 OpenAlex 외부 검색을 덧붙인다 | [`external_search_v3_1020`](../docs/experiments/external_search_v3_1020/README.md): '2' 1편 이상 12/15, 무관 13/50 |
| `RAG_MERGE_SAME_PAPER` | `1` | 10-21 12:27 | 같은 논문을 인용한 항목을 합친다 | [`merge_same_paper_1021`](../docs/experiments/merge_same_paper_1021/README.md): 같은 논문 두 항목 13→0 (real40) |
| `RAG_FOLLOWUP_REUSE` | `1` | 10-21 14:27 | 공백 뺀 25자 이하 이어지는 질문에 직전 컨텍스트를 다시 쓴다 | [`followup_reuse_1021`](../docs/experiments/followup_reuse_1021/README.md): 주 지표 6/7 (p .031). 25자 규칙은 오발동 때문에 사후 추가 |
| `RAG_CONCLUSION_REWRITE` | `1` | 10-21 17:43 | 결론을 따로 다시 쓴다 | [`conclusion_rewrite_1021`](../docs/experiments/conclusion_rewrite_1021/README.md): 주 · 보호 통과, 답마다 약 +18초 · 12-03 플래그 없이 바뀜: 결론 숫자 검사가 2–20 영어 숫자 낱말(nine 등)도 같은 숫자로 본다(d23ec37, H18) |
| `RAG_CONCLUSION_PROMPT` | `v2` | 10-21 22:53 | 결론 입력에서 본론을 빼고 초록의 결과 · 대상 문장을 규칙으로 뽑는다 (코드 기본 v1) | [`conclusion_rewrite_1021`](../docs/experiments/conclusion_rewrite_1021/README.md) §8: 사전 기준 통과 |
| `RAG_ABSTRACT_TAIL_CHECK` | `1` | 10-22 07:40 | 잘린 초록 청크에도 초록을 붙인다 (버그 수정) | [`abstract_tail_1021`](../docs/experiments/abstract_tail_1021/README.md): 효과 지표 변화 없음 (4:4) |
| `RAG_CITE_CLEANUP` | `1` | 10-22 10:57 | 인용 중복과 문서 번호 노출을 정리한다 | [`cite_cleanup_1022`](../docs/experiments/cite_cleanup_1022/README.md): 인용 중복 답 11→0 (real40) |
| `RAG_RELEVANCE_FILTER` | `1` | 10-22 14:32 | 관련 없는 문서를 답 전에 뺀다. 제목에 고유 이름이 든 문서는 지킨다 | [`relevance_filter_1022`](../docs/experiments/relevance_filter_1022/README.md): 정답 아닌 인용 98→77 (19:3, p .0009) |
| `RAG_PAPER_BLOCKS` | `1` | 10-22 22:38 | 논문당 한 블록, 라우터 5편 | [`paper_blocks_1022`](../docs/experiments/paper_blocks_1022/README.md): 효과 없음 (7:6), 중복 정리용 |
| `RAG_COND_CHECK` | `1` | 10-26 07:37 | 질문의 기간 조건으로 거르고 편수를 알린다. 기간에 맞는 문서가 없으면 기간 밖 문서로 답하되 서론 첫 문장을 코드가 고정하고 서론 · 결론의 요청 연도 단정 문장을 뺀다, DB 밖(OpenAlex) 목록도 요청 기간만(코드 변경 11-13, `.env` 그대로 — [`answer_issues_1113`](../docs/experiments/answer_issues_1113/README.md)) | [`qcond_rule_1025`](../docs/experiments/qcond_rule_1025/README.md): 조건 문제 있는 질문 18→2/38 (16:0, p < .0001) |
| `RAG_LIST_FINDINGS` | `1` | 10-26 10:55 | 목록 항목에 결과 문장을 넣는다 | [`list_findings_v2_1026`](../docs/experiments/list_findings_v2_1026/README.md): 배경만 쓴 항목 16→1 |
| `RAG_LIST_ABS_CHARS` | `400` | 10-26 10:55 | 목록 항목의 초록 상한 (코드 기본 500) | [`list_findings_v2_1026`](../docs/experiments/list_findings_v2_1026/README.md) |
| `RAG_BODY_NUM_CHECK` | `1` | 10-26 10:55 | 본문 숫자를 출처 블록과 대조한다 | [`list_findings_v2_1026`](../docs/experiments/list_findings_v2_1026/README.md) |
| `RAG_FILTER_BEFORE_CUT` | `1` | 10-28 20:10 | 15→5 자르기 전에 거른다 | [`filter_before_cut_1028`](../docs/experiments/filter_before_cut_1028/README.md): '2' 199→218 (13:2, p .0074) |
| `RAG_FILTER_NONE_KEEP` | `1` | 11-14 09:33 | 거르기가 '관련: 없음' 이면 다 남기지 않고 검색 1 위(+ 이름 보호 문서)만 | [`filter_none_1114`](../docs/experiments/filter_none_1114/README.md): held-out '없음' 10 문항, 빠지는 문서 29/32 무관 · 관련 다 잃음 1 · 정답 잃음 0 |
| `RAG_ROUTER_RESEARCH` | `1` | 10-29 07:00 | 라우터 경로도 15편을 다시 검색한다 | [`router_research_1028`](../docs/experiments/router_research_1028/README.md): '2' 219→247 (27:2, p 1.6e-6), +7.7초 |
| `RAG_NODOC_KEEP_CONCLUSION` | `1` | 10-29 08:22 | 판정 '없음'이면 결론 다시 쓰기를 건너뛴다 | [`nodoc_conclusion_1029`](../docs/experiments/nodoc_conclusion_1029/README.md): 모순 답 6→0 (p .031), −20초 |
| `RAG_NAME_LOOKUP` | `1` | 11-01 08:14 | 질문 속 고유 이름으로 논문을 찾아 앞에 둔다 | [`name_lookup_1101`](../docs/experiments/name_lookup_1101/README.md): held-out 이름 정답 상위 5 안 2/4→4/4 |
| `RAG_FIX_PDF_DECIMAL` | `1` | 11-07 09:18 | PDF 본문의 깨진 소수점 `87 _._ 5%` 를 컨텍스트에서 `87.5%` 로 고친다. 재색인 없음 | [`pdf_decimal_1107`](../docs/experiments/pdf_decimal_1107/README.md): 깨진 소수점 15곳→0곳, 보호 통과. 조각 오류는 양쪽 0 이라 효과는 재현 안 됨. 버그 수정 |
| `RAG_ANSWER_REPEAT_PENALTY` | `1.0` | 11-13 17:29 | 답 호출의 반복 억제(코드 기본 1.18). 다른 호출은 1.18 그대로. 되돌리기: 이 줄을 지우고 봇 재시작 | [`penalty_1113`](../docs/experiments/penalty_1113/README.md): 깨진 음차 용어 7/40→0/40 (p .016), 120 held-out 깨진 답 4→2 · 보호 P1–P6 통과(P7 시간은 35b 끼어듦으로 무효, 참고 +0.7초). 11-20 까지 운영 로그로 시간 · 깨짐 · 되풀이 확인 |
| `RAG_ITEM_REWRITE` | `1` | 11-14 23:08 | 답을 낸 뒤 본론 항목(인용 논문 하나)을 그 논문 블록만 보고 2~3 문장으로 다시 쓴다. 문서 밖 숫자 · 한자 · 짧아짐이면 원래 항목 유지, 앞에서 최대 4 항목(`RAG_ITEM_REWRITE_MAX`), 목록 모드 제외. 문항 시간 +7s | [`item_rewrite_1114`](../docs/experiments/item_rewrite_1114/README.md): v2 held-out 쌍 72:9 p 2.5e-13, 보호 전부 통과. 숫자 순서 · 짝 바뀜은 못 잡음(새 쪽 2 건) |
| `RAG_QUERY_HIST_TURNS` | `1` | 11-15 | 논문 질문 검색어 재작성에 넣는 대화 기록을 직전 1턴만(코드 기본 2). 2턴이면 9B 가 두 턴 전 주제로 검색어를 만들었다 | [`query_hist_1115`](../docs/experiments/query_hist_1115/README.md): held-out 이어지는 질문 12:2 p 0.013, 새 논문 찾기 9:0, 독립 검색어 바뀜 0 |
| `RAG_FORMAT_FIX` | `1` | 11-17 | 항목 · 결론 다시 쓰기에 영어 용어 그대로 규칙, 한글 뒤 라틴 소문자 섞인 다시 쓰기 거부, 최종 답 한자 지우기, '없음' 답에 관련 연구 있으면 고정 문장을 '직접 다룬 연구는 없고 가장 가까운 연구' 로 | [`format_fix_1117`](../docs/experiments/format_fix_1117/README.md): held-out 30 깨짐 · 모순 답 7:0 p 0.016, 쌍 7:4:19, 시간 −1.3s |
| `RAG_JUDGE_AGG` | `1` | 11-17 | '없음' 판정을 9B 대신 27B(`RAG_DOC_JUDGE_MODEL`, 기본 `qwen3.6:27b-q4_K_M`) 문서별 직접/부분/무관 집계로: 직접 있으면 있음 · 부분만이면 '없음'(가장 가까운 연구) · 전부 무관이면 '없음'(가장 가까운 문구 없음). 27B 17GB 상주 | [`judge_agg_1117`](../docs/experiments/judge_agg_1117/README.md): held-out '없음' 여부 맞음 19→25 (6:0 p 0.031), 쌍 6:5:19, +3.6s |
| `RAG_AGG_SLOTS` | `1` | 11-17 | `RAG_JUDGE_AGG` 판정대로 답 틀: 직접 · 부분 문서마다 한 칸(부분은 `(관련 연구)`), 무관 문서는 칸 없음, 전부 무관이면 칸 없이 '없음' 문장. 이때 `NO_DOC_HINT` 안 붙임 | [`agg_slots_1117`](../docs/experiments/agg_slots_1117/README.md): 확인 라운드(L01–L30) 무관 인용 23→8 (9:0 p 0.0039), 직접 모두 인용 6:0, 쌍 9:3:18, −6s. 결함: 전부 무관 답 뒤 `[ID]` 5/30 |
| `RAG_EXT_PROMOTE` | `1` | 11-17 | 판정 집계 (b)/(c) 때 답 전에 OpenAlex 후보(arXiv ID · 초록 200자+ 최대 4편)를 27B 로 판정해 직접 · 부분 최대 2편을 본문 칸으로 승격, 승격분은 📎 부록에서 빠짐 | [`ext_promote_1117`](../docs/experiments/ext_promote_1117/README.md): K+L 60 쌍 16:2 p 0.0013 · 승격 정밀도 18/19 · +4.5s · W06 2311.11123 본론 1번 |
| `RAG_COND_KEEP` | `1` | 11-18 | 질문 조건(언어 · 문서 유형 · 분야 · 비교 대상)을 27B 로 뽑아(판정이 돌면 문서 판정 뒤 같은 앞부분으로 따로 호출 — 11-24 분리, 30a206c) 다룬 문서가 없으면 서론 머리에 "'X' 조건을 직접 다룬 연구는 … 찾지 못했고" 를 넣고, 문서 유형 · 분야 표현은 답에서 바꾸지 말라고 지시 | [`cond_keep_1118`](../docs/experiments/cond_keep_1118/README.md): 확인 라운드 N01–N30 쌍 10:2 p 0.039 · 거짓 '찾지 못' 25%(경계) · +7.1s; 분리(§9, 11-24 재시작): 27B 라벨 단독 판정과 같음 · golden 6→4 · +12.5s(한도 0.5s 초과, 사용자 승인) |
| `RAG_SLOT_FILL` | `1` | 11-24 | 칸 틀(직접 · 부분) 답에서 한 항목 안 같은 이름 머리 반복을 지우고, 칸 받은 논문 중 본론에 인용이 없는 논문만 그 논문 블록 하나로 항목을 만들어 붙인다(검사: 길이 · 한자 · 문서 밖 숫자). 빠진 칸이 없으면 LLM 호출 없음. 같은 날 외부 승격 블록 구분자 버그 수정도 반영 | [`slot_fill_1124`](../docs/experiments/slot_fill_1124/README.md): 빠진 칸 4→1 · 채운 항목 오류 0 · 쌍 1:1 · 안 걸린 문항 3/3 같음 · 걸린 문항만 +4–7s |
| `RAG_EXT_PROMOTE_A` | `1` | 11-24 | 칸 틀 질문이면 문서 판정과 동시에 OpenAlex 검색을 미리 시작하고, 판정 집계가 (a) 여도 외부 승격(후보 4 · 직접/부분 최대 2편)을 돌린다. 승격 판정은 27B 라 문서 판정 뒤에 차례로 돈다. 짝 플래그 `RAG_EXT_LIST_JUDGE`(📎 목록 판정)는 기각, 0 | [`ext_promote_a_1124`](../docs/experiments/ext_promote_a_1124/README.md): dev golden 누락 5→3(W07 SAFE) · (a) 승격 쌍 9:2:4 · 정밀도 28/30 · 전체 중앙 +2.7s(승격 문항만 중앙 +~19s) |
| `RAG_COMBO_NOTE` | `1` | 11-25 | 최종 답 결론에서 "…를 결합/병행하는 것이 효과적·바람직" 꼴 권고 문장 끝에 "(이 조합 자체는 논문에서 검증되지 않았습니다)" 를 붙인다(5차 피드백 U2). 논문 자체 결과("결합한 시스템이 효과적임을 보여준다")는 두다. 같은 라운드의 결론 누락 검사 `RAG_CONCL_CHECK` 는 기각, 0 | [`concl_check_1125`](../docs/experiments/concl_check_1125/README.md) §6: 저장 고유 답 8,343 중 28 에 붙음, 모두 권고 꼴 |
| `RAG_TERM_FIX` | `1` | 11-18 | 알려진 잘못된 음차 고정 표(차킹 · 채킹 · 청크링 → 청킹, 허할루시네이션 → 환각, 판판 → 판정자, CoT-라울러 → CoT 근거 설명) · 본론 항목 '제목: 요약' 꼴 보완 | [`term_fix_1118`](../docs/experiments/term_fix_1118/README.md): 저장 답 1,974 중 103 바뀜 · 비자명 제목 28 중 26 맞음 · 틀린 정보 0 · 12-03 플래그 없이 바뀜: 용어 사전 4건(대체 이름 · 인스턴스 채우기 · 온톨로지 · 판정자 유도, f7b18a3) · 12-08 '판사 안내' → 판정자 유도 |
| `RAG_ANSWER_SEED` | `0` | 11-18 | 답 생성(v13) seed 고정 — temperature 0.2 그대로, 같은 입력이면 같은 답(실행 간 인용 흔들림 없앰). temperature 0(`RAG_ANSWER_TEMP=0`)은 쌍 1:4 로 미달 | [`stable_1118`](../docs/experiments/stable_1118/README.md): dev 10×3 인용 같음 8→10/10 · golden 12→12 · L30 쌍 1:3(경계) · −3.6s |
| `RAG_REC_MODE` | `1` | 11-26 23:24 | 추천 질문(동사꼴 정규식)이면 칸을 후보 이름 / 무엇인지 / 근거 / 한계·조건으로, 결론을 "…이면 A, …이면 B" 로 쓰고, (a) 판정이어도 📎 외부 검색을 돌린다(검색어는 `rec_query` 로 군말 뺌) | 7차 r7(.cron/work_1127/report_7th_final.md): H19 ESG 특화 LLM 2편 인용, 시간 p50 53.6→53.8s, W 3회 같음 |
| `RAG_DROP_N_CITES` | `1` | 11-26 23:24 | 27B 가 N 으로 본 논문만 인용한 본론 항목 · 결론 문장을 지운다 | 7차 r7: W03 N 논문(2506.00281) 인용 제거 · 12-03 플래그 없이 바뀜: 결론 문장을 지울 때 줄바꿈 · 줄머리표를 보존(e406f3c) |
| `RAG_REC_POOL` | `10` | 11-26 23:24 | 추천 · 방법 질문이면 거르기 통과 상위 10편을 27B 로 판정해 D → P 순으로 5칸을 채운다(그 밖 질문은 5편 자르기 그대로) | 7차 r7p: H18 RAGChecker 답 본문 진입, 해당 질문만 +9~19s. 짝 플래그 `RAG_JUDGE_STRUCT`(구조 판정)는 N→P 2→9 로 0 유지 |
| `RAG_COND_PROMOTE` | `1` | 11-28 | 운영 판정은 그대로 두고, 운영 N 문서 중 일반 명사(`cond_keep._GENERIC`, '기업' 포함) 아닌 질문 조건을 다룬 문서가 있으면 few-shot 과제 판정(27B 1회)을 더 돌려 P 로 나오면 P 로만 올린다(D 는 안 낮춤). 올릴 문서가 없으면 건너뜀 | [`.cron/work_1127e`](../.cron/work_1127e/report_fs.md) 기존 결과 103쌍 72.8→77.7% · N→P 2 그대로; held-out G01~G12 사람 판정 👍 9→10(G11) · 회귀 0 · 무관 인용 0; 사전 게이트로 few-shot 판정 W 2→0 · H 7→1 · G 6→2 회(승격 결과 같음) |
| `RAG_CONCL_BODY_CHECK` | `1` | 12-01 | 결론 문장이 본론에 남지 않은 문서(무관 판정으로 지운 항목 등)의 영어 이름을 말하면 그 문장을 지운다. 한국어로 옮긴 이름은 못 잡음 | 12-01 P3 3차: 저장 답 140개 오프라인 적용 — 지운 문장 8(모두 D03 'IBM Data Quality Toolkit' 꼴) · 오탐 0 · 사용자 승인 |
| `RAG_FINDINGS_ABS_ONLY` | `1` | 12-03 08:33 | 결론 다시 쓰기(v2)에 넘기는 논문 결과 문장을 초록에서만 뽑는다(본문 청크의 참고문헌 줄이 결과 문장으로 들어가던 것, D02) | [`report_heldout_fix`](../.cron/work_1201/p4/report_heldout_fix.md) (사본 1,663,676행): held-out 12문항 사람 판정 ① 👍9 · ② 👍7 · ③ 👍8 → 사용자 채택(A) |
| `RAG_CHUNK_CLEAN` | `1` | 12-03 08:33 | 컨텍스트 본문 청크에서 참고문헌 · Keywords 구간을 지운다(검색은 그대로, 다 지워지면 초록만) | 같은 라운드(A2) · 판정 입력 바이트 같음 확인(W02 가르기) |
| `RAG_ITEM_REWRITE_FRESH` | `1` | 12-03 08:33 | 항목 다시 쓰기 · 칸 채우기가 지금 항목을 숨기고 질문 원문 대신 요소 낱말만 받아 그 논문 블록에서 새로 쓴다(질문 낱말로 바꿔 쓰기 막기, W08) | 같은 라운드(B) |
| `RAG_QUERY_MERGE_FILL` | `1` | 12-03 08:33 | 9B 거르기 뒤 5편이 안 차면 표준 용어 검색어로 다시 찾아 새 후보만 거르고 27B 판정한 D · P 를 빈자리만큼 붙인다(FILL, 찬 문항은 안 바꿈). 판정은 채운 문서 없이 기준과 같은 입력으로, 채운 문서는 채우기 단계 라벨을 쓴다 | 같은 라운드: held-out ③ 채우기 발동 3/12 · W02 하락 원인이 FILL 이라 판정 입력 분리(e406f3c) 뒤 W02 DDDPD. 12-24: 새 후보를 기준 문서와 한 묶음으로 판정(새 후보 라벨만 씀) — 무관 논문이 부분으로 올라오던 것 줄임. 라벨 기준은 미달(관련 문서 5편이 무관으로, 한도 1)이었으나 답 비교(나아짐 4 · 조금 나빠짐 1)와 held-out H1–H10 답을 보고 사용자가 채택. 알려진 부작용: H9 결론이 OntoMetric 을 SASB 분류 연구처럼 적음 |
| `RAG_CONCL_GROUND` | `1` | 12-03 08:33 | 추천형 결론의 권고 짝(후보 · 상황)을 27B 가 후보 논문과 대조: 일부만 근거 없으면 짝 단위로 지우고, 전부 없으면 일반 결론 v2 로 다시 쓰고, 그것도 탈락하면 "어떤 후보를 고를지 권고할 근거는 문서에 없습니다." 수치를 묻는 질문은 결론에 본론 숫자를 남긴다. 인용 0 결론은 다시 쓰기 전 결론으로 되돌리거나 [ID] 를 붙인다 | 같은 라운드(수정 1 · 막는 것 3 · P01 대체): P01 · P09 · H18 · W05 · D02 결론 전문 확인 · 12-08 플래그 없이 바뀜: 조건 없는 '…하는 것이 권장된다/바람직하다/추천한다' 꼴도 권고 검사 대상(_ADVISE_FLAT, 3320bb8). 저장 답 14건 중 근거 없음 5건 포착 · 근거 있음 8건 유지 · 12-08 trace에 flat 칸 기록(f8d6a87, 동작 변화 없음) · 12-09 우회 두 곳 막음(concl-gap 1466f53 · 525a379): 일반 결론으로 다시 쓴 뒤 권고 문장 재검사(맞으면 27B 없이 지움 · 비거나 인용 0 이면 고정 문장), '없음' 판정 추천 질문도 짝 검사(결론이 비었을 때만 고정 문장), trace 에 검사 전 결론 · 짝별 판정 · 재검사 칸. J172 · J173 대상 문장 지움 · 저장 답 14/14 · P01·P06·P09 그대로 |
| `RAG_CMP_GATE_STRICT` | `1` | 12-03 08:33 | 비교 게이트에서 '비교해 평가한' 같은 서술형 '비교' 를 뺀다(빼기만, 새로 걸리는 질문 0) | 같은 라운드(수정 2): 저장 질문 121개 중 게이트 10→7, 새로 걸림 0, 빠짐 P01 · P05 · P10 |
| `RAG_METRIC_NAME_CHECK` | `0` | 12-03 08:33 | (기각) 결론 · 본론의 지표 이름 옆 숫자를 문서와 대조해 지우기(D). `log` 는 지웠을 숫자만 기록 | 같은 라운드: held-out D 기록에서 사람 판정 오탐(P07 73.8%) → 사용자 기각, 명시적으로 0 |

## 2. 그 밖 설정 (값 공개 가능)

| 묶음 | 설정 | 값 | 하는 일 |
|---|---|---|---|
| 모델 | `LOCAL_LLM_MODEL` | `"qwen3.5:9b"` | 잡담 · 계획 · 코딩 폴백 모델. 코딩 폴백과 묶여 있어 바꾸지 않는다 |
| 모델 | `GROQ_CODING_MODEL` | `"openai/gpt-oss-120b"` | 코딩 모델 |
| 모델 | `OLLAMA_KEEP_ALIVE` | `"30m"` | 모델을 메모리에 두는 시간 (10-18 01:54 설정) |
| 모델 | Ollama 앱 `context_length` (`.env` 아님, 앱 설정 DB) | `8192` | 모델 컨텍스트 창. 4096 이면 이어지는 질문 답이 항목 중간에서 잘렸다(11-16 변경, [`trunc_1115`](../docs/experiments/trunc_1115/README.md)) |
| 경로 | `CHROMA_DB_PATH` | `"/Volumes/T7 Shield/mini-chroma-rebuild2"` | 논문 DB 폴더 (T7) |
| 경로 | `CHECKPOINT_DB_PATH` | `"/Users/yunsupark/Library/Application Support/mini-agent/agent_checkpoints.db"` | 대화 체크포인트 DB (내장 디스크) |
| 수집 | `ARXIV_PIPELINE_SCHEDULE_AT` | `01:00` | arXiv 수집 시각 |
| 수집 | `ARXIV_INGEST_BATCH_SIZE` | `50` | 한 번에 읽는 메타 수 |
| 수집 | `ARXIV_INGEST_MAX_SCAN` | `400` | 최대 스캔 메타 수 |
| 수집 | `ARXIV_INGEST_TARGET_NEW` | `10` | 하루 신규 목표 편수 |
| 수집 | `ARXIV_HF_DAILY_TOP` | `20` | HF Daily 상위 편수 (`hf_coverage_1012`) |
| 스케줄 | `SCHEDULER_POLL_SEC` | `30` | 스케줄러 확인 주기(초) |
| 스케줄 | `MORNING_SCRAPER_SCHEDULE_AT` | `07:30` | 아침 캐시 시각 (`PHASE35_SCHEDULE_ENABLED` 에 묶여 있어 안 돎) |
| 스케줄 | `PHASE35_SCHEDULE_ENABLED` | `0` | YES 심사 끔 (마지막 실행 05-28) |
| 스케줄 | `PHASE35_CURATOR_SCHEDULE_AT` | `08:00` | YES 심사 시각 (꺼져 있어 안 돎) |
| 스케줄 | `LLM_DEBATE_SCHEDULE_ENABLED` | `0` | 논문 토론 배치 끔 |
| 스케줄 | `AGENT_BOT_CRON_WORKER` | `0` | 봇 프로세스 안 cron worker 끔 |
| 봇 | `BOT_PROGRESS` | `1` | 접수 메시지를 🔎 검색 → ⚖️ 판정 → ✍️ 작성 → 다듬기 → ✅ 완료(N초)로 고쳐 쓴다 (11-26 23:24) |
| 봇 | `BOT_FEEDBACK_REACTIONS` | `1` | 답 메시지의 👍/👎 이모지 반응을 버튼과 같은 기록에 `source=reaction` 으로 남긴다 (11-26 23:24) |
| 회의 배치 | `BOARDROOM_SCHEDULE_ENABLED` | `0` | 회의 배치 스케줄 끔 |
| 회의 배치 | `BOARDROOM_SCHEDULE_DAILY` | `1` | 주말 포함 매일 실행 (`0` 이면 월~금. 스케줄이 꺼져 있어 안 돎) |
| 회의 배치 | `BOARDROOM_MINUTES_OLLAMA_MAX_CHARS` | `8000` | 회의록 입력 상한 |
| 회의 배치 | `BOARDROOM_MINUTES_OLLAMA_PER_MSG_CHARS` | `3500` | 발언당 입력 상한 |
| 회의 배치 | `BOARDROOM_TURN_CONTEXT_CHARS` | `6000` | 차례당 맥락 상한 |
| 회의 배치 | `BOARDROOM_OLLAMA_TIMEOUT_SEC` | `1800` | 호출 제한 시간 |
| 회의 배치 | `BOARDROOM_CTO_NUM_PREDICT` | `1200` | CTO 발언 토큰 상한 |
| 회의 배치 | `BOARDROOM_MINUTES_REPEAT_LAST_N` | `2048` | 회의록 반복 억제 범위 |
| 회의 배치 | `BOARDROOM_MINUTES_REPEAT_PENALTY` | `1.25` | 회의록 반복 억제 강도 |
| 회의 배치 | `BOARDROOM_MINUTES_TEMPERATURE` | `0.5` | 회의록 온도 |

## 3. 값을 적지 않는 키

이름만 적는다. 값은 `.env` 에만 있다.

- **API 키 · 토큰:** `GEMINI_API_KEY` · `GEMINI_API_KEY_2` ~ `GEMINI_API_KEY_20`, `TELEGRAM_TOKEN`, `E2B_API_KEY`, `WEATHER_API_KEY`, `TAVILY_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `NOTION_TOKEN`, `OPENALEX_API_KEY`
- **개인 · 기기 값:** `ALLOWED_CHAT_ID`, `TUYA_LOCAL_KEY`, `TUYA_PLUG_IP`, `TUYA_DEVICE_ID`, `TUYA_PROTOCOL_VERSION`, `NOTION_SUNDAY_DB_ID`, `NOTION_LYRICS_DB_ID`, `CHURCH_LYRICS_SKIP`, `PROPRESENTER_URL`(교회 ProPresenter Tailscale 주소, 11-17 · 토 08:30 찬양 사본 GET), `PROPRESENTER_LIBRARY`(=찬양), `NOTION_ROSTER_DB_ID`(방송팀 '사역 일정' DB, 12-01) · `CHURCH_ROSTER_DP/CP/AD/TD`(역할별 가능 인원, 12-01), `NOTION_SPECIAL_DB_ID`(특송 신청 DB · 노션 폼 응답, 12-03), `NOTION_BULLETIN_DB_ID`(주보 DB) · `NOTION_NOTICE_DB_ID`(광고 신청 DB · 폼, 12-08; 마감 `CHURCH_BULLETIN_DEADLINE_HOURS` 운영 12 = 토 오전 11:59 까지(12-08), 비우면 24 = 금 23:59; 허브 링크 `CHURCH_NOTICE_FORM_URL` = 공개 폼 notion.site 주소, 12-08), `CHURCH_TELEGRAM_TOKEN` · `CHURCH_TELEGRAM_CHAT_ID`(교회 전용 봇 · 담당자 그룹: 새 특송 · 새 광고 · 광고 마감, 비우면 관리자에게)
- **주소:** `OLLAMA_HOST`, `CHROMA_SERVER_URL`

## 4. `.env` 밖 설정

- **launchd · 실행기:** [`ops/launchd/`](launchd/README.md). 지금 등록 상태와 내장 디스크 자료는 [`newmac_1105`](../docs/experiments/newmac_1105/README.md) §1 에 있다.
- **Ollama 모델:** [`ops/modelfiles/`](modelfiles/) 와 `newmac_1105` §1.
- **Ollama 컨텍스트:** 설정이 아니라 기본값 4096 이다(11-03 확인, `.env` · 코드 · launchctl 어디에도 없음). 새 맥미니에서는 기본값이 달라지므로 `OLLAMA_CONTEXT_LENGTH` 를 명시한다.
- **주석으로 남긴 옛 값:** `.env` 의 주석 줄에 옛 `RAG_ANSWER_MODEL` 이 있다.
- **접어 둔 플래그:** 코드에는 있고 `.env` 에 없어 꺼진 것들(`RAG_TOPIC_SPLIT` 등)은 `newmac_1105` §7 의 접은 라운드에서 본다.
