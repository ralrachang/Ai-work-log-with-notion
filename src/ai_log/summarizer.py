"""Claude API 기반 프로젝트별 자연어 요약.

휴리스틱(요청 리스트 + 도구 액션)을 입력으로 받아 "사람 비서가 보고하는 톤"의
한 단락으로 변환한다.

설계 결정:
- 모델: Claude Haiku 4.5 (저렴 + 빠름, 보고서 수준엔 충분)
- ANTHROPIC_API_KEY 없으면 None 반환 → 휴리스틱 출력 그대로 사용
- 결과 캐시: .state/summaries/{date}/{project_safe}.txt
  같은 날짜 재실행 시 API 호출 안 함 (--force-summary로 우회 가능)
- 프롬프트 캐싱: 시스템 프롬프트(고정) → cache_control 으로 90% 비용 절감
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

logger = logging.getLogger("ai_log")


_SYSTEM_PROMPT = """\
당신은 사용자의 AI 작업 비서입니다. 매일 사용자가 Claude Code로 어떤 작업을 했는지
정리한 일지를 작성합니다.

작성 원칙:
- 한 단락(3~5문장) 한국어로, 사람이 사람에게 보고하는 자연스러운 톤.
- 형식: "어제는 ~~~ 작업과 ~~~ 작업을 지시하셨고, ~~~로 마무리하셨습니다.
  내일은 ~~~부터 이어가시면 됩니다."
- 추측 금지. 입력에 없는 사실 만들지 않기.
- 시간/파일명/숫자가 본문에 있으면 자연스럽게 녹여서 활용.
- 코드 블록이나 마크다운 헤더 사용하지 말 것 — 평문 한 단락만.
- 이모지 사용하지 말 것.
- 길이는 200~400자 사이 권장.
"""


@dataclass
class SummarizerConfig:
    enabled: bool
    api_key: str | None
    model: str = "claude-haiku-4-5"
    cache_dir: Path = Path(".state/summaries")
    force: bool = False           # True면 캐시 무시하고 재요청


def get_config(*, force: bool = False) -> SummarizerConfig:
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    return SummarizerConfig(
        enabled=bool(key),
        api_key=key or None,
        force=force,
    )


def _safe_filename(name: str) -> str:
    """프로젝트명 → 파일명 안전한 형태로."""
    return re.sub(r"[^\w.-]+", "_", name).strip("_") or "unknown"


def _cache_path(cfg: SummarizerConfig, target_date: date, project: str) -> Path:
    return cfg.cache_dir / target_date.isoformat() / f"{_safe_filename(project)}.txt"


def _build_user_message(project_name: str, active_minutes: int, time_span: str,
                        highlights: list[tuple], tool_counts: dict,
                        files_touched: list[str], key_commands: list[str],
                        commits: list) -> str:
    """프로젝트 데이터를 압축된 사실 묶음으로 정리."""
    lines = [f"프로젝트: {project_name}"]
    lines.append(f"활동 시간: {active_minutes}분 ({time_span})")
    lines.append("")

    if highlights:
        lines.append("내가 시킨 일 (시간순):")
        for ts, text in highlights:
            lines.append(f"  - [{ts.strftime('%H:%M')}] {text}")
        lines.append("")

    if tool_counts:
        actions = ", ".join(f"{tool} {n}회" for tool, n in tool_counts.items()
                            if tool in {"Write", "Edit", "MultiEdit", "Bash", "PowerShell", "WebFetch"})
        if actions:
            lines.append(f"실행한 작업: {actions}")

    if files_touched:
        lines.append(f"수정한 파일 ({len(files_touched)}개): " + ", ".join(files_touched[:10]))
        if len(files_touched) > 10:
            lines.append(f"  (외 {len(files_touched) - 10}개)")

    if key_commands:
        lines.append("실행한 주요 명령:")
        for c in key_commands[:5]:
            lines.append(f"  $ {c}")

    if commits:
        lines.append(f"커밋 {len(commits)}개:")
        for c in commits[:5]:
            lines.append(f"  - {c.sha} {c.subject}")

    lines.append("")
    lines.append("위 사실을 바탕으로 일지 한 단락을 작성해주세요.")
    return "\n".join(lines)


def summarize_project(
    cfg: SummarizerConfig,
    target_date: date,
    project_stat,
    tz,
) -> str | None:
    """프로젝트 1개를 자연어로 요약. 실패/비활성 시 None 반환."""
    if not cfg.enabled:
        return None

    # 캐시 확인
    cache_file = _cache_path(cfg, target_date, project_stat.project)
    if not cfg.force and cache_file.exists():
        try:
            return cache_file.read_text(encoding="utf-8").strip() or None
        except OSError:
            pass

    # 입력 준비
    if not project_stat.sessions and not project_stat.commits:
        return None

    if project_stat.sessions:
        first = min(project_stat.sessions, key=lambda s: s.started_at)
        last = max(project_stat.sessions, key=lambda s: s.ended_at)
        span = f"{first.started_at.strftime('%H:%M')}–{last.ended_at.strftime('%H:%M')}"
    else:
        span = "시각 미상"

    highlights = project_stat.top_highlights(8)
    user_msg = _build_user_message(
        project_name=project_stat.project,
        active_minutes=project_stat.active_minutes,
        time_span=span,
        highlights=highlights,
        tool_counts=project_stat.tool_counts,
        files_touched=project_stat.files_touched,
        key_commands=project_stat.key_commands,
        commits=project_stat.commits,
    )

    # Claude 호출
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=cfg.api_key)
        response = client.messages.create(
            model=cfg.model,
            max_tokens=600,
            system=[{
                "type": "text",
                "text": _SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},  # 시스템 프롬프트 캐싱
            }],
            messages=[{"role": "user", "content": user_msg}],
        )
    except Exception as e:
        logger.warning("Claude 요약 실패 (%s): %s", project_stat.project, e)
        return None

    # 응답 추출
    text = ""
    for block in response.content:
        if getattr(block, "type", None) == "text":
            text += block.text
    text = text.strip()
    if not text:
        return None

    # 캐시 저장
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(text, encoding="utf-8")
    except OSError as e:
        logger.warning("요약 캐시 저장 실패: %s", e)

    # 비용 로깅
    usage = response.usage
    logger.info(
        "Summary %s: %d in (%d cache_read) + %d out",
        project_stat.project,
        usage.input_tokens,
        getattr(usage, "cache_read_input_tokens", 0) or 0,
        usage.output_tokens,
    )

    return text


def summarize_report(cfg: SummarizerConfig, report, tz) -> None:
    """리포트의 각 프로젝트에 summary를 채워 넣음 (in-place)."""
    if not cfg.enabled or report.is_quiet:
        return
    for proj in report.projects:
        proj.summary = summarize_project(cfg, report.target_date, proj, tz)
