"""CLI: python -m ai_log [options]

기본: 어제 일지 콘솔 출력.
--email          : 콘솔 + 이메일 발송 (state 기록)
--dry-run        : 이메일 발송 대신 HTML 본문/제목을 콘솔에 출력
--date YYYY-MM-DD: 특정 날짜
--backfill       : 최근 14일 중 발송 안 한 날을 모두 처리
--force          : state 무시하고 강제 발송 (--email 와 같이 씀)
"""

from __future__ import annotations

import argparse
import sys
import traceback
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .aggregator import aggregate
from .config import load_config, load_env
from .console_output import render
from .email_sender import EmailConfigError, send_email
from .git_collector import collect_all
from .html_output import render_html, render_subject
from .jsonl_parser import scan_projects
from .logger import setup as setup_logger
from .notion_writer import upsert as notion_upsert
from .state import StateStore
from .summarizer import get_config as get_summarizer_config, summarize_report

# Windows 콘솔(cp949)에서도 한글/em-dash 등 출력되게.
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass


def _parse_date(raw: str | None, tz: ZoneInfo) -> date:
    if raw is None:
        return datetime.now(tz).date() - timedelta(days=1)
    if raw == "today":
        return datetime.now(tz).date()
    return date.fromisoformat(raw)


def _build_report(target: date, cfg, tz: ZoneInfo, *, summary: bool, force_summary: bool):
    messages = scan_projects(cfg.claude_projects_dir, target, tz)
    commits = collect_all(cfg.repos, target, tz)
    report = aggregate(target, messages, commits, cfg.inactive_gap_minutes)

    if summary:
        sum_cfg = get_summarizer_config(force=force_summary)
        if sum_cfg.enabled:
            summarize_report(sum_cfg, report, tz)
    return report


def _process_date(
    target: date,
    cfg,
    tz: ZoneInfo,
    *,
    do_email: bool,
    do_notion: bool,
    dry_run: bool,
    force: bool,
    summary: bool,
    force_summary: bool,
    state: StateStore,
    logger,
) -> None:
    report = _build_report(target, cfg, tz, summary=summary, force_summary=force_summary)
    logger.info(
        "Report %s — %s, %d projects, %d active min",
        target,
        report.status,
        len([p for p in report.projects if p.sessions]),
        report.total_active_minutes,
    )

    # 콘솔 출력은 항상
    print(render(report))

    # Notion upsert — 이메일보다 먼저 해서 URL 을 본문에 넣을 수 있게.
    notion_url = state.get_notion_url(target)
    if do_notion and not dry_run:
        if report.is_quiet and cfg.quiet_day_action == "skip_all":
            logger.info("Quiet day — notion skipped per config")
        else:
            result = notion_upsert(report)
            if result is not None:
                page_id, page_url = result
                state.mark_notion_synced(target, page_id=page_id, page_url=page_url, tz=tz)
                notion_url = page_url or notion_url

    if not do_email and not dry_run:
        return

    # Quiet day 정책: skip_all → 이메일+노션 건너뜀, notion_only → 이메일만 건너뜀.
    if report.is_quiet and cfg.quiet_day_action in ("skip_all", "notion_only"):
        logger.info("Quiet day — email skipped per config (%s)", cfg.quiet_day_action)
        return

    subject = render_subject(report)
    html_body = render_html(report, notion_url=notion_url)

    if dry_run:
        print("\n--- DRY RUN: EMAIL SUBJECT ---")
        print(subject)
        print("--- DRY RUN: EMAIL HTML (length={}) ---".format(len(html_body)))
        print(html_body[:1200] + ("\n... [truncated]" if len(html_body) > 1200 else ""))
        return

    # 실제 발송
    if state.is_email_sent(target) and not force:
        logger.info("Email already sent for %s — skip (use --force to override)", target)
        return

    try:
        send_email(
            subject=subject,
            html_body=html_body,
            text_fallback=render(report),
        )
    except EmailConfigError as e:
        logger.error("Email config: %s", e)
        return
    except Exception as e:
        logger.exception("Email send failed for %s: %s", target, e)
        # 실패 알림은 다음 회차에 재발송될 거라 별도 알림은 생략
        return

    state.mark_email_sent(
        target,
        status=report.status,
        total_active_minutes=report.total_active_minutes,
        tz=tz,
    )
    logger.info("Email sent for %s", target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai_log", description="일일 AI 작업 일지")
    parser.add_argument("--date", help="대상 날짜 (YYYY-MM-DD, 기본: 어제). 'today'도 가능.")
    parser.add_argument("--config", default="config.yaml", help="config.yaml 경로")
    parser.add_argument("--email", action="store_true", help="이메일 발송")
    parser.add_argument("--notion", action="store_true", help="노션 DB upsert")
    parser.add_argument("--dry-run", action="store_true", help="이메일/노션 호출 안 함 — 본문 미리보기만 출력")
    parser.add_argument("--backfill", action="store_true", help="최근 14일 중 누락된 날짜 자동 처리")
    parser.add_argument("--force", action="store_true", help="state 무시하고 강제 발송")
    parser.add_argument("--no-summary", action="store_true",
                        help="Claude API 자연어 요약 끄기 (기본: ANTHROPIC_API_KEY 있으면 자동 활성)")
    parser.add_argument("--force-summary", action="store_true",
                        help="요약 캐시 무시하고 다시 Claude API 호출")
    args = parser.parse_args(argv)

    load_env()
    cfg = load_config(args.config)
    tz = ZoneInfo(cfg.timezone)
    logger = setup_logger(tz)
    state = StateStore()

    try:
        if args.backfill:
            today = datetime.now(tz).date()
            targets = state.missing_dates(today, lookback_days=14)
            if not targets:
                logger.info("Backfill: 누락된 날짜 없음")
                return 0
            logger.info("Backfill: %d개 날짜 처리 — %s", len(targets), [d.isoformat() for d in targets])
            for t in targets:
                _process_date(
                    t, cfg, tz,
                    do_email=args.email, do_notion=args.notion,
                    dry_run=args.dry_run, force=args.force,
                    summary=not args.no_summary, force_summary=args.force_summary,
                    state=state, logger=logger,
                )
        else:
            target = _parse_date(args.date, tz)
            _process_date(
                target, cfg, tz,
                do_email=args.email, do_notion=args.notion,
                dry_run=args.dry_run, force=args.force,
                summary=not args.no_summary, force_summary=args.force_summary,
                state=state, logger=logger,
            )
    except Exception:
        logger.error("FATAL:\n%s", traceback.format_exc())
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
