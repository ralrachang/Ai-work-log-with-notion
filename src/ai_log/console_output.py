"""콘솔 출력 — 사람이 읽기 좋은 텍스트 리포트.

핵심: 메시지 갯수가 아니라 **무엇을 했는지** 보여준다.
"""

from __future__ import annotations

from .aggregator import DailyReport
from .formatting import hm as _hm, weekday_kr as _weekday_kr

# 프로젝트당 표시할 작업 라인 수
HIGHLIGHTS_PER_PROJECT = 5
MAX_FILES_SHOWN = 8
MAX_COMMANDS_SHOWN = 5

# 표시할 액션 도구 (조회성은 카운트만, 표시 안 함)
_ACTION_TOOLS_TO_SHOW = ["Write", "Edit", "MultiEdit", "Bash", "PowerShell", "WebFetch"]


def render(report: DailyReport) -> str:
    d = report.target_date
    lines = []
    lines.append("=" * 68)
    lines.append(f"AI 작업 일지 — {d.isoformat()} ({_weekday_kr(d)}) — {report.status}")
    lines.append("=" * 68)
    lines.append(
        f"총 활동 {_hm(report.total_active_minutes)} · "
        f"프로젝트 {len([p for p in report.projects if p.sessions])}개 · "
        f"커밋 {report.total_commits}개"
    )
    lines.append("")

    if report.is_quiet:
        lines.append("(Quiet day — 기록된 활동 없음)")
        return "\n".join(lines)

    for proj in report.projects:
        if not proj.sessions and not proj.commits:
            continue

        # 헤더: 프로젝트명 + 활동 시간 + 시간대
        header_extra = ""
        if proj.sessions:
            first_session = min(proj.sessions, key=lambda s: s.started_at)
            last_session = max(proj.sessions, key=lambda s: s.ended_at)
            span = f"{first_session.started_at.strftime('%H:%M')}–{last_session.ended_at.strftime('%H:%M')}"
            header_extra = f"  ({_hm(proj.active_minutes)}, {span})"
        lines.append(f"━━ {proj.project}{header_extra} ━━")

        # Claude 자연어 요약 (있으면 최상단에)
        if proj.summary:
            lines.append("  " + proj.summary.replace("\n", "\n  "))
            lines.append("")

        # 요청 (user 프롬프트 기반)
        highlights = proj.top_highlights(HIGHLIGHTS_PER_PROJECT)
        if highlights:
            lines.append("  요청:")
            for ts, text in highlights:
                lines.append(f"    · [{ts.strftime('%H:%M')}] {text}")
        elif proj.sessions:
            lines.append("  · (요약 추출 실패 — 메시지에 의미있는 텍스트 없음)")

        # 실제 작업 (assistant tool_use 집계)
        counts = proj.tool_counts
        action_summary = [f"{tool} {n}" for tool, n in counts.items() if tool in _ACTION_TOOLS_TO_SHOW]
        if action_summary or proj.files_touched or proj.key_commands:
            lines.append("  작업:")
            if action_summary:
                lines.append("    · " + " · ".join(action_summary))
            if proj.files_touched:
                files = proj.files_touched[:MAX_FILES_SHOWN]
                more = len(proj.files_touched) - len(files)
                tail = f" 외 {more}개" if more > 0 else ""
                lines.append(f"    · 파일: {', '.join(files)}{tail}")
            if proj.key_commands:
                for c in proj.key_commands[:MAX_COMMANDS_SHOWN]:
                    lines.append(f"    $ {c}")

        # 커밋
        if proj.commits:
            lines.append(f"  [git commits — {len(proj.commits)}]")
            for c in proj.commits:
                lines.append(f"    · {c.ts.strftime('%H:%M')} {c.sha} {c.subject}")

        lines.append("")

    return "\n".join(lines)
