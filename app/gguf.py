"""灵犀私有的本机文本推理引擎。进程按需启动，不读取用户的外部连接。"""
from __future__ import annotations

import ctypes
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "models" / ".runtime" / "llama-b13840"
SERVER = RUNTIME / "llama-server.exe"
MODEL = "Qwen3.5-2B-UD-Q4_K_XL"
MODEL_BYTES = 1339752704


def weight(directory: Path) -> Path | None:
    """只接入验证过的文本模型，避免将视觉投影或分片误认为独立模型。"""
    if directory.name != MODEL:
        return None
    return directory / (MODEL + ".gguf")


def check(directory: Path) -> tuple[bool, str]:
    path = weight(directory)
    if path is None or not path.is_file() or path.stat().st_size != MODEL_BYTES:
        return False, "本机量化模型缺失或大小不正确"
    if not SERVER.is_file():
        return False, "缺少灵犀内置的推理运行库"
    return True, "ok"


def _bind_job(process: subprocess.Popen):
    """把子进程放入系统作业。主服务被强制结束时，系统也会清理显存。"""
    from ctypes import wintypes as w

    class Limits(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
                    ("flags", w.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
                    ("count", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD),
                    ("scheduling", w.DWORD), ("io", ctypes.c_ulonglong * 6),
                    ("memory", ctypes.c_size_t * 4)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
    k.CreateJobObjectW.restype = w.HANDLE
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.CloseHandle.argtypes = [w.HANDLE]
    handle = k.CreateJobObjectW(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = Limits()
    limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (k.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and k.AssignProcessToJobObject(handle, int(process._handle))):
        error = ctypes.WinError(ctypes.get_last_error())
        k.CloseHandle(handle)
        raise error
    return lambda: k.CloseHandle(handle)


class LocalGGUF:
    """由 ChatEngine 的锁串行管理。仅通过回环地址访问本次启动的子进程。"""

    def __init__(self, directory: Path, device: str):
        ok, reason = check(directory)
        if not ok:
            raise RuntimeError(reason)
        self._release = None
        self._key = secrets.token_urlsafe(32)
        self._alias = "lingxi-" + secrets.token_hex(12)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self._port = sock.getsockname()[1]
        args = [str(SERVER), "-m", str(weight(directory)), "--alias", self._alias,
                "--host", "127.0.0.1", "--port", str(self._port), "--offline",
                "--no-webui", "--no-slots", "--no-agent", "--no-mmproj",
                "--parallel", "1", "--ctx-size", "16384", "--reasoning", "off",
                "--log-disable", "--timeout", "180"]
        if device == "cpu":
            args.extend(["--device", "none", "-ngl", "0"])
        else:
            args.extend(["--device", "CUDA0", "-ngl", "all"])
        env = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_")}
        env["LLAMA_API_KEY"] = self._key
        self.proc = subprocess.Popen(args, cwd=RUNTIME, env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self._release = _bind_job(self.proc)
            self._wait_ready()
        except BaseException:
            self.close()
            raise

    def close(self):
        if self._release:
            self._release()
            self._release = None
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=5)

    def _wait_ready(self):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"本机推理引擎启动失败（退出码 {self.proc.returncode}），请检查显存和运行库")
            conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=1)
            try:
                conn.request("GET", "/health")
                if conn.getresponse().status == 200:
                    conn.close()
                    conn.request("GET", "/v1/models", headers={"Authorization": "Bearer " + self._key})
                    reply = json.load(conn.getresponse())
                    if any(m.get("id") == self._alias for m in reply.get("data", [])):
                        return
                    raise RuntimeError("本机模型没有通过启动检查")
            except (OSError, http.client.HTTPException):
                pass
            finally:
                conn.close()
            time.sleep(.15)
        raise TimeoutError("本机推理引擎启动超时")

    def stream(self, messages, limit, temperature, device, deadline, cancelled, *, json_schema=None):
        if self.proc.poll() is not None:
            raise RuntimeError("本机推理引擎已停止，请重试")
        payload = {"model": self._alias, "messages": messages, "max_tokens": limit,
                   "temperature": max(0., min(float(temperature), 1.5)),
                   "stream": True, "stream_options": {"include_usage": True},
                   "chat_template_kwargs": {"enable_thinking": False}}
        if json_schema is not None:
            payload["response_format"] = {"type":"json_schema",
                "json_schema":{"name":"items", "strict":True, "schema":json_schema}}
        conn = http.client.HTTPConnection("127.0.0.1", self._port,
                                          timeout=max(.1, deadline - time.monotonic()))
        pieces, usage = [], {}
        done = threading.Event()
        try:
            if json_schema is not None:
                # 在首个字到来前也能取消长输入，及时释放共享模型锁。
                conn.connect()
                sock = conn.sock
                def interrupt():
                    while not done.wait(.04):
                        if cancelled() or time.monotonic() >= deadline:
                            try:
                                sock.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                pass
                            break
                threading.Thread(target=interrupt, name="gguf-interrupt", daemon=True).start()
            conn.request("POST", "/v1/chat/completions", json.dumps(payload, ensure_ascii=False).encode(),
                         {"Authorization": "Bearer " + self._key, "Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"本机推理失败（{response.status}），请检查输入长度或重新加载模型")
            for line in response:
                if cancelled() or time.monotonic() >= deadline:
                    raise TimeoutError("本机生成已取消或超时")
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    break
                event = json.loads(data)
                if event.get("error"):
                    raise RuntimeError("本机推理中断，请缩短输入后重试")
                usage = event.get("usage") or usage
                for item in event.get("choices", []):
                    delta = item.get("delta", {}).get("content")
                    if delta:
                        pieces.append(delta)
                        yield {"delta": delta}
            else:
                raise RuntimeError("本机推理连接提前结束")
        finally:
            done.set()
            conn.close()
        answer = "".join(pieces).strip()
        if not answer:
            raise RuntimeError("本机模型未返回正文")
        yield {"done": True, "answer": answer, "device": device, "vl": False,
               "prompt_tokens": usage.get("prompt_tokens", 0),
               "completion_tokens": usage.get("completion_tokens", 0),
               "input_truncated": False}
