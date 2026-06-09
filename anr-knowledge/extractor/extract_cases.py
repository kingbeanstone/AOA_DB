#!/usr/bin/env python3
"""
ANR Case Extractor
==================
Cline 대화 로그에서 'ANR 분석 + 해결' 사례를 찾아 구조화된 케이스 JSON으로 추출한다.

흐름:
  1. cline globalStorage 의 tasks/ 를 스캔
  2. 각 task 의 api_conversation_history.json 을 읽음
  3. (1차 필터) ANR 분석으로 보이는지 키워드로 싸게 거름
  4. (2차) LLM 으로 "ANR + 해결 완료" 판정 + 스키마대로 구조화
  5. 통과한 케이스를 review-queue/ 에 저장 (사람 확인 대기)

사용:
  python extract_cases.py scan                 # 후보 task 목록만
  python extract_cases.py extract <task_id>    # 특정 task 추출
  python extract_cases.py extract-all          # 새 task 전부 추출
"""

import os
import re
import sys
import json
import glob
import hashlib
import platform
import datetime as dt
from pathlib import Path

# ---------------------------------------------------------------------------
# 0. cline 로그 경로 자동 탐지
# ---------------------------------------------------------------------------

CLINE_EXT_ID = "saoudrizwan.claude-dev"

def cline_storage_root() -> Path:
    """OS별 cline globalStorage 경로를 반환."""
    sysname = platform.system()
    home = Path.home()
    if sysname == "Darwin":
        base = home / "Library/Application Support/Code/User/globalStorage"
    elif sysname == "Windows":
        base = Path(os.environ.get("APPDATA", home)) / "Code/User/globalStorage"
    else:  # Linux
        base = home / ".config/Code/User/globalStorage"
    # 환경변수로 강제 override 가능 (VSCodium, Insiders, 커스텀 경로 대응)
    override = os.environ.get("CLINE_STORAGE_DIR")
    if override:
        return Path(override)
    return base / CLINE_EXT_ID

def tasks_dir() -> Path:
    return cline_storage_root() / "tasks"

# ---------------------------------------------------------------------------
# 1. task 로그 읽기
# ---------------------------------------------------------------------------

def list_task_ids() -> list[str]:
    td = tasks_dir()
    if not td.exists():
        return []
    return sorted(p.name for p in td.iterdir() if p.is_dir())

def load_conversation(task_id: str) -> list[dict]:
    """api_conversation_history.json 을 읽어 메시지 리스트 반환."""
    f = tasks_dir() / task_id / "api_conversation_history.json"
    if not f.exists():
        return []
    with open(f, encoding="utf-8") as fh:
        data = json.load(fh)
    # cline 버전에 따라 최상위가 list 거나 {"messages": [...]} 일 수 있음
    if isinstance(data, dict):
        data = data.get("messages") or data.get("apiConversationHistory") or []
    return data if isinstance(data, list) else []

