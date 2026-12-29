#!/usr/bin/env python3
"""片炉 PianForge · 一键启动器（仅依赖 Python 标准库）。

功能：
  1. 检查 Python、Python 包、FFmpeg/ffprobe 与本地模型权重；
  2. 缺什么装什么（pip / FFmpeg 静态包 / 模型权重，均校验后才标记就绪）；
  3. 启动本地 Web 服务并打开浏览器。

示例：
  python scripts/bootstrap.py                 # 检查 + 自动安装 + 启动 + 打开浏览器
  python scripts/bootstrap.py --check         # 只体检，不安装不启动
  python scripts/bootstrap.py --install-only  # 只安装，不启动
  python scripts/bootstrap.py --no-models     # 暂不下载模型，先启动界面
  python scripts/bootstrap.py --no-browser --port 8765
  python scripts/bootstrap.py --index-url https://pypi.tuna.tsinghua.edu.cn/simple
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    import pianforge_env as penv
except Exception as exc:  # pragma: no cover - 仅当仓库文件缺失
    print(f"[FAIL] 无法导入 pianforge_env.py（请确认在完整的仓库目录中运行）：{exc}")
    raise SystemExit(2)


def log(line: str) -> None:
    print(line, flush=True)


def _missing(report: dict, kind: str) -> list[dict]:
    return [it for it in report["items"] if it["kind"] == kind and not it["ok"]]


def install_missing(report: dict, include_models: bool = True, index_url: str | None = None) -> bool:
    """Install every missing item that can be installed automatically."""
    ok_all = True
    missing_pkgs = _missing(report, "package")
    if missing_pkgs:
        log(f"\n[1/3] 安装 {len(missing_pkgs)} 个缺失的 Python 组件…")
        specs = penv.package_specs([it["key"] for it in missing_pkgs])
        if not penv.run_pip_install(specs, log=log, index_url=index_url):
            ok_all = False
        else:
            # A single pip run can install a package without its import name resolving
            # until caches are refreshed; the fresh report below is the source of truth.
            log("[ok] Python 组件安装命令执行完成")

    missing_tools = _missing(report, "tool")
    if missing_tools:
        log("\n[2/3] 安装缺失的媒体工具（FFmpeg / ffprobe）…")
        if os.name == "nt":
            if not penv.install_ffmpeg(log=log):
                ok_all = False
        else:
            log("[i] Linux/macOS 请用系统包管理器安装 FFmpeg（例如 sudo apt install ffmpeg / brew install ffmpeg），")
            log("    安装后确保 ffmpeg 与 ffprobe 都在 PATH 中，再重新运行本脚本。")
            ok_all = False

    if include_models:
        missing_models = _missing(report, "model")
        if missing_models:
            log(f"\n[3/3] 下载 {len(missing_models)} 个缺失的本地模型（只存本机 models/，不上传视频）…")
            if not penv.install_models([it["key"] for it in missing_models], log=log):
                ok_all = False
    elif _missing(report, "model"):
        log("\n[i] 按 --no-models 跳过本地模型下载；模板准备与换背景会受限。")
    return ok_all


def _health(port: int, timeout: float = 1.5) -> dict | None:
    url = f"http://127.0.0.1:{port}/api/health"
    try:
        # 本机探测不走系统 HTTP 代理（有些代理环境会让 127.0.0.1 请求失败）。
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        headers = {}
        if os.environ.get("PIANFORGE_DESKTOP") == "1" and os.environ.get("PIANFORGE_DESKTOP_TOKEN"):
            headers["X-PianForge-Desktop"] = os.environ["PIANFORGE_DESKTOP_TOKEN"]
        request = urllib.request.Request(url, headers=headers)
        with opener.open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except Exception:
        return None


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="片炉 PianForge 一键启动器：检查/自动安装运行组件并启动本地 Web 界面。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--check", action="store_true", help="只检查运行环境并打印报告，不安装也不启动")
    parser.add_argument("--install-only", "--no-launch", dest="install_only", action="store_true", help="安装缺失组件后退出，不启动服务")
    parser.add_argument("--no-install", action="store_true", help="不自动安装；缺必需组件则退出")
    parser.add_argument("--no-models", action="store_true", help="不下载本地 AI 模型（启动后相关能力受限）")
    parser.add_argument("--no-browser", action="store_true", help="启动服务后不自动打开浏览器")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PIANFORGE_PORT", "8765")), help="本地端口（默认 8765）")
    parser.add_argument("--index-url", default=None, help="pip 镜像地址（也可用环境变量 PIANFORGE_PIP_INDEX_URL）")
    args = parser.parse_args(argv)

    port = args.port
    if not (1 <= port <= 65535):
        log(f"[FAIL] 端口无效：{port}")
        return 2
    if args.index_url:
        os.environ["PIANFORGE_PIP_INDEX_URL"] = args.index_url
    index_url = args.index_url or os.environ.get("PIANFORGE_PIP_INDEX_URL")

    if sys.version_info < penv.MIN_PYTHON:
        log(f"[FAIL] 当前 Python {sys.version.split()[0]} 过旧；片炉需要 Python {penv.MIN_PYTHON_TEXT} 或更高版本（推荐 3.12）。")
        log("  - Windows：安装 Python 3.12 后运行 `py -3.12 scripts/bootstrap.py`，或安装 `uv` 后运行 `uv python install 3.12`。")
        return 2

    log("片炉 PianForge · 本地运行环境")
    report = penv.environment_report()
    if args.check:
        log(penv.format_report(report))
        if report["ready"]:
            log("\n全部组件就绪，可运行 `python scripts/bootstrap.py` 启动。")
            return 0
        log("\n存在未就绪组件；运行 `python scripts/bootstrap.py` 可自动安装（或查看上方不可自动安装项）。")
        return 1 if not report["launch_ready"] else 0

    if report["ready"]:
        log("全部组件已就绪。")
    elif args.no_install:
        if not report["launch_ready"]:
            log(penv.format_report(report))
            log("\n[FAIL] 必需组件未就绪；请去掉 --no-install 后重新运行以自动安装。")
            return 1
        log("[warn] 部分可选组件未就绪；按 --no-install 继续启动。")
    else:
        log("发现缺失组件，开始自动安装…")
        install_missing(report, include_models=not args.no_models, index_url=index_url)
        report = penv.environment_report()
        log("\n" + penv.format_report(report))
        if not report["launch_ready"]:
            log("\n[FAIL] 必需组件仍缺失，无法启动。请按上方提示处理后重试。")
            log("  提示：也可手动执行 `python -m pip install -r requirements.txt`，再运行本脚本。")
            return 1
        if not report["ready"]:
            if args.no_models:
                log("\n[ok] 启动所需组件已就绪（本地模型未下载；可稍后在界面「运行组件」中一键安装）。")
            else:
                log("\n[warn] 启动所需组件已就绪，但部分 AI 组件未就绪；界面仍可使用，相关功能会提示。")

    if args.install_only:
        partial_ok = (args.no_install or args.no_models) and report["launch_ready"]
        return 0 if (report["ready"] or partial_ok) else 1

    base_url = f"http://127.0.0.1:{port}"
    if _port_open(port):
        health = _health(port)
        if health and "PianForge" in str(health.get("name", "")):
            log(f"\n片炉已在运行：{base_url}")
            if not args.no_browser and not no_browser_env():
                webbrowser.open(base_url)
            return 0
        log(f"\n[FAIL] 端口 {port} 已被其他程序占用。请关闭占用程序，或用 `--port 8766` 换一个端口。")
        return 1

    log(f"\n正在启动片炉本地服务：{base_url}")
    env = os.environ.copy()
    env["PIANFORGE_PORT"] = str(port)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    server_script = ROOT / "server.py"
    child = subprocess.Popen([sys.executable, str(server_script)], cwd=str(ROOT), env=env)
    try:
        deadline = time.time() + 120
        ready = False
        while time.time() < deadline:
            if child.poll() is not None:
                log(f"[FAIL] 本地服务提前退出（退出码 {child.returncode}）。请查看上方错误输出。")
                return 1
            health = _health(port, timeout=1.0)
            if health and "PianForge" in str(health.get("name", "")):
                ready = True
                break
            time.sleep(0.5)
        if not ready:
            log("[FAIL] 等待本地服务启动超时（120 秒）。请检查端口占用或上方日志。")
            child.terminate()
            try:
                child.wait(timeout=8)
            except Exception:
                child.kill()
            return 1
        log(f"[ok] 片炉已启动：{base_url}")
        log("  · 在打开的浏览器页面左侧点击「运行组件」可随时复检、补装缺失项。")
        log("  · 保持本窗口开启；按 Ctrl+C 可停止本地服务。")
        if not args.no_browser and not no_browser_env():
            try:
                webbrowser.open(base_url)
            except Exception as exc:
                log(f"[warn] 无法自动打开浏览器（{exc}）；请手动访问 {base_url}")
        try:
            return child.wait()
        except KeyboardInterrupt:
            log("\n正在停止片炉…")
            child.terminate()
            try:
                child.wait(timeout=10)
            except Exception:
                child.kill()
            return 0
    except KeyboardInterrupt:
        child.terminate()
        try:
            child.wait(timeout=10)
        except Exception:
            child.kill()
        return 0


def no_browser_env() -> bool:
    return os.environ.get("PIANFORGE_NO_BROWSER", "").strip().lower() in ("1", "true", "yes")


if __name__ == "__main__":
    raise SystemExit(main())
