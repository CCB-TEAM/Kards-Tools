"""Versioned loopback transport for the management UI. Sources never fail over."""
from contextlib import closing
from functools import cache
import http.client
import json
from pathlib import Path
import re

from ..record import require

DIST=Path(__file__).resolve().parent/"dist"

@cache
def operations():
    endpoints=json.loads((DIST/"routes.json").read_text("utf8"))
    return [(op,re.compile(re.sub(r"\{\w+\}",r"[a-zA-Z0-9_.-]+",path))) for op,path in endpoints]

def validate(args):
    source=args.get("source")
    require(source in ("service","paired"),"请选择当前后台来源")
    method,url=args.get("method"),args.get("url")
    require(isinstance(url,str) and len(url)<360 and ".." not in url,"后台路径无效")
    path,sep,query=url.partition("?")
    if sep:
        require((path=="/api/current/overview" and re.fullmatch("refresh=(true|false)",query)) or
                (path.startswith("/api/afk/logs/") and re.fullmatch("tail=[0-9]{1,6}",query)),
                "后台查询无效")
    require(any(op==method and pat.fullmatch(path) for op,pat in operations()),"当前版本不支持该操作")
    body=args.get("body")
    if body is not None:
        fields=json.loads(body) if isinstance(body,str) else None
        require(method!="GET" and isinstance(fields,dict),"请求格式无效")
        if path=="/api/settings" and fields.get("apiKey")=="":
            del fields["apiKey"]
            body=json.dumps(fields)
    return source,method,url,body

def local(port,method,url,body):
    with closing(http.client.HTTPConnection("127.0.0.1",port,timeout=8 if url=="/api/version" else 90)) as conn:
        conn.request(method,url,body.encode("utf8") if body else None,{"Content-Type":"application/json"})
        response=conn.getresponse()
        payload=response.read(24*1024*1024+1)
        require(len(payload)<=24*1024*1024,"后台响应过大")
        if not 200<=response.status<300:
            raise ValueError(f"后台未接受操作（HTTP {response.status}），请核对当前账号与操作状态")
        return json.loads(payload) if payload else {}

def dispatch(args,paired,preview=None):
    try:
        source,method,url,body=validate(args)
        if url.startswith("/api/afk/") and url.endswith(("/start","/batch-start")):
            settings=json.loads(body or "{}")
            capable=source=="paired" and (preview is not None or hasattr(getattr(getattr(paired,"manager",None),"sessions",None),"draw"))
            require(capable,"当前后台无法按所选卡组及模式匹配，请使用新版独立后台")
            require(isinstance(settings.get("jj"),dict),"请刷新页面并选择卡组和托管方式")
        if preview is not None:
            return preview.request(source,method,url,body)
        if url=="/api/vault/import":
            options=json.loads(body or "{}")
            require("jjPreview" not in options,"请从预览窗口确认导入")
            if source=="paired" and hasattr(paired,"imports"):
                paired.imports.check(options)
                options.pop("jjTicket",None)
                body=json.dumps(options)
            elif "jjTicket" in options:
                raise ValueError("当前来源不支持此迁移预览")
        port=3939 if source=="service" else getattr(paired,"port",None)
        require(port,"未启用独立后台，请使用 Start-KardsJJ-Admin.cmd")
        version=local(port,"GET","/api/version",None)
        require(isinstance(version,dict) and version.get("version")=="2.0.0","需要 Kards-Tools 2.0.0，请检查数据来源")
        result=version if url=="/api/version" else local(port,method,url,body)
        require(isinstance(result,(dict,list)),"后台没有返回可用数据")
        if url=="/api/settings" and isinstance(result,dict) and isinstance(result.get("settings"),dict):
            result["settings"]["apiKey"]=""
            result["settings"].pop("api_key",None)
        return result
    except (OSError, http.client.HTTPException, json.JSONDecodeError, UnicodeError):
        raise ValueError("当前后台未连接或响应无效。请检查来源，已提交的操作请先核对结果。") from None
