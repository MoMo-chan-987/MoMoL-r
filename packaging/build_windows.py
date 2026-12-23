# -*- coding: utf-8 -*-
"""构建 MoMoLauncher Windows 桌面包与安装包。

步骤：
1. PyInstaller 生成 dist/MoMoLauncher（onedir、windowed、WebView2 UI）
2. 把本地 Ex_M 的 Release 目录复制到 dist/MoMoLauncher/ex_m/Release（不进入 Git）
3. 用 Inno Setup 编译 installer/MoMoLauncher.iss 到 release/
4. 生成 release/SHA256SUMS.txt

用法（在项目根）：
    .venv/Scripts/python.exe packaging/build_windows.py
    .venv/Scripts/python.exe packaging/build_windows.py --skip-installer
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import shutil
import subprocess
import sys
import time
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
APP_DIST = DIST / "MoMoLauncher"
BUILD_DIR = ROOT / "build" / "pyinstaller"
RELEASE_DIR = ROOT / "release"
EXM_SOURCE = ROOT / "ex_m" / "Release"
ISCC_CANDIDATES = [
    pathlib.Path.home() / "AppData" / "Local" / "Programs" / "Inno Setup 6" / "ISCC.exe",
    pathlib.Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    pathlib.Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
]


def project_version() -> str:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        data = tomllib.load(fh)
    return str(data["project"]["version"])


def find_iscc() -> pathlib.Path:
    for candidate in ISCC_CANDIDATES:
        if candidate.exists():
            return candidate
    env = shutil.which("iscc") or shutil.which("ISCC")
    if env:
        return pathlib.Path(env)
    raise RuntimeError("找不到 Inno Setup 的 ISCC.exe；请先安装 Inno Setup 6")


def run_step(cmd: list[str], cwd: pathlib.Path = ROOT) -> None:
    print("+", " ".join(str(x) for x in cmd), flush=True)
    completed = subprocess.run(cmd, cwd=str(cwd))
    if completed.returncode != 0:
        raise SystemExit(f"命令失败（退出码 {completed.returncode}）：{cmd[0]}")


def build_exe() -> None:
    if APP_DIST.exists():
        shutil.rmtree(APP_DIST)
    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        "MoMoLauncher",
        "--distpath",
        str(DIST),
        "--workpath",
        str(BUILD_DIR),
        "--specpath",
        str(BUILD_DIR),
        "--icon",
        str(ROOT / "assets" / "momo.ico"),
        "--version-file",
        str(ROOT / "packaging" / "version_info.txt"),
        "--add-data",
        f"{ROOT / 'momolauncher' / 'webui'};momolauncher/webui",
        "--add-data",
        f"{ROOT / 'assets'};assets",
        "--hidden-import",
        "webview.platforms.winforms",
        "--hidden-import",
        "webview.platforms.edgechromium",
        "--hidden-import",
        "pystray._win32",
        "--collect-submodules",
        "webview.platforms",
        str(ROOT / "main.py"),
    ]
    run_step(cmd)
    if not (APP_DIST / "MoMoLauncher.exe").exists():
        raise SystemExit("PyInstaller 完成但未找到 dist/MoMoLauncher/MoMoLauncher.exe")


def copy_exm() -> None:
    if not (EXM_SOURCE / "loader.release.exe").exists():
        raise SystemExit(f"找不到 Ex_M：{EXM_SOURCE / 'loader.release.exe'}")
    target = APP_DIST / "ex_m" / "Release"
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(EXM_SOURCE, target)
    print(f"已复制 Ex_M -> {target}")


def build_installer() -> pathlib.Path:
    iscc = find_iscc()
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    run_step([str(iscc), str(ROOT / "installer" / "MoMoLauncher.iss")])
    version = project_version()
    installer = RELEASE_DIR / f"MoMoLauncher-Setup-{version}.exe"
    if not installer.exists():
        raise SystemExit(f"安装包未生成：{installer}")
    sums = []
    for path in sorted(RELEASE_DIR.glob("*.exe")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        sums.append(f"{digest}  {path.name}")
    (RELEASE_DIR / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="ascii")
    print("SHA256SUMS:")
    for line in sums:
        print(" ", line)
    return installer


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-installer", action="store_true")
    parser.add_argument("--skip-exe", action="store_true")
    args = parser.parse_args()
    started = time.time()
    if not args.skip_exe:
        build_exe()
    if not (APP_DIST / "ex_m" / "Release" / "loader.release.exe").exists():
        copy_exm()
    if not args.skip_installer:
        installer = build_installer()
        print(f"完成，用时 {time.time() - started:.1f}s；安装包: {installer}")
    else:
        print(f"完成 exe，用时 {time.time() - started:.1f}s；目录: {APP_DIST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
