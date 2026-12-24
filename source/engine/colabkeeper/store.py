"""JSON files in the app data folder, locked across processes and written atomically."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

from filelock import FileLock


def home() -> Path:
    raw = os.environ.get("COLABKEEPER_HOME") or "~/Library/Application Support/ColabKeeper"
    path = Path(raw).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    return path


class JsonFile:
    def __init__(self, name: str, default: Callable[[], dict], folder: Path | None = None):
        self.path = (folder or home()) / name
        self.default = default
        self._lock = FileLock(str(self.path) + ".lock", timeout=20, is_singleton=False)

    def _read(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
        except FileNotFoundError:
            return self.default()
        except (OSError, ValueError):
            pass
        # Unreadable: keep it aside for inspection and start from defaults.
        with contextlib.suppress(OSError):
            os.replace(self.path, self.path.with_name(self.path.name + ".corrupt"))
        return self.default()

    def _write(self, data: dict) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def load(self) -> dict:
        with self._lock:
            return self._read()

    @contextlib.contextmanager
    def edit(self) -> Iterator[dict]:
        with self._lock:
            data = self._read()
            yield data
            self._write(data)
