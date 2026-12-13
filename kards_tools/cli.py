from __future__ import annotations

import argparse
from hashlib import sha256
import os
import socket
import threading
import webbrowser

import uvicorn

from . import __version__
from .app import PROJECT_ROOT, WEB_DIST_DIR, app
from .vault import get_data_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="KARDS 本地多账号管理工具")
    parser.add_argument("--port", type=int, default=3939, help="本地监听端口 (默认: 3939)")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args()
    host = "127.0.0.1"
    index = WEB_DIST_DIR / "index.html"
    if not index.is_file() or "KARDS Tools 2.0" not in index.read_text(encoding="utf-8"):
        raise SystemExit(f"前端构建缺失或版本不匹配，请重新构建或解压完整的 2.0 发布包：{index}")
    build = sha256(index.read_bytes()).hexdigest()[:10]
    print(f"[KARDS Tools v{__version__}] 程序目录：{PROJECT_ROOT}", flush=True)
    print(f"[KARDS Tools] 账号库目录：{get_data_dir()}", flush=True)

    class LocalServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                url = f"http://{host}:{args.port}/?v={__version__}-{build}"
                print(f"[KARDS Tools] 控制台已就绪：{url}", flush=True)
                if not args.no_browser and os.getenv("KARDS_TOOLS_NO_BROWSER") != "1":
                    threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

    # Bind before FastAPI starts the scheduler or opens the browser.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, args.port))
        except OSError as exc:
            raise SystemExit(
                f"无法监听 {host}:{args.port}，请检查是否已有旧服务或其他程序占用端口。"
                f"本次未启动控制台。{exc}"
            ) from exc
        LocalServer(uvicorn.Config(app, host=host, port=args.port, log_level="info")).run(sockets=[sock])


if __name__ == "__main__":
    main()
