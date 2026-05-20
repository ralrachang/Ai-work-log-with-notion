"""Claude Code JSONL 세션 파일 파싱.

핵심 규칙:
- `type in {user, assistant}` 만 카운트
- 라인 단위로 로컬 TZ 기준 날짜 필터 (자정 넘는 세션 케이스)
- 모르는 필드는 무시, 망가진 라인은 skip + 카운트
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass
class Message:
    ts: datetime           # 로컬 TZ
    type: str              # 'user' | 'assistant'
    session_id: str
    cwd: str               # 프로젝트 그룹 키
    model: str | None
    text_preview: str      # 진짜 user 발화 / assistant text (요약 후보)
    tool_result_preview: str  # user role의 tool_result 콜백 (AskUserQuestion 답변 등 fallback용)
    usage: dict             # input/output/cache tokens (assistant only)
    tool_actions: list[dict]  # assistant only: [{tool, target}] — 실제로 무엇을 했나


def _parse_ts(raw: str | None, tz: ZoneInfo) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(tz)
    except (ValueError, TypeError):
        return None


def _summarize_tool_input(name: str, inp: dict) -> str:
    """tool_use input에서 사람이 읽을 만한 한 줄 요약."""
    if not isinstance(inp, dict):
        return ""
    # 우선순위: 파일 경로 → 명령 → URL → 기타
    if "file_path" in inp:
        return str(inp["file_path"])
    if "path" in inp:
        return str(inp["path"])
    if "notebook_path" in inp:
        return str(inp["notebook_path"])
    if "command" in inp:
        cmd = str(inp["command"]).strip().splitlines()[0]
        return cmd[:80] + ("…" if len(cmd) > 80 else "")
    if "url" in inp:
        return str(inp["url"])
    if "pattern" in inp:
        return f"pattern: {inp['pattern']}"[:80]
    if "query" in inp:
        return f"query: {inp['query']}"[:80]
    if "description" in inp:
        return str(inp["description"])[:80]
    if "subject" in inp:
        return str(inp["subject"])[:80]
    # 첫 string 값
    for v in inp.values():
        if isinstance(v, str) and v.strip():
            return v.strip().splitlines()[0][:80]
    return ""


def _extract_texts(content) -> tuple[str, str, list[dict]]:
    """(user_or_assistant_text, tool_result_text, tool_actions) 분리.

    - 진짜 사용자 발화 / assistant 응답 텍스트 → 첫 번째
    - user role의 tool_result 콜백(도구 결과 자동 입력) → 두 번째
    - assistant의 tool_use 액션들 → 세 번째 (실제로 한 작업)
    """
    if isinstance(content, str):
        return content, "", []
    if not isinstance(content, list):
        return "", "", []

    real_parts: list[str] = []
    tool_parts: list[str] = []
    actions: list[dict] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        t = item.get("type")
        if t == "text":
            real_parts.append(item.get("text", ""))
        elif t == "tool_use":
            name = item.get("name", "?")
            actions.append({
                "tool": name,
                "target": _summarize_tool_input(name, item.get("input") or {}),
            })
        elif t == "tool_result":
            tr = item.get("content")
            if isinstance(tr, str):
                tool_parts.append(tr)
            elif isinstance(tr, list):
                for sub in tr:
                    if isinstance(sub, dict) and sub.get("type") == "text":
                        tool_parts.append(sub.get("text", ""))
    return " ".join(real_parts), " ".join(tool_parts), actions


def parse_file(path: Path, target_date: date, tz: ZoneInfo) -> Iterator[Message]:
    """한 jsonl 파일에서 target_date에 속하는 user/assistant 메시지를 yield."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue

                msg_type = obj.get("type")
                if msg_type not in ("user", "assistant"):
                    continue

                ts = _parse_ts(obj.get("timestamp"), tz)
                if ts is None or ts.date() != target_date:
                    continue

                msg_inner = obj.get("message") or {}
                real, tool_res, actions = _extract_texts(msg_inner.get("content"))

                yield Message(
                    ts=ts,
                    type=msg_type,
                    session_id=obj.get("sessionId") or path.stem,
                    cwd=obj.get("cwd") or "unknown",
                    model=msg_inner.get("model"),
                    text_preview=real[:500],
                    tool_result_preview=tool_res[:500],
                    usage=msg_inner.get("usage") or {},
                    tool_actions=actions if msg_type == "assistant" else [],
                )
    except OSError:
        return


def scan_projects(projects_dir: Path, target_date: date, tz: ZoneInfo) -> list[Message]:
    """모든 jsonl 파일을 스캔. 서브에이전트 디렉토리는 제외."""
    if not projects_dir.exists():
        return []
    messages: list[Message] = []
    for jsonl in projects_dir.rglob("*.jsonl"):
        # 서브에이전트 jsonl은 {sessionId}/subagents/*.jsonl 형식 → 일단 제외
        if "subagents" in jsonl.parts:
            continue
        messages.extend(parse_file(jsonl, target_date, tz))
    return messages
