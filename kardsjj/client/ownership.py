"""Read a user-selected screenshot locally. Never infer missing entries from a catalog."""
from functools import cache
import io
import json
from pathlib import Path
import statistics
import subprocess
import tempfile

from .record import require
from .collection import catalog, ROOT

NAMES = ["","德国","英国","日本","苏联","美国"]


def sample(im, x, y):
    return im.getpixel((round(x),round(y)))[:3]


def fingerprint(im, left, top, width, full=True):
    # Only the illustration, well clear of the frame, title, statistics and text.
    pixels = []
    for row in range(5):
        for col in range(6):
            x, y = .15+.14*col, .255+.109*row
            if not full:
                x,y = (x-.025)/.95,(y-.025)/.95
            points = [sample(im,left+(x+i*.023)*width,top+(y+j*.023)*width)
                      for i in (-1,0,1) for j in (-1,0,1)]
            pixels.extend(sum(p[k] for p in points)//9 for k in range(3))
    return pixels


@cache
def references():
    return json.loads((ROOT/"collection-fingerprints.json").read_text("utf8"))


def nearest(pixels):
    distances = [(sum(abs(a-b) for a,b in zip(ref,pixels))/len(ref),code)
                 for code,ref in references().items()]
    return sorted(distances)[:2]


def inventory(im):
    s = im.width/2560
    hits = {}
    for cx in (370,825,1281,1737):
        def rgb(x,y):
            return sample(im,(cx+x)*s,y*s)
        def bar(y):
            return all(23<=min(pixel) and max(pixel)<=54 and max(pixel)-min(pixel)<6
                       for pixel in (rgb(x,y) for x in (-73,-65,65,73)))
        start = 0
        for y in range(460,1438):
            if bar(y):
                if not start:
                    start = y
                continue
            if not start:
                continue
            height, top = y-start, start-464
            start = 0
            if not 50<=height<=67 or top<107:
                continue
            pixels = fingerprint(im,(cx-165)*s,top*s,330*s)
            (score,k),(runner,_) = nearest(pixels)
            if score>31 or score>runner*.78:
                continue
            # Confirm gold by the paper color, independent of the illustration.
            paper = [rgb(x,top+439) for x in range(-135,136,15)]
            saturation = statistics.median(r-b for r,g,b in paper)
            if 68<saturation<91:
                continue
            gold = int(saturation>=91)
            limit = catalog()["cards"][k]["limit"]
            slots = {4:[-41,-14,13,40],3:[-28,0,28],2:[-20,20],1:[0]}[limit]
            marks = []
            for x in slots:
                light = [min(rgb(x+dx,top+497+dy)) for dx in (-3,0,3) for dy in (-7,-4,4,7)]
                marks.append(statistics.median(light))
            if any(58<v<77 for v in marks):
                continue
            filled = [v>=77 for v in marks]
            if filled!=sorted(filled,reverse=True):
                continue
            hits.setdefault(k,[None,None])[gold] = sum(filled)
    require(hits,"没读到可信的持有标记，请选用原版四列收藏页的完整截图")
    return {"cards":hits}


def emotes(payload,im):
    # Do not retain the photo, user name, balances or OCR output in the notebook.
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"source.png"
        path.write_bytes(payload)
        cmd = ["powershell.exe","-NoProfile","-NonInteractive","-File",
               str(ROOT/"recognize-emotes.ps1"),str(path)]
        try:
            result = subprocess.run(cmd,capture_output=True,check=True,timeout=20)
            words = json.loads(result.stdout)
        except (OSError,subprocess.SubprocessError,ValueError):
            raise ValueError("请检查 Windows 简体中文文字识别组件") from None

    def line(left,right,center,lang=0):
        return "".join(w["t"] for w in sorted(words,key=lambda w:w["x"])
                       if w["l"]==lang and left<w["x"]<right and abs(w["y"]-center)<.026).replace(" ","")
    title = line(.84,1,.25)
    require(title.endswith("卡组") and title[:-2] in NAMES[1:],"未核实表情所属的主国，请提供完整表情页")
    nation = NAMES.index(title[:-2])
    slots = [""]*8
    for i,choices in enumerate(catalog()["phrases"]):
        left,cy = .09+.29*(i%2),.301+.15555*(i//2)
        for lang in (0,1600,1920):
            value = line(left,left+.246,cy,lang)
            if value in choices:
                slots[i] = value
                break
    require(any(slots),"未识别到可信的表情台词")
    return {"nation":nation,"slots":slots}


def recognize(payload,kind):
    try:
        from PIL import Image
    except ImportError:
        raise ValueError("当前 Python 环境缺少 Pillow，无法核实截图") from None
    require(kind in ("cards","emotes") and payload.startswith(b"\x89PNG\r\n\x1a\n"),"请选择 PNG 原图")
    try:
        with Image.open(io.BytesIO(payload)) as im:
            require(1280<=im.width<=3840 and abs(im.height*16-im.width*9)<18 and im.mode in ("RGB","RGBA"),
                    "需要 16∶9 全屏 PNG 截图，支持 720p 至 4K")
            return inventory(im) if kind=="cards" else emotes(payload,im)
    except (OSError,Image.DecompressionBombError):
        raise ValueError("无法读取此 PNG") from None