def conversation_to_text(messages: list[dict], max_chars: int = 120_000) -> str:
    """메시지 리스트를 LLM 입력용 평문으로 직렬화. content 가 블록 배열인 경우도 처리."""
    parts = []
    for m in messages:
        role = m.get("role", "?")
        content = m.get("content", "")
        if isinstance(content, list):
            chunk = []
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "text":
                        chunk.append(block.get("text", ""))
                    elif block.get("type") == "tool_result":
                        c = block.get("content", "")
                        chunk.append(f"[tool_result] {c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)[:2000]}")
                    elif block.get("type") == "tool_use":
                        chunk.append(f"[tool_use {block.get('name','')}] {json.dumps(block.get('input',{}), ensure_ascii=False)[:2000]}")
                else:
                    chunk.append(str(block))
            content = "\n".join(chunk)
        parts.append(f"### {role}\n{content}")
    text = "\n\n".join(parts)
    if len(text) > max_chars:
        # 앞뒤를 살리고 중간을 자른다 (문제 제시 + 결론이 보통 양 끝)
        head = text[: max_chars // 2]
        tail = text[-max_chars // 2 :]
        text = head + "\n\n...[중략]...\n\n" + tail
    return text

# ---------------------------------------------------------------------------
# 2. 1차 필터 (싸게 거르기)
# ---------------------------------------------------------------------------

ANR_HINTS = re.compile(
    r"\b(ANR|application not responding|input dispatch|broadcast.*timeout|"
    r"main thread|메인\s*스레드|블로킹|anr_parser|traces\.txt|dumpstate)\b",
    re.IGNORECASE,
)

def looks_like_anr(messages: list[dict]) -> bool:
    blob = conversation_to_text(messages, max_chars=20_000)
    return bool(ANR_HINTS.search(blob))

# ---------------------------------------------------------------------------
# 3. LLM 구조화
# ---------------------------------------------------------------------------

EXTRACTION_PROMPT = """\
다음은 한 엔지니어가 AI 코딩 에이전트(Cline)와 함께 안드로이드 ANR 덤프를 분석한 대화 전문이다.

너의 임무는 이 대화가 (a) 실제 ANR 분석이고 (b) 근본 원인까지 도달해 해결되었는지 판정하고,
해결되었다면 아래 JSON 스키마에 맞춰 '재사용 가능한 지식 케이스'로 정리하는 것이다.

가장 중요한 필드는 diagnosis_path 다. 전문가가 *어떤 단서를 보고 → 무엇을 의심했고 → 어떻게 검증/배제했는지*
의 추론 흐름을 단계별로 복원해라. 단순 결론만 적지 말 것.

대화가 ANR 분석이 아니거나, 원인 규명에 실패했거나, 결론이 모호하면:
  {"resolved": false, "reason": "<한 문장 이유>"}
만 출력해라.

해결되었다면 다음 형태로만 출력 (마크다운 펜스/설명 금지, 순수 JSON):
{
  "resolved": true,
  "case": {
    "anr_type": "input_dispatch|broadcast|service|content_provider|unknown",
    "symptom": "...",
    "key_stack": "...",
    "components": ["..."],
    "diagnosis_path": [
      {"observation": "...", "hypothesis": "...", "verification": "..."}
    ],
    "root_cause": "...",
    "resolution": "...",
    "tags": ["..."],
    "confidence": "confirmed|likely|unverified"
  }
}

=== 대화 전문 시작 ===
{conversation}
=== 대화 전문 끝 ===
"""

def call_llm(conversation_text: str) -> dict:
    from google import genai
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = EXTRACTION_PROMPT.replace("{conversation}", conversation_text)
    resp = client.models.generate_content(
        model=os.environ.get("EXTRACTOR_MODEL", "gemini-2.5-flash"),
        contents=prompt,
    )
    raw = resp.text.strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    return json.loads(raw)
    """
    LLM 호출. Anthropic API 사용.
    사내 게이트웨이로 바꾸려면 이 함수 내부만 교체하면 된다 (입출력 계약 동일).
    """
    import anthropic
    client = anthropic.Anthropic()  # ANTHROPIC_API_KEY 환경변수 사용
    prompt = EXTRACTION_PROMPT.replace("{conversation}", conversation_text)
    resp = client.messages.create(
        model=os.environ.get("EXTRACTOR_MODEL", "claude-sonnet-4-20250514"),
        max_tokens=2000,
        messages=[{"role": "user", "content": prompt}],
    )
    raw = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    # 혹시 펜스가 붙어오면 제거
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    return json.loads(raw)

# ---------------------------------------------------------------------------
# 4. 케이스 조립 + 저장
# ---------------------------------------------------------------------------

def make_case_id(task_id: str) -> str:
    today = dt.date.today().isoformat()
    short = hashlib.sha1(task_id.encode()).hexdigest()[:4]
    return f"{today}-{short}"

REVIEW_DIR = Path(os.environ.get("REVIEW_QUEUE_DIR", "./review-queue"))

def extract_one(task_id: str) -> dict | None:
    messages = load_conversation(task_id)
    if not messages:
        print(f"  [skip] {task_id}: 빈 로그")
        return None
    if not looks_like_anr(messages):
        print(f"  [skip] {task_id}: ANR 키워드 없음 (1차 필터)")
        return None

    text = conversation_to_text(messages)
    result = call_llm(text)

    if not result.get("resolved"):
        print(f"  [skip] {task_id}: 미해결 - {result.get('reason','')}")
        return None

    case = result["case"]
    case["case_id"] = make_case_id(task_id)
    case["created_at"] = dt.datetime.now().isoformat(timespec="seconds")
    case["source_task_id"] = task_id
    case["author"] = os.environ.get("CASE_AUTHOR", "unknown")

    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    out = REVIEW_DIR / f"{case['case_id']}.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False, indent=2)
    print(f"  [ok]   {task_id} -> {out}")
    return case

# ---------------------------------------------------------------------------
# 5. CLI
# ---------------------------------------------------------------------------

def cmd_scan():
    ids = list_task_ids()
    print(f"cline 로그 위치: {tasks_dir()}")
    print(f"전체 task: {len(ids)}개\n")
    hits = 0
    for tid in ids:
        msgs = load_conversation(tid)
        if msgs and looks_like_anr(msgs):
            hits += 1
            first = conversation_to_text(msgs[:1], max_chars=80).replace("\n", " ")
            print(f"  [ANR?] {tid}  {first[:60]}")
    print(f"\nANR 후보: {hits}개")

def cmd_extract(task_id):
    extract_one(task_id)

def cmd_extract_all():
    ids = list_task_ids()
    for tid in ids:
        msgs = load_conversation(tid)
        if msgs and looks_like_anr(msgs):
            try:
                extract_one(tid)
            except Exception as e:
                print(f"  [err]  {tid}: {e}")

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "scan"
    if cmd == "scan":
        cmd_scan()
    elif cmd == "extract" and len(sys.argv) > 2:
        cmd_extract(sys.argv[2])
    elif cmd == "extract-all":
        cmd_extract_all()
    else:
        print(__doc__)
