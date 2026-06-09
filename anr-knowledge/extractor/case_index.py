#!/usr/bin/env python3
"""
ANR Case Index
==============
검토 완료된 케이스를 공유 repo 의 cases/ 로 옮기고,
검색 인덱스를 만들고, 쿼리한다.

RAG 검색은 두 가지 모드를 둔다:
  - lexical : 외부 의존성 없이 키워드/필드 매칭 (즉시 사용 가능)
  - vector  : 임베딩 기반 (선택. sentence-transformers 또는 사내 임베딩 API)

사용:
  python case_index.py promote <case_id>     # review-queue -> cases/ (확정)
  python case_index.py build                 # cases/ 전체로 인덱스 재생성
  python case_index.py query "키워드..."      # 유사 케이스 top-k
"""

import os
import sys
import json
import glob
import math
from pathlib import Path
from collections import Counter

REVIEW_DIR = Path(os.environ.get("REVIEW_QUEUE_DIR", "./review-queue"))
CASES_DIR  = Path(os.environ.get("CASES_DIR", "./anr-cases/cases"))
INDEX_DIR  = Path(os.environ.get("INDEX_DIR", "./anr-cases/index"))

# ---------------------------------------------------------------------------
# promote: 사람이 확인한 케이스를 확정 디렉토리로
# ---------------------------------------------------------------------------

def promote(case_id: str):
    src = REVIEW_DIR / f"{case_id}.json"
    if not src.exists():
        print(f"검토 큐에 {case_id} 없음")
        return
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    dst = CASES_DIR / f"{case_id}.json"
    dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    src.unlink()
    print(f"확정: {dst}")
    print("이제 git add / commit / push (또는 PR) 하면 팀에 공유된다.")

# ---------------------------------------------------------------------------
# 케이스 -> 검색용 텍스트
# ---------------------------------------------------------------------------

def case_searchable_text(case: dict) -> str:
    parts = [
        case.get("symptom", ""),
        case.get("key_stack", ""),
        case.get("root_cause", ""),
        case.get("resolution", ""),
        " ".join(case.get("components", [])),
        " ".join(case.get("tags", [])),
        case.get("anr_type", ""),
    ]
    for step in case.get("diagnosis_path", []):
        parts += [step.get("observation",""), step.get("hypothesis",""), step.get("verification","")]
    return " ".join(p for p in parts if p)

def tokenize(text: str) -> list[str]:
    import re
    return [t for t in re.split(r"[^\w가-힣]+", text.lower()) if len(t) > 1]

# ---------------------------------------------------------------------------
# build: TF-IDF lexical 인덱스 (의존성 0)
# ---------------------------------------------------------------------------

def build():
    cases = []
    for f in sorted(CASES_DIR.glob("*.json")):
        cases.append(json.loads(f.read_text(encoding="utf-8")))
    if not cases:
        print("cases/ 가 비어있다.")
        return

    docs = [tokenize(case_searchable_text(c)) for c in cases]
    df = Counter()
    for toks in docs:
        for t in set(toks):
            df[t] += 1
    N = len(docs)
    idf = {t: math.log((N + 1) / (c + 1)) + 1 for t, c in df.items()}

    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    index = {
        "n_docs": N,
        "idf": idf,
        "docs": [
            {
                "case_id": c["case_id"],
                "symptom": c.get("symptom", ""),
                "root_cause": c.get("root_cause", ""),
                "tf": dict(Counter(docs[i])),
            }
            for i, c in enumerate(cases)
        ],
    }
    (INDEX_DIR / "lexical.json").write_text(
        json.dumps(index, ensure_ascii=False), encoding="utf-8"
    )
    print(f"인덱스 생성: {N}개 케이스 -> {INDEX_DIR/'lexical.json'}")

# ---------------------------------------------------------------------------
# query: top-k 유사 케이스
# ---------------------------------------------------------------------------

def query(q: str, k: int = 3):
    idx_file = INDEX_DIR / "lexical.json"
    if not idx_file.exists():
        print("인덱스가 없다. 먼저 build 실행.")
        return
    index = json.loads(idx_file.read_text(encoding="utf-8"))
    idf = index["idf"]
    q_toks = tokenize(q)
    q_vec = {t: q_toks.count(t) * idf.get(t, 0) for t in set(q_toks)}

    def score(doc):
        s = 0.0
        for t, qw in q_vec.items():
            tf = doc["tf"].get(t, 0)
            s += qw * tf * idf.get(t, 0)
        norm = math.sqrt(sum(v*v for v in doc["tf"].values())) or 1
        return s / norm

    ranked = sorted(index["docs"], key=score, reverse=True)
    print(f"쿼리: {q}\n")
    for d in ranked[:k]:
        if score(d) <= 0:
            continue
        print(f"[{d['case_id']}] score={score(d):.2f}")
        print(f"  증상: {d['symptom']}")
        print(f"  원인: {d['root_cause']}\n")

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "promote" and len(sys.argv) > 2:
        promote(sys.argv[2])
    elif cmd == "build":
        build()
    elif cmd == "query" and len(sys.argv) > 2:
        query(" ".join(sys.argv[2:]))
    else:
        print(__doc__)
