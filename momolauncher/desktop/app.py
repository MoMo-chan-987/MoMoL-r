# -*- coding: utf-8 -*-
"""MoMoLauncher 桌面窗口（pywebview / WebView2）。

进程结构：
- 主线程：WebView2 窗口（webview.start 阻塞）
- 后端：复用 momolauncher.service.web.WebApp，在 127.0.0.1 的随机空闲端口监听
- 托盘：pystray 独立线程，提供打开主界面/退出
- 单实例：命名互斥量 + 回环控制套接字，二次启动只唤醒已有窗口

关闭行为读取 config.yaml 的 desktop.close_behavior：
- minimize_to_taskbar（默认）：拦截关闭并最小化窗口，服务/调度继续运行
- minimize_to_tray：拦截关闭并隐藏到托盘
- exit：真正关闭窗口，停止服务与调度
"""

from __future__ import annotations

import ctypes
import json
import os
import pathlib
import socket
import sys
import threading
import time
import traceback
import webbrowser
from typing import Any

import webview

from .single_instance import (
    WINDOW_TITLE,
    SingleInstance,
    activate_window_by_handle,
    show_message_box,
)

# 首次启动窗口外框与官方启动器实测一致：1295×727（其客户区 1280×720，自绘边框）。
# MoMoLauncher 保留系统原生标题栏（frameless spike 未通过，见 docs/desktop.md），
# 因此 WebView 客户区约为 1280×690；首页在高度 ≤760 时启用紧凑排布。
DEFAULT_WIDTH = 1295
DEFAULT_HEIGHT = 727
MIN_WIDTH = 996
MIN_HEIGHT = 700
STATE_FILE_NAME = "desktop-state.json"


def resource_root() -> pathlib.Path:
    """PyInstaller 解包/安装目录或源码项目根。"""
    return pathlib.Path(__file__).resolve().parents[2]


def data_root() -> pathlib.Path:
    """便携数据根目录：打包态是 exe 所在目录，源码态是项目根。"""
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys.executable).resolve().parent
    return resource_root()


def icon_path() -> pathlib.Path:
    root = resource_root()
    for candidate in (
        root / "assets" / "momo.ico",
        pathlib.Path(sys.executable).resolve().parent / "assets" / "momo.ico",
    ):
        if candidate.exists():
            return candidate
    return root / "assets" / "momo.ico"


