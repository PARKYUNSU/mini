# 백로그

착수 시점은 따로 정한다. 항목마다 근거 문서를 붙인다.

## ESG · 공시 문서 수집 때 Docling 500m 쓰기 (12-02 기록)

- 근거: Docling 비교 12-02 — 30편 242쪽.
  - 표 수치 재현: ESG 74 → 95%, 논문 92 → 97%.
  - 지금 방식(pymupdf4llm)의 약점: 깨진 소수점, 행이 `<br>`로 한 칸에 몰림, 국문 보고서 표를 놓침.
  - 500m 속도와 메모리: 4.66 s/쪽, 최대 5.8 GB.
  - 논문 코퍼스에는 보류(답이 표를 거의 안 씀 · 전체 다시 파싱 약 9.5일).
- 할 일:
  1. ESG · 공시 문서 수집 경로에서만 Docling `granite_docling_v2_500m`(MLX)을 쓴다. 표 있는 쪽만 Docling, 나머지 쪽은 지금 방식.
  2. 봇과 같이 돌 때 응답 시간을 잰다. 질문을 보내면서 변환을 돌린다. 12-02 비교 때는 봇 질문이 0건이라 재지 못함.
  3. 소수점 · 쉼표 오독 검사. 12-02에 국문 보고서 `451.14 → 451,14` 오독이 있었다. Docling 수치가 PDF 글자층 수치와 다르면 글자층 값을 쓴다.
  4. 표 칸의 LaTeX(`\pi_{0.5}`, `10^{-4}`)를 평문으로 바꾼다.
- 설치 위치: 맥미니 `/Volumes/T7 Shield/docling/` — 별도 venv(docling 2.155.0 · mlx-vlm 0.8.2), 모델 `models/granite-docling-v2-500m-mlx`(1.1G) · `models/granite-docling-v2-2b-mlx`(3.0G). 모델은 지우지 않는다.
- 실행: `HF_HUB_OFFLINE=1 venv/bin/docling FILE.pdf --vlm-model granite_docling_v2_500m --artifacts-path artifacts --to json --to md`. 받은 -mlx 폴더를 `artifacts/ibm-granite--granite-docling-v2-500m`로 연결해 둠.
