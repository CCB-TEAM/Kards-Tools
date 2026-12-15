"""Loopback tracker. Kards-Tools is invoked only from explicit console actions."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import sys
import threading
import webbrowser

from .samples import ROOT, UI
from .library import Library
from .record import dump
from .follow import Follow
from . import admin, artwork, collection

DIST = ROOT / "dist"

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,data,mime="application/json",status=200):
        if isinstance(data,(dict,list)):
            data=dump(data).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        extra="; img-src 'self' data: blob: https:" if self.path.startswith("/console/") else ""
        self.send_header("Content-Security-Policy","default-src 'self'; object-src 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; base-uri 'none'"+extra)
        self.send_header("X-Content-Type-Options","nosniff")
        cached=mime.startswith("image") and not self.path.startswith("/table-art/")
        self.send_header("Cache-Control","private, max-age=86400" if cached else "no-store")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        return self.headers.get("Host")==self.server.host and self.headers.get("Sec-Fetch-Site","none") in ("same-origin","none")

    def do_GET(self):
        if not self.allowed():
            return self.send_error(403)
        path=self.path.partition("?")[0]
        if path=="/console/":
            file=admin.DIST/"index.html"
            if not file.is_file():
                return self.send_error(503,"Run python -m client.admin.build")
            pair=self.server.library.paired
            mode=b"demo" if self.server.library.preview else b"external" if getattr(pair,"readonly",False) else b"paired" if pair else b"service"
            html=file.read_bytes().replace(b"__SESSION_KEY__",self.server.token.encode()).replace(b"__BACKEND__",mode)
            return self.reply(html,"text/html; charset=utf-8")
        if re.fullmatch(r"/console/assets/[A-Za-z0-9_.-]+\.(js|css)",path):
            f=admin.DIST/path.removeprefix("/console/")
            if not f.is_file():
                return self.send_error(404)
            return self.reply(f.read_bytes(),"text/javascript" if f.suffix==".js" else "text/css")
        if path=="/icon.svg":
            return self.reply(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="5" fill="#15232b"/><path d="M5 5h4v22H5zm7 0h5v8l6-8h5l-8 11 8 11h-6l-5-8v8h-5z" fill="#ebc17e"/></svg>',"image/svg+xml")
        if path=="/":
            html=(DIST/"tracker.html").read_bytes().replace(b"__SESSION_KEY__",self.server.token.encode())
            slots=artwork.available(self.server.art_folder)
            html=html.replace(b"__TABLE_ART__",",".join(slots).encode("ascii"))
            return self.reply(html,"text/html; charset=utf-8")
        if path.startswith("/table-art/"):
            slot=path.removeprefix("/table-art/")
            f=artwork.available(self.server.art_folder).get(slot)
            if not f:
                return self.send_error(404)
            try:
                data=f.read_bytes()
            except OSError:
                return self.send_error(404)
            return self.reply(data,artwork.FORMATS[f.suffix.lower()])
        if re.fullmatch(r"/assets/(map|wood)-[A-Za-z0-9_-]+\.svg",path):
            f=DIST/path[1:]
            mime="image/svg+xml"
        elif re.fullmatch(r"/assets/[A-Za-z0-9_.-]+\.(js|css)",path):
            f=DIST/path[1:]
            mime="text/javascript" if path.endswith(".js") else "text/css"
        elif re.fullmatch(r"/collection-art/[A-Za-z0-9_-]+\.png",path):
            f=collection.ART/path.rsplit("/",1)[1]
            mime="image/png"
        elif re.fullmatch(r"/cards/[A-Za-z0-9_.-]+\.avif",path):
            f=UI/"public"/path[1:]
            mime="image/avif"
            if not f.is_file() and re.fullmatch(r"[A-Za-z0-9_-]+",f.stem):
                # Recent expansions can have only the local collection artwork.
                f=collection.ART/("art-"+f.stem+".png")
                mime="image/png"
        elif re.fullmatch(r"/samples/[\w-]+\.kardsreplay",path):
            f=UI/"public"/path[1:]
            mime="application/json"
        else:
            return self.send_error(404)
        if f.is_file():
            return self.reply(f.read_bytes(),mime)
        self.send_error(404)

    def do_POST(self):
        if not (self.path=="/record" and self.allowed() and
                self.headers.get("Origin","http://"+self.server.host)=="http://"+self.server.host and
                self.headers.get("X-Tracker")==self.server.token):
            return self.send_error(403)
        try:
            size=int(self.headers.get("Content-Length","0"))
            if size<1 or size>32*1024*1024:
                raise ValueError("请选择 32 MB 以内的记录")
            req=json.loads(self.rfile.read(size))
            if not isinstance(req,dict):
                raise ValueError("请求无效")
            source=self.server.source
            if req.get("op")=="poll" and source:
                source.poll()
                req={"op":"read"}
            result=self.server.library.request(req)
            if "rev" in result and source and result.get("id")==source.game:
                result["live"]={"warning":source.warning}
            self.reply(result)
        except (ConnectionError,TimeoutError):
            pass
        except (ValueError,TypeError,KeyError,IndexError,AttributeError,RecursionError) as exc:
            msg=str(exc) if isinstance(exc,ValueError) else "数据结构有误，请检查所选文件"
            self.reply({"error":msg[:250]},status=400)

def serve(folder,port=0,follow=None,*,art_folder=artwork.FOLDER):
    server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    server.host="127.0.0.1:"+str(server.server_port)
    server.token=secrets.token_hex(24)
    server.art_folder=art_folder
    server.library=Library(folder,first="table")
    server.source=Follow(server.library,follow) if follow else None
    return server

def main():
    args=argparse.ArgumentParser(description="KardsTool local match viewer")
    args.add_argument("--no-browser",action="store_true")
    args.add_argument("--watch",action="store_true",help="在新版战场打开只读观战")
    args.add_argument("--port",type=int,default=0)
    args.add_argument("--follow",help="只读跟随指定的结构化对局 JSON")
    args.add_argument("--pick",action="store_true")
    args.add_argument("--data",default=ROOT.parent/"data/tracker")
    a=args.parse_args()
    if not (DIST/"tracker.html").is_file():
        sys.exit("尚未构建前端，请查看 client/README.md")
    if a.pick:
        from tkinter import Tk,filedialog
        root=Tk()
        root.withdraw()
        a.follow=filedialog.askopenfilename(title="选择要持续读取的获准对局记录",filetypes=[("结构化对局记录","*.json")])
        root.destroy()
        if not a.follow:
            return
    with serve(a.data,a.port,a.follow) as server:
        url="http://"+server.host+"/"+("#watch" if a.watch else "")
        print("KardsTool 本机记牌器  "+url+"\n记录自动保存在本机。关闭这个窗口可停止服务。",flush=True)
        if not a.no_browser:
            threading.Timer(.25,webbrowser.open,args=(url,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.library.close()

if __name__=="__main__":
    main()
