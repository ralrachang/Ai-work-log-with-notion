"""각 레포의 git log를 대상 날짜 범위로 수집."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass
class Commit:
    repo: str
    sha: str
    ts: datetime
    author: str
    subject: str


_FORMAT = "%H%x09%aI%x09%an%x09%s"  # tab-separated


def collect_repo(repo: Path, target_date: date, tz: ZoneInfo) -> list[Commit]:
    if not repo.exists() or not (repo / ".git").exists():
        return []

    # 로컬 TZ의 하루 → ISO 범위
    start = datetime.combine(target_date, datetime.min.time(), tzinfo=tz)
    end = start + timedelta(days=1)

    try:
        out = subprocess.run(
            [
                "git", "log", "--all",
                f"--since={start.isoformat()}",
                f"--until={end.isoformat()}",
                f"--pretty=format:{_FORMAT}",
            ],
            cwd=repo, capture_output=True, text=True, encoding="utf-8",
            timeout=30, check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []

    if out.returncode != 0 or not out.stdout.strip():
        return []

    commits: list[Commit] = []
    for line in out.stdout.splitlines():
        parts = line.split("\t", 3)
        if len(parts) < 4:
            continue
        sha, ts_raw, author, subject = parts
        try:
            ts = datetime.fromisoformat(ts_raw).astimezone(tz)
        except ValueError:
            continue
        commits.append(Commit(repo=repo.name, sha=sha[:7], ts=ts, author=author, subject=subject))
    return commits


def collect_all(repos: list[Path], target_date: date, tz: ZoneInfo) -> list[Commit]:
    commits: list[Commit] = []
    for r in repos:
        commits.extend(collect_repo(r, target_date, tz))
    commits.sort(key=lambda c: c.ts)
    return commits
