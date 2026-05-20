"""발송 기록 (.state/runs.json). 멱등성 + missed-run catch-up.

스키마:
{
  "2026-05-19": {
    "email_sent": true,
    "email_sent_at": "2026-05-20T07:00:12+09:00",
    "notion_page_id": "...",         # Phase 3에서 사용
    "status": "Heavy",
    "total_active_minutes": 527
  },
  ...
}
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


class StateStore:
    def __init__(self, path: Path | str = ".state/runs.json"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data: dict[str, dict] = self._load()

    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            # 파일이 깨졌으면 백업 후 새로 시작
            backup = self.path.with_suffix(".json.broken")
            try:
                self.path.rename(backup)
            except OSError:
                pass
            return {}

    def _save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def is_email_sent(self, d: date) -> bool:
        entry = self._data.get(d.isoformat())
        return bool(entry and entry.get("email_sent"))

    def mark_email_sent(self, d: date, *, status: str, total_active_minutes: int, tz: ZoneInfo) -> None:
        entry = self._data.setdefault(d.isoformat(), {})
        entry["email_sent"] = True
        entry["email_sent_at"] = datetime.now(tz).isoformat(timespec="seconds")
        entry["status"] = status
        entry["total_active_minutes"] = total_active_minutes
        self._save()

    def get_notion_url(self, d: date) -> str | None:
        entry = self._data.get(d.isoformat()) or {}
        return entry.get("notion_page_url") or None

    def mark_notion_synced(self, d: date, *, page_id: str, page_url: str, tz: ZoneInfo) -> None:
        entry = self._data.setdefault(d.isoformat(), {})
        entry["notion_page_id"] = page_id
        entry["notion_page_url"] = page_url
        entry["notion_synced_at"] = datetime.now(tz).isoformat(timespec="seconds")
        self._save()

    def missing_dates(self, today: date, lookback_days: int = 14) -> list[date]:
        """오늘 기준 과거 N일 중 이메일 발송 기록이 없는 날짜 (어제까지)."""
        missing: list[date] = []
        for i in range(1, lookback_days + 1):
            d = today - timedelta(days=i)
            if not self.is_email_sent(d):
                missing.append(d)
        missing.sort()
        return missing
