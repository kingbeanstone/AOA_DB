# AOA_DB — ANR 분석 지식 베이스

Cline(VSCode 확장)으로 ANR을 분석한 결과를 구조화된 케이스로 축적하고,
다음 분석 시 에이전트가 과거 사례를 참조할 수 있게 하는 지식 베이스.

---

## 구조

```
C:\Users\User\.anr-tool\AOA_DB\
  case_index.py       # 인덱스 빌드 / 케이스 검색
  case_schema.json    # 케이스 JSON 스키마
  cases/              # 확정 케이스 (1건 = 1파일)
  review-queue/       # 저장됐지만 사람 검토 대기
  index/              # 검색 인덱스 (lexical.json)
```

---

## 전체 흐름

1. Cline에서 `/anr2 <덤프경로>` 실행
2. 파서가 덤프를 파싱하고 에이전트가 분석
3. 분석 완료 후 "저장할까요?" → 승인
4. `review-queue/`에 케이스 JSON 저장 + VSCode에서 파일 열림
5. 내용 확인 후 `ok` 입력
6. `cases/`로 이동 + 인덱스 재빌드 + git push 자동 실행

---

## 워크플로우 파일 위치

```
C:\Users\User\Documents\Cline\Workflows\anr2.md
```

Cline에서 `/anr2 <덤프파일경로>` 로 호출.

---

## 파서 위치

```
C:\Users\User\.anr-tool\anr_parse.py  (v1.39 이상)
```

---

## 케이스 스키마 주요 필드

| 필드 | 설명 |
|---|---|
| `anr_type` | input_dispatch / broadcast / service / content_provider / unknown |
| `symptom` | 한 문장 증상 요약 |
| `key_stack` | 메인스레드 블로킹 핵심 프레임 |
| `diagnosis_path` | 단서 → 가설 → 검증 단계별 추론 흐름 (핵심 자산) |
| `root_cause` | 최종 근본 원인 |
| `resolution` | 적용한 해결책 |
| `confidence` | confirmed / likely / unverified |

---

## 검색 (case_index.py)

```bash
# 인덱스 재빌드
python case_index.py build

# 유사 케이스 검색
python case_index.py query "Dagger DoubleCheck 락 경합"

# 검토 완료 케이스 확정
python case_index.py promote <case-id>
```

검색은 TF-IDF 키워드 매칭 방식. 케이스가 쌓일수록 정확도 향상.
추후 벡터 검색으로 교체 예정.

---

## 팀 공유

케이스가 `git push` 되면 팀원은:
```bash
git pull
python case_index.py build
```
으로 최신 케이스와 인덱스를 동기화할 수 있다.
