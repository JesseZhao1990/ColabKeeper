"""Run code on a runtime's Jupyter kernel, and read kernel activity for idle checks.

Execution goes through colab_cli's ``ColabRuntime``. Each runtime keeps one
kernel whose id is stored in the registry, so variables survive between runs
from the app, like cells in a notebook.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable

import requests
from colab_cli.runtime import ColabRuntime

from .errors import EngineError

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
KEEP_MIME = ("text/plain", "image/png", "image/jpeg")


def clean(text: str) -> str:
    return ANSI.sub("", text or "")


def headers(token: str) -> dict:
    return {"X-Colab-Runtime-Proxy-Token": token}


def params(token: str) -> dict:
    return {"authuser": "0", "colab-runtime-proxy-token": token}


def _parse_iso(value) -> float | None:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def kernel_state(rt: dict, timeout: float = 8) -> dict | None:
    """Busy flag and last kernel activity, or None when the runtime didn't answer."""
    try:
        resp = requests.get(
            rt["_url"].rstrip("/") + "/api/kernels",
            headers=headers(rt["_token"]),
            params=params(rt["_token"]),
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        kernels = resp.json()
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(kernels, list):
        return None
    busy = any(k.get("execution_state") in ("busy", "starting") for k in kernels)
    stamps = [t for t in (_parse_iso(k.get("last_activity")) for k in kernels) if t]
    return {"busy": busy, "last_activity": max(stamps) if stamps else None, "kernels": len(kernels)}


def _pick(data: dict) -> dict:
    out = {k: data[k] for k in KEEP_MIME if k in data}
    if "text/plain" in out:
        out["text/plain"] = clean(out["text/plain"])
    elif "text/html" in data:
        try:
            import html2text

            out["text/plain"] = html2text.html2text(data["text/html"]).strip()
        except Exception:
            out["text/plain"] = "[HTML 输出]"
    elif not out:
        out["text/plain"] = "[" + ", ".join(sorted(data)) + " 输出，这里无法显示]"
    return out


def _connect(rt: dict, kernel_id: str | None, on_kernel: Callable[[str], None], emit) -> ColabRuntime:
    runtime = ColabRuntime(rt["_url"], rt["_token"], kernel_id=kernel_id, on_kernel_started=on_kernel)
    try:
        runtime.kernel_client  # connects (or starts a kernel when kernel_id is None)
        return runtime
    except Exception:
        runtime.stop()
        if not kernel_id:
            raise
    # The saved kernel is gone (kernel restarted from elsewhere, or VM recycled).
    runtime = ColabRuntime(rt["_url"], rt["_token"], kernel_id=None, on_kernel_started=on_kernel)
    runtime.kernel_client
    emit({"type": "notice", "text": "原来的内核已经不在了，已新开一个内核，之前的变量需要重新运行。"})
    return runtime


def execute(
    rt: dict,
    kernel_id: str | None,
    code: str,
    emit: Callable[[dict], None],
    on_kernel: Callable[[str], None],
    timeout: float | None = None,
) -> dict:
    try:
        runtime = _connect(rt, kernel_id, on_kernel, emit)
    except Exception as e:
        raise EngineError("kernel", f"连接内核失败：{e}", "运行时可能还在启动，稍等几秒再试。") from e
    count = {"n": None}

    def hook(msg: dict) -> None:
        kind = msg["header"]["msg_type"]
        c = msg.get("content", {})
        if kind == "execute_input":
            count["n"] = c.get("execution_count")
            emit({"type": "started", "count": count["n"]})
        elif kind == "stream":
            emit({"type": "stream", "name": c.get("name", "stdout"), "text": clean(c.get("text", ""))})
        elif kind in ("execute_result", "display_data", "update_display_data"):
            emit({"type": "display", "kind": kind, "data": _pick(c.get("data", {}))})
        elif kind == "error":
            emit(
                {
                    "type": "error",
                    "ename": c.get("ename", ""),
                    "evalue": clean(c.get("evalue", "")),
                    "traceback": [clean(line) for line in c.get("traceback", [])],
                }
            )
        elif kind == "clear_output":
            emit({"type": "clear"})

    try:
        reply = runtime._execute_streaming(code, hook, timeout)
    except Exception as e:
        raise EngineError("exec", f"执行中断：{e}", "运行时可能被回收或网络断开，刷新后重试。") from e
    finally:
        runtime.stop()
    content = (reply or {}).get("content", {})
    return {
        "status": content.get("status", "error"),
        "count": content.get("execution_count", count["n"]),
        "kernel_id": runtime.kernel_id,
    }


def run_quiet(rt: dict, kernel_id: str | None, code: str, on_kernel, timeout: float = 120) -> str:
    """Run a helper snippet and return its stdout (raises on Python errors)."""
    chunks: list[str] = []
    errors: list[str] = []

    def collect(event: dict) -> None:
        if event["type"] == "stream" and event["name"] == "stdout":
            chunks.append(event["text"])
        elif event["type"] == "error":
            errors.append(f"{event['ename']}: {event['evalue']}")

    result = execute(rt, kernel_id, code, collect, on_kernel, timeout=timeout)
    if errors or result["status"] != "ok":
        raise EngineError("exec", "运行时上的辅助命令失败：" + ("; ".join(errors) or result["status"]))
    return "".join(chunks)


def _kernel_call(rt: dict, kernel_id: str | None, action: str) -> None:
    if not kernel_id:
        raise EngineError("no_kernel", "这个运行时还没有内核在运行。")
    try:
        resp = requests.post(
            f"{rt['_url'].rstrip('/')}/api/kernels/{kernel_id}/{action}",
            headers=headers(rt["_token"]),
            params=params(rt["_token"]),
            timeout=30,
        )
    except requests.RequestException as e:
        raise EngineError("kernel", f"内核操作失败：{e}") from e
    if resp.status_code == 404:
        raise EngineError("no_kernel", "内核已经不在了，下次运行会自动新建。")
    if not resp.ok:
        raise EngineError("kernel", f"内核操作失败（HTTP {resp.status_code}）。")


def interrupt(rt: dict, kernel_id: str | None) -> None:
    _kernel_call(rt, kernel_id, "interrupt")


def restart(rt: dict, kernel_id: str | None) -> None:
    _kernel_call(rt, kernel_id, "restart")
