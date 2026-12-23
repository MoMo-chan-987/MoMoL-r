# -*- coding: utf-8 -*-
"""Windows 单实例与唤醒已有窗口。

使用命名互斥量保证只有一个桌面实例；首个实例在回环地址开一个很小的控制套接字，
把端口与随机 token 写到程序目录的 ``desktop-ipc.json``。第二次启动读取该文件，
向首实例发送 ``show`` 请求后退出。首实例不可达时尝试按窗口标题唤醒，仍失败则退出。
"""

from __future__ import annotations

import ctypes
import json
import os
import pathlib
import secrets
import socket
import threading
import time
from typing import Callable

MUTEX_NAME = "Local\\MoMoLauncher.SingleInstance"
WINDOW_TITLE = "MoMoLauncher"
IPC_FILE_NAME = "desktop-ipc.json"
ERROR_ALREADY_EXISTS = 183


def _find_window(title: str = WINDOW_TITLE) -> int:
    if os.name != "nt":
        return 0
    try:
        return int(ctypes.windll.user32.FindWindowW(None, title))
    except Exception:
        return 0


def activate_window_by_handle(hwnd: int | None = None) -> bool:
    """用 Win32 把现有窗口还原并置于前台（作为 IPC 之外的兜底）。"""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = int(hwnd or 0) or _find_window()
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


class SingleInstance:
    """命名互斥量 + 回环控制套接字。"""

    def __init__(self, state_dir: pathlib.Path) -> None:
        self.state_dir = pathlib.Path(state_dir)
        self.ipc_path = self.state_dir / IPC_FILE_NAME
        self._mutex = None
        self._server: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._token = ""

    # ---- 互斥量 ---------------------------------------------------------
    def acquire_mutex(self) -> bool:
        """返回 True 表示本进程成为主实例；False 表示已有实例在运行。"""
        if os.name != "nt":
            return True
        kernel32 = ctypes.windll.kernel32
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            # 无法创建互斥量时宁可继续启动，也不要卡死用户。
            return True
        if int(kernel32.GetLastError()) == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        self._mutex = handle
        return True

    def release_mutex(self) -> None:
        if self._mutex and os.name == "nt":
            try:
                ctypes.windll.kernel32.CloseHandle(self._mutex)
            except Exception:
                pass
        self._mutex = None

    # ---- 控制套接字 -----------------------------------------------------
    def start_control_server(self, on_show: Callable[[], None]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._token = secrets.token_hex(16)
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        server.bind(("127.0.0.1", 0))
        server.listen(8)
        server.settimeout(0.4)
        self._server = server
        try:
            payload = {"port": server.getsockname()[1], "token": self._token, "pid": os.getpid()}
            temp = self.ipc_path.with_suffix(".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.ipc_path)
        except OSError:
            pass
        self._thread = threading.Thread(
            target=self._accept_loop,
            args=(on_show,),
            name="momolauncher-ipc",
            daemon=True,
        )
        self._thread.start()

    def _accept_loop(self, on_show: Callable[[], None]) -> None:
        server = self._server
        if server is None:
            return
        while not self._stop.is_set():
            try:
                conn, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception:
                continue
            threading.Thread(
                target=self._handle_conn,
                args=(conn, on_show),
                name="momolauncher-ipc-conn",
                daemon=True,
            ).start()

    def _handle_conn(self, conn: socket.socket, on_show: Callable[[], None]) -> None:
        try:
            conn.settimeout(2.0)
            data = b""
            while b"\n" not in data and len(data) < 4096:
                chunk = conn.recv(1024)
                if not chunk:
                    break
                data += chunk
            try:
                message = json.loads(data.decode("utf-8") or "{}")
            except Exception:
                message = {}
            if message.get("token") == self._token and message.get("action") == "show":
                try:
                    on_show()
                except Exception:
                    pass
                conn.sendall(b'{"ok": true}\n')
            else:
                conn.sendall(b'{"ok": false}\n')
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def notify_primary(self, timeout: float = 5.0) -> bool:
        """请求已运行的主实例显示窗口；成功返回 True。"""
        deadline = time.monotonic() + max(0.2, float(timeout))
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            try:
                payload = json.loads(self.ipc_path.read_text(encoding="utf-8"))
                port = int(payload["port"])
                token = str(payload["token"])
                with socket.create_connection(("127.0.0.1", port), timeout=1.2) as conn:
                    conn.settimeout(1.5)
                    conn.sendall(
                        (json.dumps({"token": token, "action": "show"}) + "\n").encode("utf-8")
                    )
                    reply = conn.recv(512)
                    if b'"ok": true' in reply or b'"ok":true' in reply:
                        return True
            except Exception as exc:  # 主实例可能还在启动
                last_error = exc
                time.sleep(0.15)
        # 回环控制失败时按窗口标题兜底
        if activate_window_by_handle():
            return True
        self._last_notify_error = last_error
        return False

    def close(self) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except Exception:
                pass
            self._server = None
        try:
            if self.ipc_path.exists():
                self.ipc_path.unlink()
        except OSError:
            pass
        self.release_mutex()


def show_message_box(text: str, title: str = WINDOW_TITLE) -> None:
    """无控制台时给用户一个错误提示。"""
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(None, str(text), str(title), 0x10)
            return
        except Exception:
            pass
    print(f"{title}: {text}")
