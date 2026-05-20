"""logs/YYYY-MM-DD.log 에 실행 기록."""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def setup(tz: ZoneInfo, log_dir: Path | str = "logs") -> logging.Logger:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    today = datetime.now(tz).strftime("%Y-%m-%d")
    logfile = Path(log_dir) / f"{today}.log"

    logger = logging.getLogger("ai_log")
    logger.setLevel(logging.INFO)
    # 중복 핸들러 방지
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    fh = logging.FileHandler(logfile, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    return logger
