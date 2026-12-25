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
import re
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
GFU_SOURCE = ROOT / "gfu"
GFU_DIST = APP_DIST / "gfu"
GFU_REQUIRED_FILES = ("unlockfps_nc.exe", "LICENSE", "PROVENANCE.txt")
# 由 gfu/PROVENANCE.txt 固定；下载并验证上游 v3.6.1 自包含归档后填写。
GFU_ENTRY_SHA256 = "1bf1bb6905f217e28d0082d3ac96da414198a50c438453647c84ab1e12a7362c"
ISCC_CANDIDATES = [
    pathlib.Path.home() / "AppData" / "Local" / "Programs" / "Inno Setup 6" / "ISCC.exe",
    pathlib.Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    pathlib.Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
]
# 运行期数据绝不能被打进 exe 目录或安装包：构建前后都做硬检查。
DIST_FORBIDDEN_ROOT = ("config.yaml", "desktop-state.json", "desktop-ipc.json", "qrcode.png", "data", "logs")


def runtime_data_in_dist() -> list[str]:
    hits: list[str] = []
    if not APP_DIST.exists():
        return hits
    for name in DIST_FORBIDDEN_ROOT:
        if (APP_DIST / name).exists():
            hits.append(name)
    for path in APP_DIST.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(APP_DIST).as_posix()
        name = path.name.lower()
        if name == "fps_config.json":
            hits.append(rel)
        if (
            name in {"config.yaml", "desktop-state.json", "desktop-ipc.json", "qrcode.png"}
            or name.endswith((".log", ".har", ".cookie", ".dmp"))
            or name.startswith("credentials")
        ):
            hits.append(rel)
    return sorted(set(hits))


def assert_clean_dist() -> None:
    hits = runtime_data_in_dist()
    if hits:
        raise SystemExit(
            "构建中止：dist/MoMoLauncher 中发现运行期数据/账号凭证，绝不能打包或上传：\n  - "
            + "\n  - ".join(hits[:20])
            + "\n请清理 dist 后重试（或删除 dist 重新构建）。"
        )
    print("已确认 dist/MoMoLauncher 不含 config/data/logs/凭证/日志等运行期数据")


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


def copy_gfu() -> None:
    missing = [name for name in GFU_REQUIRED_FILES if not (GFU_SOURCE / name).is_file()]
    if missing:
        raise SystemExit(f"找不到随包 GFU 文件：{missing}（需要上游 v3.6.1 self-contained 解压内容、LICENSE 与 PROVENANCE.txt）")
    if GFU_ENTRY_SHA256:
        actual = hashlib.sha256((GFU_SOURCE / "unlockfps_nc.exe").read_bytes()).hexdigest()
        if actual.lower() != GFU_ENTRY_SHA256.lower():
            raise SystemExit(f"GFU 入口文件 SHA-256 不匹配：{actual}")
    if GFU_DIST.exists():
        shutil.rmtree(GFU_DIST)
    GFU_DIST.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(GFU_SOURCE, GFU_DIST, ignore=shutil.ignore_patterns("fps_config.json", "*.tmp", "__pycache__"))
    if (GFU_DIST / "fps_config.json").exists():
        raise SystemExit("GFU dist 中不得包含运行期 fps_config.json")
    print(f"已复制 GFU -> {GFU_DIST}")


def copy_exm() -> None:
    if not (EXM_SOURCE / "loader.release.exe").exists():
        raise SystemExit(f"找不到 Ex_M：{EXM_SOURCE / 'loader.release.exe'}")
    target = APP_DIST / "ex_m" / "Release"
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(EXM_SOURCE, target)
    print(f"已复制 Ex_M -> {target}")


def clear_exm_dist_gamepath() -> None:
    """新用户不能继承构建机本地的 Ex_M 游戏路径；发布包中的 gamepath 必须为空。"""
    config = APP_DIST / "ex_m" / "Release" / "config"
    if not config.is_file():
        raise SystemExit(f"构建中止：缺少 Ex_M 配置 {config}")
    text = config.read_bytes().decode("utf-8", errors="surrogateescape")
    output: list[str] = []
    found = False
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        if re.match(r"^\s*gamepath\s*=", content, flags=re.IGNORECASE):
            if not found:
                output.append("gamepath=" + line[len(content):])
                found = True
            continue
        output.append(line)
    if not found:
        if output and not output[-1].endswith(("\n", "\r")):
            output[-1] += "\n"
        output.append("gamepath=\n")
    config.write_text(
        "".join(output),
        encoding="utf-8",
        errors="surrogateescape",
        newline="",
    )
    print("已清空 dist 中 Ex_M 的 gamepath（避免新用户继承构建机游戏路径）")


def build_installer() -> pathlib.Path:
    iscc = find_iscc()
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    assert_clean_dist()
    # 清掉旧的安装包/SHA，确保 release/ 里永远只有本次产物，避免旧包或杂项被上传。
    for old in list(RELEASE_DIR.glob("*.exe")) + [RELEASE_DIR / "SHA256SUMS.txt"]:
        if old.exists():
            old.unlink()
    run_step([str(iscc), str(ROOT / "installer" / "MoMoLauncher.iss")])
    version = project_version()
    installer = RELEASE_DIR / f"MoMoLauncher-Setup-{version}.exe"
    if not installer.exists():
        raise SystemExit(f"安装包未生成：{installer}")
    unexpected = sorted(
        p.name for p in RELEASE_DIR.iterdir() if p.is_file() and p.name not in {installer.name, "SHA256SUMS.txt"}
    )
    if unexpected:
        raise SystemExit(f"release/ 出现白名单外的文件，拒绝生成 SHA256SUMS：{unexpected}")
    digest = hashlib.sha256(installer.read_bytes()).hexdigest()
    sums = [f"{digest}  {installer.name}"]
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
    clear_exm_dist_gamepath()
    copy_gfu()
    assert_clean_dist()
    if not args.skip_installer:
        installer = build_installer()
        print(f"完成，用时 {time.time() - started:.1f}s；安装包: {installer}")
    else:
        print(f"完成 exe，用时 {time.time() - started:.1f}s；目录: {APP_DIST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
