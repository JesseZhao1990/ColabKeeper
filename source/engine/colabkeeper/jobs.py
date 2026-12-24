"""Background jobs: run a local script or notebook on a fresh runtime, then stop it.

A detached worker process allocates the runtime, uploads the files, starts the
program as a background process on the VM, and reads its log every few
seconds, so a dropped connection only delays the log instead of killing the
job. When the program exits the worker downloads ``/content/job/outputs`` and
releases the runtime, so units stop being spent.
"""

from __future__ import annotations

import base64
import codecs
import copy
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import auth, catalog, registry
from .api import Api
from .errors import EngineError
from .files import Files
from .kernel import run_quiet
from .store import JsonFile, home

ACTIVE = ("queued", "allocating", "uploading", "installing", "running", "collecting", "stopping")
FINAL = ("done", "failed", "cancelled")
POLL_SECONDS = 10
TOKEN_REFRESH = 15 * 60
MAX_OUTPUT_BYTES = 4 * 1024**3
JOB_ROOT = "content/job"

LAUNCH = """
import os, subprocess
os.makedirs('/content/job/outputs', exist_ok=True)
for name in ('.ck_exit', '.ck_pid'):
    try:
        os.remove('/content/job/' + name)
    except FileNotFoundError:
        pass
_ck_log = open('/content/job/.ck_log', 'ab')
_ck_p = subprocess.Popen(
    ['/bin/bash', '-c', {cmd!r} + '\\necho $? > /content/job/.ck_exit'],
    stdout=_ck_log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
    cwd='/content/job', start_new_session=True,
    env=dict(os.environ, PYTHONUNBUFFERED='1', MPLBACKEND='Agg'))
open('/content/job/.ck_pid', 'w').write(str(_ck_p.pid))
print(_ck_p.pid)
del _ck_p, _ck_log
"""

POLL = """
import os as _o, json as _j, base64 as _b
def _ck(off):
    data = b''
    if _o.path.exists('/content/job/.ck_log'):
        with open('/content/job/.ck_log', 'rb') as f:
            f.seek(off)
            data = f.read(200000)
    code = None
    if _o.path.exists('/content/job/.ck_exit'):
        code = open('/content/job/.ck_exit').read().strip() or None
    try:
        _o.kill(int(open('/content/job/.ck_pid').read()), 0)
        alive = True
    except Exception:
        alive = False
    print(_j.dumps({{'d': _b.b64encode(data).decode(), 'n': off + len(data), 'x': code, 'a': alive}}))
_ck({offset})
del _ck
"""

KILL = """
import os, signal
try:
    os.killpg(int(open('/content/job/.ck_pid').read()), signal.SIGTERM)
    print('stopped')
except Exception as e:
    print('not running', e)
"""


def jobs_dir() -> Path:
    path = home() / "jobs"
    path.mkdir(exist_ok=True)
    return path


def job_file(job_id: str) -> JsonFile:
    folder = jobs_dir() / job_id
    folder.mkdir(exist_ok=True)
    return JsonFile("job.json", dict, folder=folder)


def log_path(job_id: str) -> Path:
    return jobs_dir() / job_id / "log.txt"


