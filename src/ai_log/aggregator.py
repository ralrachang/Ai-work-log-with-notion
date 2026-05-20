"""세션·커밋을 프로젝트별로 그룹화하고 통계 산출."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import re
from pathlib import PurePath, PureWindowsPath, PurePosixPath

from .git_collector import Commit
from .jsonl_parser import Message


# "변경/실행" 명령만 — 진짜 작업으로 카운트 (조회성 명령은 의도적으로 제외)
# 제외 예: git status, git log, git diff, ls, cat, head, npm list, pip show, find, grep
_MUTATING_CMD_RE = re.compile(
    r"^\s*("
    # git: 변경/배포만
    r"git\s+(pull|push|commit|add|checkout|merge|rebase|stash|tag|reset|revert|cherry-pick|init|clone|fetch|switch|restore|mv|rm|clean)\b"
    r"|npm\s+(install|i|ci|run|test|publish|update|uninstall|audit\s+fix)\b"
    r"|yarn\s+(install|add|remove|run|test|publish|upgrade)\b"
    r"|pnpm\s+(install|add|remove|run|test|publish|update)\b"
    r"|pip\s+(install|uninstall|upgrade)\b"
    r"|python(\.exe)?\s+(-m|-c|\S+\.py)"
    r"|node\s+\S+\.(js|mjs|cjs|ts)"
    r"|docker\s+(build|run|push|exec|compose|kill|stop|rm)\b"
    r"|kubectl\s+(apply|create|delete|exec|rollout|patch|edit)\b"
    r"|terraform\s+(apply|destroy|init|plan)\b"
    r"|make\b|cargo\s+(build|run|test|publish|install)\b|go\s+(build|run|test|install)\b"
    r"|curl\s+-X\s+(POST|PUT|DELETE|PATCH)|wget\s+"
    r"|mkdir\b|cp\b|mv\b|rm\b"
    r")",
    re.IGNORECASE,
)

# 도구 중 "실제 작업"으로 카운트할 도구들 (Read 등 조회는 제외)
_ACTION_TOOLS = {
    "Write", "Edit", "MultiEdit", "NotebookEdit",
    "Bash", "PowerShell",
    "WebFetch",
}


def _short_filename(path: str) -> str:
    """파일 경로에서 마지막 이름만. 너무 길면 잘라냄."""
    try:
        name = PurePath(path).name
        return name if name else path[-40:]
    except (TypeError, ValueError):
        return path[-40:]


# 노이즈 패턴 — 시스템/메타 메시지 제외
_NOISE_RE = re.compile(
    r"^("
    r"<command-(name|message|args)>|"           # 슬래시 명령 메타
    r"<local-command-(stdout|caveat|stderr)>|"
    r"<system-reminder>|"
    r"<task-notification>|"                     # OMC 알림
    r"<bash-(input|stdout|stderr)>|"
    r"\[Request interrupted|"
    r"Caveat: The messages below|"
    r"This session is being continued|"
    r"Please continue|"
    r"Continue from where you left off|"        # 세션 재개 자동 메시지
    r"Base directory for this skill|"           # 스킬 메타
    r"The user opened the file|"                # IDE 컨텍스트
    r"\s*$"
    r")",
    re.IGNORECASE,
)

# 너무 짧은 응답은 의미 없음
_MIN_LEN = 15
_MAX_LEN = 140


def _clean_highlight(text: str) -> str | None:
    """user 프롬프트 정리 — 첫 의미 있는 줄을 최대 140자로."""
    if not text:
        return None
    if _NOISE_RE.match(text.lstrip()):
        return None

    # 첫 의미 있는 줄
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if len(line) < _MIN_LEN:
            continue
        if _NOISE_RE.match(line):
            continue
        # 줄임표
        if len(line) > _MAX_LEN:
            line = line[: _MAX_LEN - 1].rstrip() + "…"
        return line
    return None


def _project_name(cwd: str) -> str:
    """cwd에서 마지막 디렉토리명만 추출 (Windows/Posix 둘 다)."""
    cwd = cwd.strip()
    if not cwd or cwd == "unknown":
        return "(unknown)"
    p = PureWindowsPath(cwd) if "\\" in cwd else PurePosixPath(cwd)
    name = p.name or str(p)
    return name


@dataclass
class SessionStat:
    session_id: str
    project: str
    cwd: str
    started_at: datetime
    ended_at: datetime
    message_count: int
    active_minutes: int   # 갭 split 기반
    wall_minutes: int     # 끝-시작
    models: set[str] = field(default_factory=set)
    input_tokens: int = 0
    output_tokens: int = 0
    highlights: list[tuple] = field(default_factory=list)   # (datetime, str) — 의미있는 user 프롬프트
    tool_counts: dict[str, int] = field(default_factory=dict)  # {"Write": 12, "Edit": 8, ...}
    files_touched: list[str] = field(default_factory=list)   # Write/Edit 대상 파일 (중복 제거, 짧은 이름)
    key_commands: list[str] = field(default_factory=list)    # Bash 의미있는 명령 (앞 5~10개)


@dataclass
class ProjectStat:
    project: str
    cwd: str
    sessions: list[SessionStat] = field(default_factory=list)
    commits: list[Commit] = field(default_factory=list)
    summary: str | None = None    # Claude API 자연어 요약 (있을 때만 채워짐)

    @property
    def active_minutes(self) -> int:
        return sum(s.active_minutes for s in self.sessions)

    @property
    def message_count(self) -> int:
        return sum(s.message_count for s in self.sessions)

    @property
    def tool_counts(self) -> dict:
        merged: dict = {}
        for s in self.sessions:
            for tool, n in s.tool_counts.items():
                merged[tool] = merged.get(tool, 0) + n
        return dict(sorted(merged.items(), key=lambda kv: -kv[1]))

    @property
    def files_touched(self) -> list[str]:
        seen: dict = {}
        for s in self.sessions:
            for f in s.files_touched:
                seen[f] = seen.get(f, 0) + 1
        # 가장 자주 건드린 순
        return [f for f, _ in sorted(seen.items(), key=lambda kv: -kv[1])]

    @property
    def key_commands(self) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for s in self.sessions:
            for c in s.key_commands:
                if c not in seen:
                    seen.add(c)
                    out.append(c)
        return out

    def top_highlights(self, k: int = 5) -> list[tuple]:
        """모든 세션의 highlights를 시간순으로 모아 상위 k개 반환."""
        merged = sorted(
            (h for s in self.sessions for h in s.highlights),
            key=lambda x: x[0],
        )
        if len(merged) <= k or k <= 1:
            return merged[:k]
        # 균등 샘플링: 처음·끝·중간을 골고루
        step = (len(merged) - 1) / (k - 1)
        idx = sorted({int(round(i * step)) for i in range(k)})
        return [merged[i] for i in idx]


@dataclass
class DailyReport:
    target_date: date
    projects: list[ProjectStat]
    total_active_minutes: int
    total_messages: int
    total_commits: int

    @property
    def is_quiet(self) -> bool:
        return self.total_messages == 0 and self.total_commits == 0

    @property
    def status(self) -> str:
        if self.is_quiet:
            return "Quiet"
        if self.total_active_minutes >= 240:
            return "Heavy"
        return "Done"


def _summarize_session(msgs: list[Message], gap_minutes: int) -> SessionStat:
    msgs = sorted(msgs, key=lambda m: m.ts)
    first, last = msgs[0], msgs[-1]
    gap = timedelta(minutes=gap_minutes)

    active = timedelta()
    for a, b in zip(msgs, msgs[1:]):
        delta = b.ts - a.ts
        active += min(delta, gap)

    models = {m.model for m in msgs if m.model}
    input_tokens = sum(int(m.usage.get("input_tokens", 0) or 0) for m in msgs)
    output_tokens = sum(int(m.usage.get("output_tokens", 0) or 0) for m in msgs)

    # 1순위: 진짜 user 발화. 2순위: AskUserQuestion 응답 등 tool_result.
    highlights: list[tuple] = []
    fallback: list[tuple] = []
    seen: set[str] = set()
    for m in msgs:
        if m.type != "user":
            continue
        # 우선 진짜 텍스트에서 추출
        cleaned = _clean_highlight(m.text_preview)
        if cleaned:
            key = cleaned[:60]
            if key not in seen:
                seen.add(key)
                highlights.append((m.ts, cleaned))
            continue
        # 진짜 텍스트가 비었으면 tool_result에서 AskUserQuestion 답변만 fallback
        tr = m.tool_result_preview or ""
        if tr.startswith("User has answered"):
            cleaned_tr = _clean_highlight(tr)
            if cleaned_tr:
                key = cleaned_tr[:60]
                if key not in seen:
                    seen.add(key)
                    fallback.append((m.ts, cleaned_tr))

    if not highlights:
        highlights = fallback

    # 도구 액션 집계 (assistant tool_use)
    # Bash/PowerShell은 "변경/실행 명령"만 카운트 (조회성 git status, ls 등 제외)
    tool_counts: dict = {}
    files_seen: dict = {}    # short name → count
    commands: list[str] = []
    cmd_seen: set[str] = set()
    for m in msgs:
        if m.type != "assistant":
            continue
        for action in m.tool_actions:
            tool = action.get("tool", "?")
            target = (action.get("target") or "").strip()

            if tool in {"Bash", "PowerShell"}:
                # 변경/실행 명령만 카운트 & 표시
                if not target or not _MUTATING_CMD_RE.match(target):
                    continue
                tool_counts[tool] = tool_counts.get(tool, 0) + 1
                if target not in cmd_seen:
                    cmd_seen.add(target)
                    commands.append(target)
                continue

            # 그 외 도구는 그대로
            tool_counts[tool] = tool_counts.get(tool, 0) + 1
            if tool in {"Write", "Edit", "MultiEdit", "NotebookEdit"} and target:
                short = _short_filename(target)
                files_seen[short] = files_seen.get(short, 0) + 1

    files_touched = [f for f, _ in sorted(files_seen.items(), key=lambda kv: -kv[1])]

    return SessionStat(
        session_id=first.session_id,
        project=_project_name(first.cwd),
        cwd=first.cwd,
        started_at=first.ts,
        ended_at=last.ts,
        message_count=len(msgs),
        active_minutes=int(active.total_seconds() // 60),
        wall_minutes=int((last.ts - first.ts).total_seconds() // 60),
        models=models,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        highlights=highlights,
        tool_counts=tool_counts,
        files_touched=files_touched,
        key_commands=commands[:10],
    )


def aggregate(
    target_date: date,
    messages: list[Message],
    commits: list[Commit],
    gap_minutes: int = 30,
) -> DailyReport:
    by_session: dict[str, list[Message]] = defaultdict(list)
    for m in messages:
        by_session[m.session_id].append(m)

    sessions = [_summarize_session(ms, gap_minutes) for ms in by_session.values() if ms]

    by_project: dict[str, ProjectStat] = {}
    for s in sessions:
        proj = by_project.setdefault(s.project, ProjectStat(project=s.project, cwd=s.cwd))
        proj.sessions.append(s)

    for c in commits:
        # repo 디렉토리명으로 묶음. 세션에 같은 이름의 프로젝트가 있으면 합쳐짐.
        proj = by_project.setdefault(c.repo, ProjectStat(project=c.repo, cwd=c.repo))
        proj.commits.append(c)

    # 활동량 많은 순 정렬
    projects = sorted(
        by_project.values(),
        key=lambda p: (p.active_minutes, p.message_count, len(p.commits)),
        reverse=True,
    )

    return DailyReport(
        target_date=target_date,
        projects=projects,
        total_active_minutes=sum(p.active_minutes for p in projects),
        total_messages=sum(p.message_count for p in projects),
        total_commits=sum(len(p.commits) for p in projects),
    )
