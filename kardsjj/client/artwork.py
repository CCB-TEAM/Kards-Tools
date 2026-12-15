"""Optional local graphics. Only these fixed slots are reachable from the viewer."""
from pathlib import Path
from .table_art_files import SOURCES

FOLDER = Path(__file__).resolve().parents[1] / "assets" / "tracker-ui"
SLOTS = {
    "board": "战场桌面",
    "back": "卡背", "back-my": "卡背-己方", "back-enemy": "卡背-对方",
    "hq-uk": "总部-英国", "hq-de": "总部-德国", "hq-us": "总部-美国",
    "hq-jp": "总部-日本", "hq-su": "总部-苏联", "hq-fr": "总部-法国",
    "fury": "奋战", "guard": "警戒", "pinned": "被压制",
    "passive": "被动效果", "trigger": "触发效果", "smokescreen": "烟幕", "ambush": "伏击",
    "shock": "冲击", "mobilize": "动员", "pincer": "钳击",
    "heavyarmor1": "重甲1", "heavyarmor2": "重甲2",
    "heavyarmor3": "重甲3", "destroyed": "摧毁",
}
for slot in SOURCES:
    SLOTS.setdefault(slot, slot)
FORMATS = {".png":"image/png", ".webp":"image/webp", ".avif":"image/avif",
           ".jpg":"image/jpeg", ".jpeg":"image/jpeg"}


def available(folder):
    """Neither URL parameters nor match data are used as filesystem paths."""
    try:
        if folder.is_symlink() or folder.resolve() != folder.absolute():
            return {}
        files = {p.name.lower():p for p in folder.iterdir()
                 if p.suffix.lower() in FORMATS and not p.is_symlink() and p.is_file()}
    except OSError:
        return {}
    result = {}
    for slot, label in SLOTS.items():
        for name in (label, slot):
            hit = next((files[name+ext] for ext in FORMATS if name+ext in files), None)
            if hit is not None:
                result[slot] = hit
                break
    return result


def import_pngs(source, folder=FOLDER):
    """Install the selected loose PNG files, preserving all existing overrides."""
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink() or folder.resolve() != folder.absolute():
        raise ValueError("素材目标目录不能是链接")
    root = source.resolve(strict=True)
    installed, existing, missing = [], [], []
    overrides = available(folder)
    for slot, relative in SOURCES.items():
        path = root / relative
        if slot in overrides:
            existing.append(slot)
            continue
        if not path.is_file() or not path.resolve().is_relative_to(root):
            missing.append(slot)
            continue
        data = path.read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            missing.append(slot)
            continue
        with (folder / (slot + ".png")).open("xb") as stream:
            stream.write(data)
        installed.append(slot)
    return installed, existing, missing


if __name__ == "__main__":
    import argparse
    args = argparse.ArgumentParser(description="从已导出的图片目录补齐本机素材")
    args.add_argument("source", type=Path)
    new, kept, absent = import_pngs(args.parse_args().source)
    print(f"新增 {len(new)}　保留 {len(kept)}　缺少 {len(absent)}", *absent)