def _alive(pid, job_id: str | None = None) -> bool:
    """Is ``pid`` running (and, with ``job_id``, is it that job's worker)?

    PIDs are reused after a reboot, so for workers we also check the command
    line before trusting the number.
    """
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    if job_id is None:
        return True
    try:
        out = subprocess.run(
            ["/bin/ps", "-p", str(int(pid)), "-o", "command="], capture_output=True, text=True, timeout=5
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return True  # can't tell; assume it's ours rather than start a second worker
    return "job-worker" in out and job_id in out


def public(job: dict) -> dict:
    out = {k: v for k, v in job.items() if not k.startswith("_")}
    out["log"] = str(log_path(job["id"]))
    out["label"] = catalog.label(job.get("accel", ""))
    return out


def list_jobs() -> list[dict]:
    out = []
    for folder in sorted(jobs_dir().iterdir(), reverse=True):
        if (folder / "job.json").exists():
            job = job_file(folder.name).load()
            if job.get("id"):
                out.append(job)
    out.sort(key=lambda j: j.get("created_at", 0), reverse=True)
    return out


def create(spec: dict, download_root: str, worker_cmd: list[str]) -> dict:
    script = os.path.expanduser(str(spec.get("script", "")))
    if not os.path.isfile(script):
        raise EngineError("not_found", "找不到要运行的脚本或笔记本。")
    kind = "ipynb" if script.lower().endswith(".ipynb") else "py"
    if kind == "py" and not script.lower().endswith(".py"):
        raise EngineError("bad_job", "只支持 .py 脚本或 .ipynb 笔记本。")
    extra = [os.path.expanduser(p) for p in spec.get("files") or []]
    for path in extra:
        if not os.path.isfile(path):
            raise EngineError("not_found", f"找不到附带文件：{path}")
    names = [os.path.basename(p) for p in [script, *extra]]
    if len(set(names)) != len(names):
        raise EngineError("bad_job", "附带文件里有重名文件。")
    accel = spec.get("accel", "T4")
    if accel not in catalog.BY_ID:
        raise EngineError("bad_accel", f"不认识的加速器：{accel}")
    job_id = "j" + time.strftime("%m%d%H%M") + uuid.uuid4().hex[:4]
    name = (spec.get("name") or Path(script).stem)[:40]
    target = Path(os.path.expanduser(spec.get("download_to") or download_root)) / f"{name}-{job_id}"
    job = {
        "id": job_id,
        "name": name,
        "kind": kind,
        "script": script,
        "files": extra,
        "args": str(spec.get("args") or ""),
        "pip": str(spec.get("pip") or ""),
        "accel": accel,
        "high_mem": bool(spec.get("high_mem")),
        "keep": bool(spec.get("keep")),
        "max_hours": float(spec.get("max_hours") or 0),
        "download_to": str(target),
        "status": "queued",
        "created_at": time.time(),
        "started_at": None,
        "finished_at": None,
        "endpoint": None,
        "exit_code": None,
        "error": None,
        "est_cost": None,
        "log_offset": 0,
        "outputs": 0,
        "notified": False,
    }
    with job_file(job_id).edit() as saved:
        saved.update(job)
    log_path(job_id).touch()
    spawn(job_id, worker_cmd)
    return job_file(job_id).load()


def spawn(job_id: str, worker_cmd: list[str]) -> int:
    err = open(jobs_dir() / job_id / "worker.err", "ab")
    proc = subprocess.Popen(
        [*worker_cmd, "job-worker", job_id],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=err,
        start_new_session=True,
        close_fds=True,
    )
    with job_file(job_id).edit() as job:
        job["pid"] = proc.pid
    return proc.pid


def cancel(job_id: str) -> dict:
    with job_file(job_id).edit() as job:
        if not job.get("id"):
            raise EngineError("not_found", "找不到这个任务。")
        if job.get("status") in FINAL:
            return copy.deepcopy(job)
        job["cancel_requested"] = True
        worker_alive = _alive(job.get("pid"), job_id)
        snapshot = copy.deepcopy(job)
    if not worker_alive:
        # No worker to notice the flag: clean up directly.
        _finish_orphan(snapshot, "cancelled", "任务已取消。")
    return job_file(job_id).load()


def remove(job_id: str) -> None:
    job = job_file(job_id).load()
    if job.get("status") in ACTIVE and _alive(job.get("pid"), job_id):
        raise EngineError("busy", "任务还在运行，先取消它。")
    shutil.rmtree(jobs_dir() / job_id, ignore_errors=True)


def _finish_orphan(job: dict, status: str, message: str) -> None:
    endpoint = job.get("endpoint")
    if endpoint and not job.get("keep"):
        try:
            api = Api(auth.session())
            api.unassign(endpoint)
            registry.finish(endpoint, time.time(), {}, reason="job_" + status)
        except EngineError:
            pass
    with job_file(job["id"]).edit() as saved:
        saved.update({"status": status, "error": message if status == "failed" else None, "finished_at": time.time()})


def watch(worker_cmd: list[str]) -> list[dict]:
    """Restart workers that died mid-run (e.g. after the Mac slept or rebooted)."""
    out = []
    for job in list_jobs():
        if job.get("status") in ACTIVE and not _alive(job.get("pid"), job["id"]):
            if job.get("status") in ("running", "collecting", "stopping") and job.get("endpoint"):
                spawn(job["id"], worker_cmd)
            else:
                _finish_orphan(job, "failed", "准备阶段被中断（应用退出或电脑休眠）。")
            out.append(job["id"])
    return out


# ---------------------------------------------------------------- worker


class Worker:
    def __init__(self, job_id: str):
        self.id = job_id
        self.file = job_file(job_id)
        self.log = open(log_path(job_id), "a", encoding="utf-8")
        self.api: Api | None = None
        self.rt: dict | None = None
        self.rt_at = 0.0
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    # -- helpers
    def say(self, text: str) -> None:
        self.log.write(f"▸ {time.strftime('%H:%M:%S')} {text}\n")
        self.log.flush()

    def set(self, **fields) -> dict:
        with self.file.edit() as job:
            job.update(fields)
            return copy.deepcopy(job)

    def job(self) -> dict:
        return self.file.load()

    def kernel_id(self) -> str | None:
        return registry.get(self.job()["endpoint"]).get("kernel_id")

    def on_kernel(self, kid: str) -> None:
        registry.update(self.job()["endpoint"], kernel_id=kid)

    def runtime(self, force: bool = False) -> dict:
        if force or self.rt is None or time.time() - self.rt_at > TOKEN_REFRESH:
            self.rt = self.api.find(self.job()["endpoint"])
            self.rt_at = time.time()
        return self.rt

    def remote(self, code: str, timeout: float = 120) -> str:
        try:
            return run_quiet(self.runtime(), self.kernel_id(), code, self.on_kernel, timeout=timeout)
        except EngineError:
            # Token may have expired or the socket dropped: refresh once.
            return run_quiet(self.runtime(force=True), self.kernel_id(), code, self.on_kernel, timeout=timeout)

    # -- phases
    def allocate(self, job: dict) -> None:
        self.say(f"申请 {catalog.label(job['accel'])} 运行时{'（高内存）' if job['high_mem'] else ''}…")
        self.set(status="allocating", started_at=time.time())
        rt = self.api.assign(job["accel"], job["high_mem"])
        registry.created(rt["endpoint"], time.time(), job["accel"], rt["shape"], f"任务 · {job['name']}", job_id=job["id"])
        self.rt, self.rt_at = rt, time.time()
        self.set(endpoint=rt["endpoint"])
        self.say("运行时已就绪。")

    def upload(self, job: dict) -> None:
        self.set(status="uploading")
        self.remote("import os; os.makedirs('/content/job/outputs', exist_ok=True)")
        files = Files(self.runtime())
        for path in [job["script"], *job["files"]]:
            size = os.path.getsize(path)
            self.say(f"上传 {os.path.basename(path)}（{size / 1024:.1f} KB）")
            files.upload(path, f"{JOB_ROOT}/{os.path.basename(path)}")

    def command(self, job: dict) -> str:
        script = shlex.quote(os.path.basename(job["script"]))
        steps = []
        if job["pip"].strip():
            pkgs = job["pip"].strip()
            steps.append(f"uv pip install --system -q {pkgs} || python -m pip install -q {pkgs}")
        if job["kind"] == "py":
            steps.append(f"python -u {script} {job['args']}".strip())
        else:
            stem = shlex.quote(Path(job["script"]).stem + "-executed.ipynb")
            steps.append(
                "python -c 'import papermill' 2>/dev/null"
                " || uv pip install --system -q papermill || python -m pip install -q papermill"
            )
            steps.append(f"papermill --log-output --no-progress-bar -k python3 {script} outputs/{stem}")
        return " && ".join(f"( {s} )" for s in steps)

    def launch(self, job: dict) -> None:
        cmd = self.command(job)
        self.say("开始运行：" + cmd)
        self.set(status="running", log_offset=0)
        self.remote(LAUNCH.format(cmd=cmd))

    def kill_remote(self) -> None:
        try:
            self.remote(KILL)
        except EngineError as e:
            self.say(f"终止远端程序失败：{e.message}")

    def poll(self, job: dict) -> int:
        offset = int(job.get("log_offset") or 0)
        dead_polls = 0
        failures = 0
        while True:
            job = self.job()
            if job.get("cancel_requested"):
                self.kill_remote()
                raise Cancelled()
            limit = job.get("max_hours") or 0
            if limit and job.get("started_at") and time.time() - job["started_at"] > limit * 3600:
                self.kill_remote()
                raise EngineError("max_hours", f"超过设定的最长运行时间（{limit:g} 小时），已终止。")
            try:
                state = json.loads(self.remote(POLL.format(offset=offset)).strip().splitlines()[-1])
                failures = 0
            except EngineError as e:
                if e.code in ("gone", "signed_out", "auth"):
                    raise
                failures += 1
                if failures >= 40:  # about 20 minutes without contact
                    raise EngineError("lost", "长时间连不上运行时，任务按失败处理。") from e
                self.say(f"读取进度失败，稍后重试：{e.message}")
                time.sleep(POLL_SECONDS * 3)
                continue
            except (ValueError, IndexError) as e:
                failures += 1
                if failures >= 40:
                    raise EngineError("lost", "读取任务进度一直失败。") from e
                time.sleep(POLL_SECONDS)
                continue
            data = base64.b64decode(state["d"])
            if data:
                self.log.write(self.decoder.decode(data))
                self.log.flush()
            offset = state["n"]
            self.set(log_offset=offset)
            if state["x"] is not None and len(data) < 200000:
                self.log.write(self.decoder.decode(b"", final=True))
                try:
                    return int(state["x"])
                except ValueError:
                    return -1
            if not state["a"] and state["x"] is None:
                dead_polls += 1
                if dead_polls >= 2:
                    raise EngineError("crashed", "程序意外退出（可能内存不足被系统终止）。")
            else:
                dead_polls = 0
            if not data:
                time.sleep(POLL_SECONDS)

    def collect(self, job: dict) -> None:
        self.set(status="collecting")
        files = Files(self.runtime(force=True))
        try:
            items = files.walk(f"{JOB_ROOT}/outputs")
        except EngineError as e:
            self.say(f"读取输出目录失败：{e.message}")
            return
        if not items:
            self.say("outputs 文件夹是空的，没有需要下载的文件。")
            return
        root = Path(job["download_to"])
        total = 0
        count = 0
        for item in items:
            size = item.get("size") or 0
            if total + size > MAX_OUTPUT_BYTES:
                self.say("输出总大小超过 4 GB，剩余文件没有下载。")
                break
            rel = item["path"][len(f"{JOB_ROOT}/outputs/"):]
            try:
                files.download(item["path"], str(root / rel))
                total += size
                count += 1
            except EngineError as e:
                self.say(f"下载 {rel} 失败：{e.message}")
        self.set(outputs=count)
        self.say(f"已下载 {count} 个输出文件到 {root}")

    def release(self, job: dict, reason: str) -> None:
        endpoint = job.get("endpoint")
        if not endpoint:
            return
        if job.get("keep"):
            registry.update(endpoint, job_id=None)
            self.say("按设置保留运行时；不用时记得在「运行时」里停止。")
            return
        self.set(status="stopping")
        for attempt in range(3):
            try:
                self.api.unassign(endpoint)
                break
            except EngineError as e:
                if attempt == 2:
                    self.say(f"停止运行时失败：{e.message}。请在「运行时」里手动停止。")
                    return
                time.sleep(5)
        ledger_rates = {}
        try:
            from .cli import load_ledger

            ledger_rates = load_ledger().get("rates", {})
        except Exception:
            pass
        entry = registry.finish(endpoint, time.time(), ledger_rates, reason=reason)
        if entry:
            self.set(est_cost=entry["est_cost"])
            self.say(f"已停止运行时：用时 {entry['minutes']:.0f} 分钟，约 {entry['est_cost']:.2f} 单元。")

    def run(self) -> int:
        job = self.set(pid=os.getpid())
        try:
            # Idle sleep would pause progress tracking; caffeinate exits with us.
            subprocess.Popen(
                ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            pass
        final, error, code = "failed", None, None
        try:
            self.api = Api(auth.session())
            status = job.get("status")
            if status in ("queued", "allocating", "uploading", "installing") and not job.get("endpoint"):
                self.allocate(job)
                job = self.job()
                self.upload(job)
                self.launch(job)
            elif status in ("queued", "allocating", "uploading", "installing"):
                raise EngineError("interrupted", "准备阶段被中断，请重新提交任务。")
            else:
                self.say("继续跟踪任务…")
            job = self.job()
            if job["status"] == "running":
                code = self.poll(job)
                self.set(exit_code=code)
                self.say(f"程序结束，退出码 {code}。")
            job = self.job()
            self.collect(job)
            final = "done" if code in (0, None) else "failed"
            if code not in (0, None):
                error = f"程序退出码 {code}，详情看日志。"
        except Cancelled:
            final, error = "cancelled", None
            self.say("任务已取消。")
            try:
                self.collect(self.job())
            except Exception:
                pass
        except EngineError as e:
            error = e.message
            self.say(f"出错：{e.message} {e.hint}".strip())
        except Exception as e:  # keep the runtime from leaking on any bug
            error = f"{type(e).__name__}: {e}"
            self.say(f"出错：{error}")
        finally:
            try:
                if self.api is not None:
                    self.release(self.job(), reason=f"job_{final}")
            finally:
                self.set(status=final, error=error, finished_at=time.time())
                self.log.close()
        return 0 if final == "done" else 1


class Cancelled(Exception):
    pass


def work(job_id: str) -> int:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    return Worker(job_id).run()