def _work_area() -> tuple[int, int, int, int]:
    if os.name == "nt":
        try:
            class RECT(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            rect = RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                if rect.right > rect.left and rect.bottom > rect.top:
                    return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
    return 0, 0, 1920, 1080


def _load_window_state(app_dir: pathlib.Path) -> dict[str, Any]:
    path = app_dir / STATE_FILE_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _save_window_state(app_dir: pathlib.Path, state: dict[str, Any]) -> None:
    try:
        app_dir.mkdir(parents=True, exist_ok=True)
        path = app_dir / STATE_FILE_NAME
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass


def resolve_geometry(app_dir: pathlib.Path) -> dict[str, int]:
    """计算恢复窗口的尺寸与位置，保证窗口至少有一块在屏幕工作区内。"""
    left, top, right, bottom = _work_area()
    work_w = max(640, right - left)
    work_h = max(480, bottom - top)
    default_w = min(DEFAULT_WIDTH, max(MIN_WIDTH, work_w - 80))
    default_h = min(DEFAULT_HEIGHT, max(MIN_HEIGHT, work_h - 80))
    state = _load_window_state(app_dir)
    width = state.get("width")
    height = state.get("height")
    x = state.get("x")
    y = state.get("y")
    width = int(width) if isinstance(width, (int, float)) and not isinstance(width, bool) else default_w
    height = int(height) if isinstance(height, (int, float)) and not isinstance(height, bool) else default_h
    width = max(MIN_WIDTH, min(width, work_w))
    height = max(MIN_HEIGHT, min(height, work_h))
    valid_x = isinstance(x, (int, float)) and not isinstance(x, bool)
    valid_y = isinstance(y, (int, float)) and not isinstance(y, bool)
    if valid_x and valid_y:
        x = int(x)
        y = int(y)
        # 恢复时窗口至少要有 200x120 在工作区里，否则居中。
        if x + width < left + 200 or x > right - 200 or y + height < top + 120 or y > bottom - 120:
            valid_x = False
        if valid_x:
            x = max(left, min(x, max(left, right - width)))
            y = max(top, min(y, max(top, bottom - height)))
    if not (valid_x and valid_y):
        x = left + max(0, (work_w - width) // 2)
        y = top + max(0, (work_h - height) // 2)
    return {"width": width, "height": height, "x": int(x), "y": int(y)}


def _write_error_log(app_dir: pathlib.Path, title: str, exc: BaseException) -> pathlib.Path:
    log_dir = app_dir / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "desktop-error.log"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {title}: {exc}\n")
            fh.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        return path
    except OSError:
        return log_dir / "desktop-error.log"


class DesktopJsApi:
    """暴露给 WebView 的少量桌面能力（window.pywebview.api.*）。"""

    def __init__(self, shell: "DesktopApp") -> None:
        self._shell = shell

    def open_external(self, url: str) -> bool:
        raw = str(url or "").strip()
        if not (raw.startswith("https://") or raw.startswith("http://")):
            return False
        try:
            opened = webbrowser.open(raw, new=2, autoraise=True)
            self._shell._log(f"打开外部链接: {raw}", "desktop")
            return bool(opened)
        except Exception as exc:  # noqa: BLE001
            self._shell._log(f"打开外部链接失败: {exc}", "desktop")
            return False

    def get_app_info(self) -> dict[str, Any]:
        return {"name": WINDOW_TITLE, "version": self._shell.version()}

    def minimize_window(self) -> bool:
        """原神启动后由前端调用：按设置最小化/隐藏窗口或保持不变。"""

        return self._shell.minimize_after_game_start()


class DesktopApp:
    def __init__(self, config_path: pathlib.Path, autostart: bool = False) -> None:
        self.config_path = pathlib.Path(config_path).resolve()
        self.app_dir = self.config_path.parent
        self.autostart = bool(autostart)
        self._window: webview.Window | None = None
        self._tray = None
        self._single: SingleInstance | None = None
        self._web_app: Any = None
        self._server: Any = None
        self._http_thread: threading.Thread | None = None
        self._exiting = False
        self._tray_started = False
        self._geom_lock = threading.Lock()
        self._geom_timer: threading.Timer | None = None
        self._show_after_start = not self.autostart
        self._loaded_hook_installed = False
        self._log_path: pathlib.Path | None = None

    # ---- 基础 -----------------------------------------------------------
    def version(self) -> str:
        try:
            from momolauncher import __version__

            return str(__version__)
        except Exception:
            return "0.0.0"

    def _log(self, message: str, component: str = "desktop") -> None:
        if self._web_app is not None:
            try:
                self._web_app.log(message, component)
                return
            except Exception:
                pass
        try:
            log_dir = self.app_dir / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            with (log_dir / "desktop.log").open("a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{component}] {message}\n")
        except OSError:
            pass

    def _read_close_behavior(self) -> str:
        try:
            from momolauncher.core.config import load_config

            cfg = load_config(self.config_path)
            value = str((cfg.get("desktop") or {}).get("close_behavior") or "").strip()
            if value in ("minimize_to_taskbar", "minimize_to_tray", "exit"):
                return value
        except Exception:
            pass
        return "minimize_to_taskbar"

    def _read_post_launch_behavior(self) -> str:
        """读取“游戏启动后”行为：最小化到任务栏/系统托盘，或保持窗口显示。"""

        try:
            from momolauncher.core.config import load_config
            from momolauncher.core.desktop import POST_LAUNCH_BEHAVIOR_DEFAULT, POST_LAUNCH_BEHAVIOR_VALUES

            config_path = getattr(self, "config_path", None)
            if config_path is None:
                return POST_LAUNCH_BEHAVIOR_DEFAULT
            cfg = load_config(config_path)
            value = str((cfg.get("desktop") or {}).get("post_launch_behavior") or "").strip()
            if value in POST_LAUNCH_BEHAVIOR_VALUES:
                return value
        except Exception:
            pass
        return "minimize_to_taskbar"

    # ---- 后端 -----------------------------------------------------------
    def _start_backend(self) -> str:
        os.environ["MOMOLAUNCHER_DESKTOP"] = "1"
        from momolauncher import service as _service  # noqa: F401
        from momolauncher.service import web as web_module

        if not self.config_path.exists():
            from momolauncher.core.config import create_config

            create_config(self.config_path)

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])

        web_app = web_module.WebApp(self.config_path, "127.0.0.1", port)
        # 安装版一键更新下载/校验完成后，由更新器调用该回调退出应用，给静默安装让出文件锁。
        web_app.quit_callback = self._quit_for_update
        web_module.Handler.app = web_app
        server, actual_port = web_module.create_server("127.0.0.1", port)
        web_app.port = actual_port
        web_app._server = server
        self._web_app = web_app
        self._server = server
        web_app.start()
        self._http_thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="momolauncher-http",
            daemon=True,
        )
        self._http_thread.start()
        url = web_module.local_app_url("127.0.0.1", actual_port)
        self._log(f"MoMoLauncher 桌面版已启动，本地界面服务: {url}", "desktop")
        return url

    # ---- 窗口事件 -------------------------------------------------------
    def _on_loaded(self, *_args) -> None:
        window = self._window
        if window is None:
            return
        if not self._loaded_hook_installed:
            self._loaded_hook_installed = True
            try:
                self._install_external_link_hook()
            except Exception as exc:
                self._log(f"安装外链拦截脚本失败: {exc}", "desktop")
        if not self._tray_started:
            self._start_tray()

    def _install_external_link_hook(self) -> None:
        window = self._window
        if window is None:
            return
        js = r"""
        (function(){
          if (window.__momoExternalHook) { return; }
          window.__momoExternalHook = true;
          function openExt(url) {
            try {
              if (window.pywebview && window.pywebview.api && window.pywebview.api.open_external) {
                window.pywebview.api.open_external(String(url));
                return true;
              }
            } catch (e) {}
            return false;
          }
          document.addEventListener('click', function(e){
            var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
            if (!a) { return; }
            var href = a.href || '';
            if (!/^https?:\/\//i.test(href)) { return; }
            if (a.target === '_blank' || a.getAttribute('target') === '_blank') {
              e.preventDefault();
              if (!openExt(href)) { window.open(href, '_blank', 'noopener'); }
            }
          }, true);
          var originalOpen = window.open;
          window.open = function(url) {
            if (url && /^https?:\/\//i.test(String(url))) {
              if (openExt(url)) { return null; }
            }
            return originalOpen ? originalOpen.apply(window, arguments) : null;
          };
        })();
        """
        window.evaluate_js(js)

    def _on_geometry_event(self, *_args) -> None:
        if self._exiting or self._window is None:
            return
        self._schedule_geometry_save()

    def _schedule_geometry_save(self) -> None:
        with self._geom_lock:
            if self._geom_timer is not None:
                try:
                    self._geom_timer.cancel()
                except Exception:
                    pass
            timer = threading.Timer(0.45, self._save_geometry)
            timer.daemon = True
            self._geom_timer = timer
        timer.start()

    def _save_geometry(self) -> None:
        window = self._window
        if window is None or self._exiting:
            return
        try:
            if not window.events.shown.is_set():
                return
            state = {
                "width": int(window.width),
                "height": int(window.height),
                "x": int(window.x),
                "y": int(window.y),
            }
        except Exception:
            return
        if state["width"] < 200 or state["height"] < 200:
            return
        _save_window_state(self.app_dir, state)

    def _on_closing(self, *_args) -> bool:
        if self._exiting:
            return True
        # 关闭前总是记下窗口几何，下一次打开恢复。
        try:
            self._save_geometry()
        except Exception:
            pass
        behavior = self._read_close_behavior()
        self._log(f"关闭窗口请求，处理方式: {behavior}", "desktop")
        if behavior == "exit":
            self._exiting = True
            return True
        if behavior == "minimize_to_tray":
            threading.Thread(target=self._hide_to_tray, daemon=True).start()
            return False
        # 默认最小化到任务栏，进程与调度继续运行。
        threading.Thread(target=self._minimize_to_taskbar, daemon=True).start()
        return False

    def _minimize_to_taskbar(self) -> None:
        window = self._window
        if window is None:
            return
        try:
            window.minimize()
        except Exception as exc:
            self._log(f"最小化到任务栏失败: {exc}", "desktop")

    def minimize_after_game_start(self) -> bool:
        """检测到游戏已启动后按设置处理窗口（不改关闭行为/不停止调度）。"""

        if self._window is None:
            return False
        try:
            self._save_geometry()
        except Exception:
            pass
        behavior = self._read_post_launch_behavior()
        if behavior == "stay_open":
            self._log("检测到原神进程已启动，保持窗口显示", "desktop")
            return True
        if behavior == "minimize_to_tray":
            self._log("检测到原神进程已启动，自动隐藏到系统托盘", "desktop")
            try:
                threading.Thread(target=self._hide_to_tray, daemon=True).start()
                return True
            except Exception as exc:
                self._log(f"自动隐藏到系统托盘失败: {exc}", "desktop")
                return False
        self._log("检测到原神进程已启动，自动最小化窗口到任务栏", "desktop")
        try:
            threading.Thread(target=self._minimize_to_taskbar, daemon=True).start()
            return True
        except Exception as exc:
            self._log(f"自动最小化到任务栏失败: {exc}", "desktop")
            return False

    def _hide_to_tray(self) -> None:
        window = self._window
        if window is None:
            return
        try:
            window.hide()
            if not self._tray_started:
                self._start_tray()
        except Exception as exc:
            self._log(f"最小化到托盘失败: {exc}", "desktop")

    # ---- 托盘 -----------------------------------------------------------
    def _start_tray(self) -> None:
        if self._tray_started:
            return
        try:
            from PIL import Image
            import pystray

            icon_file = icon_path()
            image = Image.open(icon_file)
            menu = pystray.Menu(
                pystray.MenuItem("打开主界面", self._tray_show, default=True),
                pystray.MenuItem("退出 MoMoLauncher", self._tray_exit),
            )
            self._tray = pystray.Icon("MoMoLauncher", image, WINDOW_TITLE, menu)
            self._tray.run_detached()
            self._tray_started = True
            self._log("系统托盘已启动", "desktop")
        except Exception as exc:
            self._tray_started = False
            self._log(f"系统托盘启动失败: {exc}", "desktop")
            if self.autostart and self._window is not None:
                # 隐藏启动又没托盘会让用户找不到窗口，退化为显示主窗口。
                try:
                    self._window.show()
                except Exception:
                    pass

    def _tray_show(self, *_args) -> None:
        self.activate_window()

    def _tray_exit(self, *_args) -> None:
        self._exit_from_tray()

    def _exit_from_tray(self) -> None:
        if self._exiting:
            return
        self._exiting = True
        self._log("从托盘退出 MoMoLauncher", "desktop")
        try:
            self._save_geometry()
        except Exception:
            pass
        window = self._window
        if window is not None:
            try:
                window.destroy()
            except Exception:
                pass

    def _quit_for_update(self) -> None:
        """一键更新：保存窗口状态并以退出方式关闭（不能被“关闭=最小化”拦截）。"""

        if self._exiting:
            return
        self._exiting = True
        self._log("收到一键更新指令，保存窗口状态并退出以完成安装", "desktop")
        try:
            self._save_geometry()
        except Exception:
            pass
        window = self._window
        if window is not None:
            try:
                window.destroy()
            except Exception as exc:
                self._log(f"一键更新退出主窗口失败: {exc}", "desktop")

    # ---- 唤醒 -----------------------------------------------------------
    def activate_window(self) -> None:
        """从托盘或第二个实例唤醒已有窗口。"""
        window = self._window
        if window is None:
            return
        try:
            if not window.events.shown.is_set():
                # 隐藏启动时 Shown 通常已经触发；万一尚未触发，稍等再试。
                window.events.shown.wait(3)
            window.show()
            try:
                window.restore()
            except Exception:
                pass
            activate_window_by_handle()
        except Exception as exc:
            self._log(f"唤醒窗口失败: {exc}", "desktop")
            activate_window_by_handle()

    def _after_gui_start(self) -> None:
        # webview.start 的 func 在 GUI 主循环启动后于独立线程执行。
        if self._window is None:
            return
        if not self._tray_started:
            self._start_tray()
        if self._show_after_start:
            try:
                # 创建时已 focus=True；这里只确保窗口在前台。
                self._window.show()
                activate_window_by_handle()
            except Exception:
                pass

    # ---- 启动/清理 ------------------------------------------------------
    def run(self) -> int:
        self.app_dir.mkdir(parents=True, exist_ok=True)
        self._log_path = self.app_dir / "logs" / "desktop.log"
        guard = SingleInstance(self.app_dir)
        self._single = guard
        if not guard.acquire_mutex():
            if guard.notify_primary(timeout=6.0):
                return 0
            show_message_box("MoMoLauncher 已经在运行，但暂时无法唤醒已有窗口。请从任务栏或系统托盘打开。")
            return 0
        try:
            guard.start_control_server(self.activate_window)
        except Exception as exc:
            self._log(f"单实例控制通道启动失败: {exc}", "desktop")

        try:
            url = self._start_backend()
            geometry = resolve_geometry(self.app_dir)
            webview_data = self.app_dir / "data" / "webview"
            webview_data.mkdir(parents=True, exist_ok=True)
            self._window = webview.create_window(
                WINDOW_TITLE,
                url,
                width=geometry["width"],
                height=geometry["height"],
                x=geometry["x"],
                y=geometry["y"],
                min_size=(MIN_WIDTH, MIN_HEIGHT),
                resizable=True,
                frameless=False,
                hidden=self.autostart,
                focus=not self.autostart,
                background_color="#100A1B",
                js_api=DesktopJsApi(self),
                text_select=True,
                zoomable=False,
            )
            self._window.events.closing += self._on_closing
            self._window.events.loaded += self._on_loaded
            self._window.events.resized += self._on_geometry_event
            self._window.events.moved += self._on_geometry_event
            webview.start(
                self._after_gui_start,
                gui="edgechromium",
                debug=False,
                private_mode=False,
                storage_path=str(webview_data),
                icon=str(icon_path()),
            )
            return 0
        except Exception as exc:
            log_path = _write_error_log(self.app_dir, "桌面窗口启动失败", exc)
            self._log(f"桌面窗口启动失败: {exc}", "desktop")
            show_message_box(f"MoMoLauncher 启动失败：{exc}\n\n详细信息已写入：{log_path}")
            return 1
        finally:
            self._exiting = True
            if self._geom_timer is not None:
                try:
                    self._geom_timer.cancel()
                except Exception:
                    pass
            if self._tray is not None:
                try:
                    self._tray.stop()
                except Exception:
                    pass
            if self._single is not None:
                try:
                    self._single.close()
                except Exception:
                    pass
            if self._web_app is not None:
                try:
                    self._web_app.stop()
                except Exception:
                    pass
            if self._server is not None:
                try:
                    self._server.shutdown()
                except Exception:
                    pass
                try:
                    self._server.server_close()
                except Exception:
                    pass
            self._log("MoMoLauncher 已退出", "desktop")


def run_desktop(autostart: bool = False, config_path: pathlib.Path | None = None) -> int:
    """桌面入口：由 main.py 调用。"""
    app_dir = data_root()
    path = pathlib.Path(config_path) if config_path else app_dir / "config.yaml"
    shell = DesktopApp(path, autostart=autostart)
    return shell.run()
