"""Run the paired tracker and the existing management console in the same process."""
import argparse
from contextlib import closing
import http.client
import os
from pathlib import Path
import re
import socket
import sys
from threading import Thread
import webbrowser

from ..__main__ import serve
from ..admin import DIST as ADMIN,local
from ..admin.migration import Imports
from . import hub
from .build import ENGINE, OUT, ROOT


class Pair:
    def __init__(self,manager,port=None):
        self.manager=manager
        self.port=port
        self.imports=Imports()

    def fetch(self,endpoint):
        if endpoint=="dashboard":
            return self.manager.get_afk_dashboard()
        prefix,account,kind=endpoint.split("/")
        if prefix!="accounts" or kind!="battle":
            raise ValueError("未知观战操作")
        return self.manager.get_battle_view(account) or {}

    def lookup(self,*args):
        return hub.lookup(*args)

    def command(self,args):
        return hub.command(args)

    def replay(self,key):
        from .history import read_replay
        return read_replay(self.manager.get_data_dir(),self.fetch("dashboard")["matches"],key)


class External:
    """The old process owns its match loop, so this view never grants manual actions."""
    readonly=True

    def __init__(self,port):
        self.port=port

    def fetch(self,endpoint):
        if endpoint!="dashboard" and not re.fullmatch(r"accounts/[a-zA-Z0-9_-]{1,100}/battle",endpoint):
            raise ValueError("观战路径无效")
        return local(self.port,"GET","/api/afk/"+endpoint,None)

    def lookup(self,*_):
        return None

    def command(self,_):
        raise ValueError("已连接其他进程的对局，控制权在原战场")


def existing(args):
    port=args.console_port
    msg=f"端口 {port} 已占用，未识别到可复用的 2.0 后台。"
    try:
        version=local(port,"GET","/api/version",None)
        if not isinstance(version,dict) or version.get("version")!="2.0.0":
            raise SystemExit(msg)
        with closing(http.client.HTTPConnection("127.0.0.1",port,timeout=3)) as connection:
            connection.request("GET","/")
            response=connection.getresponse()
            location=response.getheader("Location","")
            if response.status==302 and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}/console/\?source=paired",location):
                url=location.split("?")[0] if args.admin else location.split("/console/")[0]+"/#watch"
                print("已打开的接管版",url,flush=True)
                if not args.no_browser:
                    webbrowser.open(url)
                return
            if response.status!=200 or not args.admin:
                raise SystemExit("已有接管服务，原战场仍在运行。请用统一后台入口。")
    except (ValueError,OSError,http.client.HTTPException):
        raise SystemExit(msg) from None
    with serve(args.data,args.port) as server:
        server.library.paired=External(port)
        url="http://"+server.host+"/console/"
        print("统一后台",url,"· 已连接旧进程，手动接管请使用原战场。",flush=True)
        try:
            if not args.no_browser:
                webbrowser.open(url)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.library.close()


def load_manager():
    if not ENGINE.is_file() or not (OUT/"kards_tools/afk_match.py").is_file():
        raise SystemExit("尚未构建接管版，请运行 python -m client.control.build")
    os.environ["KARDS_AFK_ENGINE"]=str(ENGINE)
    os.environ.setdefault("KARDS_TOOLS_DATA_DIR",str(Path(os.environ["LOCALAPPDATA"])/"KardsJJ/tools-v2"))
    sys.path.insert(0,str(OUT))
    from kards_tools import afk_manager
    if Path(afk_manager.__file__).resolve().parent!=OUT/"kards_tools":
        raise SystemExit("未加载配套的后台版本")
    if not hasattr(getattr(afk_manager,"sessions",None),"draw") or not (OUT/"kards_tools/data/national_levels.json").exists():
        raise SystemExit("独立后台需要重新构建，请运行 python -m client.control.build")
    return afk_manager


def main():
    parser=argparse.ArgumentParser(description="新版战场与可接管版 Kards-Tools 2.0。不会自动开局。")
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--admin",action="store_true",help="打开统一后台")
    parser.add_argument("--data",type=Path,default=ROOT/"data/tracker")
    parser.add_argument("--port",type=int,default=0,help="战场界面本机端口")
    parser.add_argument("--console-port",type=int,default=3940,help="配套控制台端口，独立于旧版 3939")
    args=parser.parse_args()
    if not (ADMIN/"index.html").is_file():
        raise SystemExit("尚未构建管理页面，请运行 python -m client.admin.build")
    import uvicorn
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1",args.console_port))
        except OSError:
            return existing(args)
        manager=load_manager()
        from kards_tools.app import app, console
        if not (console.get_data_dir()/"console.sqlite3").exists():
            console.initialize()
        with serve(args.data,args.port) as server:
            server.library.paired=Pair(manager,listener.getsockname()[1])
            url="http://"+server.host+("/console/" if args.admin else "/#watch")
            print("KardsJJ",url,"\n独立后台 http://"+server.host+"/console/?source=paired",flush=True)
            print("不会自动匹配。托管默认单局，启动前请核对卡组和对战模式。对局期间保持此窗口开启。",flush=True)
            thread=Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                if not args.no_browser:
                    webbrowser.open(url)
                # Do not run the console's scheduled tasks on starting a viewing session.
                async def console_app(scope,receive,send):
                    if scope["type"]=="http" and not scope["path"].startswith("/api/"):
                        from starlette.responses import RedirectResponse
                        redirect=RedirectResponse("http://"+server.host+"/console/?source=paired",status_code=302)
                        return await redirect(scope,receive,send)
                    return await app(scope,receive,send)
                config=uvicorn.Config(console_app,host="127.0.0.1",lifespan="off",access_log=False,log_level="warning")
                uvicorn.Server(config).run(sockets=[listener])
            finally:
                server.shutdown()
                thread.join()
                server.library.close()


if __name__=="__main__":
    main()
