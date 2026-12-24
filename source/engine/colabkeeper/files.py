"""Files on a runtime through the Jupyter contents API (same as `colab ls/upload/download`).

Paths are relative to the runtime's file system root, e.g. ``content/data.csv``.
Uploads larger than one chunk use the contents API's chunked mode and are
checked against the final size afterwards.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Callable
from urllib.parse import quote

import requests

from .errors import EngineError
from .kernel import headers, params

CHUNK = 8 * 1024 * 1024
MAX_DOWNLOAD = 1024 * 1024 * 1024  # the contents API returns files inline as base64
TIMEOUT = (30, 600)


def norm(path: str) -> str:
    return (path or "").strip().strip("/")


class Files:
    def __init__(self, rt: dict):
        self.base = rt["_url"].rstrip("/")
        self.token = rt["_token"]

    def _req(self, method: str, path: str, query: dict | None = None, body: dict | None = None):
        url = f"{self.base}/api/contents/{quote(norm(path), safe='/')}"
        q = params(self.token)
        q.update(query or {})
        try:
            resp = requests.request(method, url, params=q, json=body, headers=headers(self.token), timeout=TIMEOUT)
        except requests.RequestException as e:
            raise EngineError("files", f"文件操作失败：{type(e).__name__}", "检查网络后重试。") from e
        if resp.status_code == 404:
            raise EngineError("not_found", f"找不到 /{norm(path)}")
        if resp.status_code == 409:
            raise EngineError("conflict", f"/{norm(path)} 已存在或无法覆盖。")
        if not resp.ok:
            raise EngineError("files", f"文件操作失败（HTTP {resp.status_code}）。")
        if method == "DELETE" or not resp.content:
            return None
        return resp.json()

    def stat(self, path: str) -> dict:
        return self._req("GET", path, {"content": "0"})

    def ls(self, path: str) -> dict:
        data = self._req("GET", path, {"content": "1"})
        if data.get("type") != "directory":
            raise EngineError("not_dir", f"/{norm(path)} 不是文件夹。")
        items = [
            {
                "name": item.get("name", ""),
                "path": norm(item.get("path", "")),
                "type": item.get("type", "file"),
                "size": item.get("size"),
                "modified": item.get("last_modified"),
            }
            for item in data.get("content") or []
        ]
        items.sort(key=lambda i: (i["type"] != "directory", i["name"].lower()))
        return {"path": norm(path), "items": items}

    def mkdir(self, path: str) -> None:
        self._req("PUT", path, body={"type": "directory"})

    def rm(self, path: str) -> None:
        if not norm(path) or norm(path) in ("content",):
            raise EngineError("refused", "不能删除根目录。")
        self._req("DELETE", path)

    def upload(self, local: str, remote: str, progress: Callable[[int, int], None] | None = None) -> dict:
        if not os.path.isfile(local):
            raise EngineError("not_found", f"本地文件不存在：{local}")
        total = os.path.getsize(local)
        name = norm(remote).split("/")[-1]
        sent = 0
        with open(local, "rb") as fh:
            index = 1
            while True:
                data = fh.read(CHUNK)
                last = fh.tell() >= total
                if index == 1 and last:
                    chunk = 1  # single request, like `colab upload`
                else:
                    chunk = -1 if last else index
                self._req(
                    "PUT",
                    remote,
                    body={
                        "name": name,
                        "path": norm(remote),
                        "type": "file",
                        "format": "base64",
                        "content": base64.b64encode(data).decode("ascii"),
                        "chunk": chunk,
                    },
                )
                sent += len(data)
                if progress:
                    progress(sent, total)
                index += 1
                if last:
                    break
        size = self.stat(remote).get("size")
        if size is not None and size != total:
            raise EngineError("upload_size", f"上传后大小不一致（本地 {total} 字节，远端 {size} 字节）。")
        return {"path": norm(remote), "size": total}

    def download(self, remote: str, local: str) -> dict:
        meta = self.stat(remote)
        if meta.get("type") == "directory":
            raise EngineError("is_dir", "这是文件夹，请进入后逐个下载文件。")
        if (meta.get("size") or 0) > MAX_DOWNLOAD:
            raise EngineError("too_big", "文件超过 1 GB，请在运行时里压缩或拆分后再下载。")
        data = self._req("GET", remote, {"content": "1"})
        content = data.get("content") or ""
        fmt = data.get("format")
        if fmt == "base64":
            raw = base64.b64decode(content)
        elif fmt == "json":
            raw = json.dumps(content, ensure_ascii=False, indent=1).encode("utf-8")
        else:
            raw = str(content).encode("utf-8")
        local = os.path.expanduser(local)
        os.makedirs(os.path.dirname(local) or ".", exist_ok=True)
        tmp = local + ".part"
        with open(tmp, "wb") as fh:
            fh.write(raw)
        os.replace(tmp, local)
        return {"path": local, "size": len(raw)}

    def walk(self, path: str, limit: int = 2000) -> list[dict]:
        """All files under a folder (for downloading job outputs)."""
        out: list[dict] = []
        stack = [norm(path)]
        while stack and len(out) < limit:
            listing = self.ls(stack.pop())
            for item in listing["items"]:
                if item["type"] == "directory":
                    stack.append(item["path"])
                else:
                    out.append(item)
        return out
