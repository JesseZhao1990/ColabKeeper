"""Colab session-backend calls, built on the official google-colab-cli client.

Balance, runtime listing, assignment and release all go through colab_cli's
``Client`` -- the same calls `colab usage`, `colab sessions`, `colab new` and
`colab stop` make. The optional subscription tier comes from the public
Colab API.
"""

from __future__ import annotations

import contextlib
import json
import logging
import uuid

import requests
from colab_cli.client import (
    Accelerator,
    Client,
    ColabRequestError,
    Prod,
    Shape,
    TooManyAssignmentsError,
    Variant,
    resolve_assign_shape,
)

from . import catalog
from .errors import EngineError

PUBLIC = "https://colaboratory.googleapis.com"
XSSI = ")]}'\n"
HEADERS = {"Accept": "application/json"}

log = logging.getLogger("colabkeeper.api")


def _status(exc: BaseException) -> int | None:
    resp = getattr(exc, "response", None)
    return getattr(resp, "status_code", None)


def explain(exc: BaseException, action: str) -> EngineError:
    """Turn a transport or HTTP failure into a message a person can act on."""
    if isinstance(exc, EngineError):
        return exc
    status = _status(exc)
    if isinstance(exc, TooManyAssignmentsError) or status == 412:
        return EngineError(
            "too_many",
            "Colab 拒绝了新的运行时：同时运行的数量到上限，或这种加速器暂时限额。",
            "先停掉不用的运行时，或换一种加速器再试。",
        )
    if status == 429:
        return EngineError("rate_limit", "Colab 限制了请求频率（HTTP 429）。", "请稍后再试。")
    if status == 401:
        return EngineError(
            "auth",
            "Colab 不接受现在的登录凭据（HTTP 401）。",
            "点「登录谷歌账号」重新授权，在谷歌授权页勾选「全选」。重新授权后还是这样的话，"
            "先用浏览器打开一次 colab.research.google.com，确认这个账号能正常使用 Colab。",
        )
    if status == 403:
        return EngineError(
            "forbidden",
            "谷歌拒绝了这次请求（HTTP 403）。",
            "确认登录的是有计算单元的账号。第一次用的话，先在浏览器打开一次 colab.research.google.com 接受服务条款。",
        )
    if action == "assign" and "no backend with gpu available" in str(getattr(exc, "response_body", "")).lower():
        return EngineError("capacity", "这种 GPU 现在没有空闲资源。", "稍后再试。")
    if status == 400 and action == "assign":
        return EngineError("not_eligible", "当前账号不能使用这种配置。", "换一种加速器，或关掉「高内存」。")
    # A failed gateway may have forwarded the POST before losing its response.
    # A second candidate could then create an additional billable runtime.
    if action == "assign" and (status in (502, 504) or isinstance(exc, requests.exceptions.Timeout)):
        return EngineError(
            "assign_timeout",
            "没有收到可靠的申请结果，不确定是否已经分配成功。",
            "稍等片刻刷新列表；如果出现了新运行时，不用的话记得停止。",
        )
    if status in (502, 503, 504) or isinstance(exc, requests.exceptions.Timeout):
        if action == "assign":
            return EngineError(
                "capacity",
                "这种加速器现在没有空闲资源。",
                "稍后再试或换成 T4。新账号第一次使用前，请先在浏览器打开一次 colab.research.google.com 接受服务条款。",
            )
        return EngineError("unavailable", "Colab 服务暂时没有响应。", "稍后会自动重试。")
    if isinstance(exc, requests.exceptions.ConnectionError):
        return EngineError("network", "连不上 Colab。", "检查网络或代理设置。")
    return EngineError("api", f"Colab 请求失败：{exc}")


def _shape_name(shape) -> str:
    return "HIGH_RAM" if shape in (Shape.HIGH_RAM, 1, "HIGH_RAM") else "STANDARD"


def normalize(a) -> dict:
    """An assignment as a dict; keys starting with _ never leave the engine."""
    return {
        "endpoint": a.endpoint,
        "accelerator": catalog.from_api(getattr(a.accelerator, "value", a.accelerator)),
        "shape": _shape_name(getattr(a, "machine_shape", Shape.STANDARD)),
        "_url": a.runtime_proxy_info.url,
        "_token": a.runtime_proxy_info.token,
    }


class Api:
    def __init__(self, sess):
        self.session = sess
        self.client = Client(Prod(), sess, logger=logging.getLogger("colabkeeper.client"))

    def _get_json(self, url: str, params: dict | None = None, timeout: float = 30) -> dict:
        resp = self.session.request("GET", url, headers=HEADERS, params=params, timeout=timeout)
        if not resp.ok:
            raise ColabRequestError(f"GET {urlpath(url)} -> HTTP {resp.status_code}", resp.request, resp, resp.text)
        body = resp.text
        if body.startswith(XSSI):
            body = body[len(XSSI):]
        return json.loads(body) if body.strip() else {}

    def ccu(self) -> dict:
        """Balance, burn rate and runtime count, via the CLI's `colab usage` call."""
        try:
            info = self.client.get_consumption_user_info()
        except Exception as e:
            raise explain(e, "ccu") from e
        return {
            "balance": float(info.paid_compute_units_balance),
            "rate": float(info.consumption_rate_hourly),
            "count": int(info.assignments_count),
        }

    def runtimes(self) -> list[dict]:
        try:
            items = self.client.list_assignments()
        except Exception as e:
            raise explain(e, "list") from e
        return [normalize(a) for a in items]

    def find(self, endpoint: str) -> dict:
        for rt in self.runtimes():
            if rt["endpoint"] == endpoint:
                return rt
        raise EngineError("gone", "这个运行时已经停止了。", "刷新一下列表。")

    def assign(self, accel_id: str, high_mem: bool, *, notebook_id: uuid.UUID | None = None) -> dict:
        spec = catalog.BY_ID.get(accel_id)
        if spec is None:
            raise EngineError("bad_accel", f"不认识的加速器：{accel_id}")
        accelerator = Accelerator(spec.api)
        shape = resolve_assign_shape(accelerator, high_mem=high_mem)
        from .gpu_plan import allocation_lock

        manual_gpu = spec.variant == "GPU" and notebook_id is None
        with allocation_lock(accel_id, manual=True) if manual_gpu else contextlib.nullcontext():
            try:
                res = self.client.assign(
                    notebook_id or uuid.uuid4(), variant=Variant(spec.variant), accelerator=accelerator, shape=shape
                )
            except Exception as e:
                raise explain(e, "assign") from e
        # A reconciled GET may omit the accelerator. Scheduled requests also
        # check the assignment list before reporting the device as ready.
        actual = getattr(res, "accelerator", accelerator)
        return {
            "endpoint": res.endpoint,
            "accelerator": catalog.from_api(getattr(actual, "value", actual)),
            "shape": _shape_name(shape),
            "_url": res.runtime_proxy_info.url,
            "_token": res.runtime_proxy_info.token,
        }

    def unassign(self, endpoint: str) -> None:
        try:
            self.client.unassign(endpoint)
        except Exception as e:
            if _status(e) == 404:
                return  # already gone
            raise explain(e, "unassign") from e

    def subscription(self) -> str | None:
        """Tier from the public API, when this OAuth client may use it."""
        try:
            data = self._get_json(f"{PUBLIC}/v1beta/subscription", timeout=10)
            return data.get("tier")
        except Exception as e:
            log.debug("subscription lookup failed: %s", e)
            return None


def urlpath(url: str) -> str:
    return url.split("?", 1)[0]
