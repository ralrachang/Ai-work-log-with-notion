"""config.yaml + .env 로딩."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv


@dataclass
class Config:
    claude_projects_dir: Path
    repos: list[Path] = field(default_factory=list)
    timezone: str = "Asia/Seoul"
    inactive_gap_minutes: int = 30
    quiet_day_action: str = "notion_only"


def load_config(path: Path | str = "config.yaml") -> Config:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"{p} 가 없습니다. `cp config.example.yaml config.yaml` 후 수정하세요.")
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}

    claude_dir = Path(os.path.expanduser(data.get("claude_projects_dir", "~/.claude/projects")))
    repos = [Path(r) for r in data.get("repos", [])]

    return Config(
        claude_projects_dir=claude_dir,
        repos=repos,
        timezone=data.get("timezone", "Asia/Seoul"),
        inactive_gap_minutes=int(data.get("inactive_gap_minutes", 30)),
        quiet_day_action=data.get("quiet_day_action", "notion_only"),
    )


def load_env(path: Path | str = ".env") -> None:
    p = Path(path)
    if p.exists():
        # override=True: 셸의 기존 빈 환경변수(예: 이전 세션에서 export된 빈 키)를
        # .env 값으로 덮어씀. 그렇지 않으면 빈 키가 영구히 우선됨.
        load_dotenv(p, override=True)
