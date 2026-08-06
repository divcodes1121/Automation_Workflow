"""Console + rotating file logging shared by every dataset command."""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def configure_logging(command: str, logs_dir: Path, *, verbose: bool = False) -> Path:
    """Configure root logging for ``command`` and return the log file path.

    One log file per invocation (``logs/<command>_<utc stamp>.log``) so an
    interrupted overnight collection leaves an unambiguous record of what it
    did and where it stopped.
    """
    logs_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    log_path = logs_dir / f"{command}_{stamp}.log"

    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(_FORMAT, _DATE_FORMAT))
    root.addHandler(file_handler)

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(logging.Formatter("%(levelname)-7s %(message)s"))
    root.addHandler(console)

    # googleapiclient logs a warning about the discovery cache on every run and
    # urllib3 is chatty at DEBUG; neither is actionable here.
    logging.getLogger("googleapiclient.discovery_cache").setLevel(logging.ERROR)
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    return log_path
