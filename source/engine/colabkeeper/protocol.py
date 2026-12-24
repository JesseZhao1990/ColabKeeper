"""JSON-lines protocol between the engine and the macOS app.

Every line on stdout is one JSON object with a ``type``. The last line of a
command is ``{"type": "done", "ok": true, "data": ...}`` or
``{"type": "done", "ok": false, "error": {...}}``. Libraries that print to
stdout would corrupt the stream, so ``claim_stdout`` points ``sys.stdout`` at
stderr and keeps the real stdout for protocol lines only.
"""

from __future__ import annotations

import json
import sys
import threading
from typing import Any, TextIO

_lock = threading.Lock()
_out: TextIO = sys.stdout


def claim_stdout() -> None:
    global _out
    _out = sys.stdout
    sys.stdout = sys.stderr


def emit(event: dict[str, Any]) -> None:
    line = json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=str)
    with _lock:
        _out.write(line + "\n")
        _out.flush()


def done(data: Any = None) -> None:
    emit({"type": "done", "ok": True, "data": data})


def fail(error: dict[str, Any]) -> None:
    emit({"type": "done", "ok": False, "error": error})
