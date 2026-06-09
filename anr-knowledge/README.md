# ANR Knowledge Pipeline

Cline 대화 로그에서 "해결된 ANR 분석" 사례를 구조화된 지식 자산으로 축적하고,
나중에 에이전트가 새 분석 시 과거 사례를 참조(RAG)하게 하는 파이프라인.

## 구성

```
extractor/
  extract_cases.py        # cline 로그 -> 케이스 후보 (검토 큐)
  case_index.py           # 검토 확정 + 인덱스 빌드/쿼리
  schema/case_schema.json # 케이스 스키마
  review-queue/           # 추출됐지만 사람 확인 대기 (로컬)
  anr-cases/              # 공유 Git repo 로 둘 부분
    cases/*.json          #   확정 케이스 (1건 = 1파일)
    index/lexical.json    #   검색 인덱스
```

## 전체 흐름

1. 엔지니어가 평소처럼 cline 으로 ANR 분석 (기존 워크플로우 그대로)
2. 주기적으로 (cron / 수동) 추출 실행:
   ```
   export CASE_AUTHOR=$(whoami)
   python extractor/extract_cases.py extract-all
   ```
   → ANR 키워드 1차 필터 → LLM 이 "해결됨" 판정한 것만 `review-queue/` 에 적재
3. 사람이 `review-queue/*.json` 을 눈으로 확인 (오분류·민감정보 거름)
4. 확정:
   ```
   python extractor/case_index.py promote <case_id>
   ```
   → `anr-cases/cases/` 로 이동
5. 인덱스 재생성 후 공유 repo 에 커밋:
   ```
   python extractor/case_index.py build
   cd anr-cases && git add . && git commit -m "add case <id>" && git push
   ```
   (품질 게이트가 필요하면 push 대신 PR)

## 환경변수

| 변수 | 용도 | 기본값 |
|---|---|---|
| `CLINE_STORAGE_DIR` | cline 로그 경로 강제 지정 (VSCodium/Insiders 등) | OS별 자동탐지 |
| `EXTRACTOR_MODEL` | 추출용 모델 | claude-sonnet-4 |
| `ANTHROPIC_API_KEY` | LLM 호출 키 (사내 게이트웨이면 call_llm 교체) | - |
| `CASE_AUTHOR` | 케이스 작성자 표기 | unknown |
| `REVIEW_QUEUE_DIR` / `CASES_DIR` / `INDEX_DIR` | 경로 override | 위 구조 |

## 에이전트가 과거 사례를 참조하게 하기 (RAG)

글로벌 룰 파일(.clinerules)에 아래를 추가하면, 분석 시작 시 에이전트가 먼저 유사 사례를 조회한다.
parser/rules 와 함께 install stub 로 배포하면 된다.

```markdown
## ANR 분석 시 과거 사례 우선 참조

덤프 분석을 시작하기 전에, 반드시 먼저 과거 해결 사례를 조회한다:

1. anr_parser 로 덤프를 파싱해 핵심 스택과 증상 키워드를 뽑는다.
2. 그 키워드로 사례 인덱스를 조회한다:
   `python case_index.py query "<핵심 스택 + 증상 키워드>"`
3. 반환된 top 사례의 diagnosis_path / root_cause / resolution 을
   현재 덤프와 대조한다.
4. 유사 사례가 있으면 보고서에 "유사 과거 사례: <case_id>" 로 인용하고,
   그 진단 경로를 출발점으로 삼되 현재 덤프로 반드시 재검증한다.
5. 유사 사례가 없으면 평소대로 처음부터 분석한다.

과거 사례는 참고이지 정답이 아니다. 항상 현재 덤프로 검증할 것.
```

## 확장 메모

- **lexical → vector**: `case_index.py` 의 build/query 를 임베딩 기반으로 교체 가능.
  한국어 혼용이라 다국어 임베딩 모델(예: multilingual-e5) 권장. 현재 lexical 도
  한글 토큰화를 지원하므로 초기엔 충분.
- **자동 트리거**: extract-all 을 git pre-push hook 이나 야간 cron 에 걸면 무인화.
  단, 3번(사람 확인) 단계는 남기는 걸 권장 — 노이즈 케이스가 DB를 오염시키는 걸 막는다.
- **민감정보**: 로그에 사번/내부경로/스택의 사내 패키지명이 들어갈 수 있다.
  review 단계에서 거르거나, extract 프롬프트에 마스킹 규칙을 추가할 것.
```
