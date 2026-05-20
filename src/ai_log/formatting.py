"""공유 포맷 헬퍼 — hm, weekday_kr."""

from __future__ import annotations

from datetime import date


def hm(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    if h:
        return f"{h}시간 {m}분"
    return f"{m}분"


def weekday_kr(d: date) -> str:
    return "월화수목금토일"[d.weekday()]
