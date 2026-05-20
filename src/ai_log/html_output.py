"""이메일 본문용 HTML 포맷터. 콘솔 텍스트와는 별도로 깔끔한 HTML 생성."""

from __future__ import annotations

import html

from .aggregator import DailyReport
from .formatting import hm as _hm, weekday_kr as _weekday_kr

HIGHLIGHTS_PER_PROJECT = 5
MAX_FILES_SHOWN = 8
MAX_COMMANDS_SHOWN = 5
_ACTION_TOOLS_TO_SHOW = ["Write", "Edit", "MultiEdit", "Bash", "PowerShell", "WebFetch"]


_CSS = """
body { font-family: -apple-system, "Segoe UI", "Noto Sans KR", sans-serif;
       color: #222; line-height: 1.55; max-width: 720px; margin: 0 auto; padding: 24px; }
h1 { font-size: 20px; margin: 0 0 4px; }
.meta { color: #666; font-size: 13px; margin-bottom: 24px; }
.status-Heavy { color: #c33; font-weight: 600; }
.status-Done { color: #2a7; font-weight: 600; }
.status-Quiet { color: #888; font-weight: 600; }
.project { margin: 22px 0; border-left: 3px solid #e2e2e2; padding-left: 14px; }
.project h2 { font-size: 15px; margin: 0 0 6px; color: #111; }
.project .span { color: #888; font-weight: normal; font-size: 13px; }
.section-label { font-size: 12px; color: #999; font-weight: 600; letter-spacing: 0.4px;
                 text-transform: uppercase; margin: 10px 0 4px; }
.summary { font-size: 14.5px; color: #1a1a1a; line-height: 1.65; margin: 8px 0 14px;
           padding: 12px 14px; background: #fafaf7; border-radius: 6px;
           border-left: 3px solid #d4c896; }
.highlights { list-style: none; padding: 0; margin: 4px 0; }
.highlights li { padding: 3px 0; font-size: 13.5px; }
.highlights .time { color: #888; font-variant-numeric: tabular-nums; margin-right: 6px; }
.actions { font-size: 12.5px; color: #444; margin: 4px 0; line-height: 1.7; }
.actions .badge { display: inline-block; background: #f0f0f0; color: #555;
                  padding: 1px 7px; border-radius: 10px; margin-right: 5px; font-size: 11.5px;
                  font-variant-numeric: tabular-nums; }
.actions .files { color: #666; margin-top: 2px; }
.actions .cmd { font-family: ui-monospace, "SF Mono", Menlo, monospace; font-size: 12px;
                color: #2a4; padding: 1px 0; }
.commits { font-size: 12.5px; color: #555; margin: 6px 0 0; padding-left: 16px; }
.quiet { color: #888; padding: 20px 0; text-align: center; }
.footer { margin-top: 32px; padding-top: 16px; border-top: 1px solid #eee;
          color: #aaa; font-size: 11px; text-align: center; }
"""


def render_html(report: DailyReport, notion_url: str | None = None) -> str:
    d = report.target_date
    out: list[str] = []
    out.append("<!doctype html><html><head><meta charset='utf-8'>")
    out.append(f"<style>{_CSS}</style></head><body>")

    out.append(f"<h1>AI 작업 일지 — {d.isoformat()} ({_weekday_kr(d)})</h1>")
    out.append(
        f"<div class='meta'>"
        f"총 활동 <b>{_hm(report.total_active_minutes)}</b> · "
        f"프로젝트 {len([p for p in report.projects if p.sessions])}개 · "
        f"커밋 {report.total_commits}개 · "
        f"<span class='status-{report.status}'>{report.status}</span>"
        f"</div>"
    )

    if notion_url:
        out.append(
            f"<div style='margin:-8px 0 20px;font-size:13px;'>"
            f"👉 <a href='{html.escape(notion_url)}' "
            f"style='color:#2a6;text-decoration:none;font-weight:600;'>"
            f"노션에서 전체 보기</a></div>"
        )

    if report.is_quiet:
        out.append("<div class='quiet'>오늘은 기록된 활동이 없어요 (Quiet day)</div>")
    else:
        for proj in report.projects:
            if not proj.sessions and not proj.commits:
                continue
            out.append("<div class='project'>")

            span = ""
            if proj.sessions:
                first = min(proj.sessions, key=lambda s: s.started_at)
                last = max(proj.sessions, key=lambda s: s.ended_at)
                span = (
                    f"<span class='span'>"
                    f"({_hm(proj.active_minutes)}, "
                    f"{first.started_at.strftime('%H:%M')}–{last.ended_at.strftime('%H:%M')})"
                    f"</span>"
                )
            out.append(f"<h2>{html.escape(proj.project)} {span}</h2>")

            # Claude 자연어 요약 (있으면 최상단에)
            if proj.summary:
                out.append(f"<div class='summary'>{html.escape(proj.summary)}</div>")

            highlights = proj.top_highlights(HIGHLIGHTS_PER_PROJECT)
            if highlights:
                out.append("<div class='section-label'>요청</div>")
                out.append("<ul class='highlights'>")
                for ts, text in highlights:
                    out.append(
                        f"<li><span class='time'>{ts.strftime('%H:%M')}</span>"
                        f"{html.escape(text)}</li>"
                    )
                out.append("</ul>")

            # 실제 작업
            counts = proj.tool_counts
            action_summary = [(tool, n) for tool, n in counts.items() if tool in _ACTION_TOOLS_TO_SHOW]
            if action_summary or proj.files_touched or proj.key_commands:
                out.append("<div class='section-label'>작업</div>")
                out.append("<div class='actions'>")
                if action_summary:
                    badges = "".join(
                        f"<span class='badge'>{html.escape(t)} {n}</span>"
                        for t, n in action_summary
                    )
                    out.append(f"<div>{badges}</div>")
                if proj.files_touched:
                    files = proj.files_touched[:MAX_FILES_SHOWN]
                    more = len(proj.files_touched) - len(files)
                    tail = f" <span style='color:#999'>외 {more}개</span>" if more > 0 else ""
                    out.append(
                        "<div class='files'>📄 "
                        + ", ".join(html.escape(f) for f in files)
                        + tail + "</div>"
                    )
                if proj.key_commands:
                    for c in proj.key_commands[:MAX_COMMANDS_SHOWN]:
                        out.append(f"<div class='cmd'>$ {html.escape(c)}</div>")
                out.append("</div>")

            if proj.commits:
                out.append("<ul class='commits'>")
                for c in proj.commits:
                    out.append(
                        f"<li>{c.ts.strftime('%H:%M')} "
                        f"<code>{c.sha}</code> {html.escape(c.subject)}</li>"
                    )
                out.append("</ul>")
            out.append("</div>")

    out.append(
        "<div class='footer'>"
        "자동 생성 · ai_log · Claude Code 세션 + git log 기반"
        "</div>"
    )
    out.append("</body></html>")
    return "".join(out)


def render_subject(report: DailyReport) -> str:
    d = report.target_date
    wd = _weekday_kr(d)
    parts = [f"AI 작업 일지 — 어제 ({d.isoformat()}, {wd})"]
    if report.is_quiet:
        parts.append("Quiet day")
    else:
        parts.append(
            f"{_hm(report.total_active_minutes)}, "
            f"프로젝트 {len([p for p in report.projects if p.sessions])}"
        )
        if report.total_commits:
            parts.append(f"커밋 {report.total_commits}")
    return " — ".join(parts)
