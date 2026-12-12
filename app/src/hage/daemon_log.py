"""The daemon's own log file: `$HAGE_HOME/daemon.log`, whatever starts the daemon (#548)."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from .paths import Paths

MAX_BYTES = 10 * 1024 * 1024
BACKUPS = 3
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def setup(paths: Paths, max_bytes: int = MAX_BYTES, stderr: bool | None = None) -> logging.Handler:
    """Log INFO and up to `paths.log`, rotated at `max_bytes`. A terminal also gets the lines;
    a file stderr (the CLI's or launchd's) does not, so no line is written twice."""
    paths.ensure()
    formatter = logging.Formatter(FORMAT)
    handler = RotatingFileHandler(paths.log, maxBytes=max_bytes, backupCount=BACKUPS)
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.addHandler(handler)
    to_terminal = sys.stderr.isatty() if stderr is None else stderr
    if to_terminal:
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root.addHandler(console)
    logging.getLogger("hage").setLevel(logging.INFO)
    return handler
