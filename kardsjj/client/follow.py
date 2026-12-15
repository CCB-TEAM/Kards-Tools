"""Read one explicitly selected JSON record, never scan accounts or processes."""
import json
from pathlib import Path

from .record import digest, dump, normalize, require
from .library import encoded

class Follow:
    def __init__(self,library,path):
        self.file=Path(path).resolve(strict=True)
        require(self.file.suffix.lower()==".json" and self.file.is_file(),"只能跟随本地对局 JSON 文件")
        self.library=library
        self.warning=""
        self.signature=None
        pack=self.read()
        self.initial=digest(pack["initial"])
        fingerprint=digest([str(self.file),self.initial])
        with library.lock,library.db:
            db=library.db
            db.execute("CREATE TABLE IF NOT EXISTS bindings(fingerprint TEXT PRIMARY KEY,game TEXT)")
            row=db.execute("SELECT game FROM bindings WHERE fingerprint=?",(fingerprint,)).fetchone()
            if row:
                self.game=row[0]
                library.select(self.game)
            else:
                base=dict(pack,events=[])
                base.pop("issue",None)
                self.game=library.create(base,"follow")
                db.execute("INSERT INTO bindings VALUES(?,?)",(fingerprint,self.game))
            self.merge(pack)

    def read(self):
        with self.file.open("rb") as fp:
            raw=fp.read(32*1024*1024+1)
        require(len(raw)<=32*1024*1024,"跟随文件超过 32 MB")
        data=json.loads(raw.decode("utf-8-sig"))
        return normalize(data)

    def merge(self,p):
        db=self.library.db
        current=db.execute("SELECT cursor,data FROM games WHERE id=?",(self.game,)).fetchone()
        import zlib
        n=current[0]
        prior=json.loads(zlib.decompress(current[1]))
        old=prior["events"]
        new=p["events"]
        count=min(len(old),len(new))
        problem=p.get("issue")
        if digest(p["initial"])!=self.initial or (p["source"],p["build"])!=(prior["source"],prior["build"]):
            self.warning="开局或数据版本发生变化。请另开新局，原记录已保留。"
            return
        if dump(old[:count])!=dump(new[:count]):
            first=next(i+1 for i in range(count) if dump(old[i])!=dump(new[i]))
            self.warning=f"第 {first} 步与已有记录冲突，已停止追加"
            return
        if len(new)<len(old):
            self.warning=f"第 {len(new)+1} 步后记录不完整，保留已存部分"
            return
        self.warning=f"第 {problem['index']} 步校验失败，等待来源修正" if problem else ""
        if len(new)>len(old):
            if n==len(old):
                n=len(new)
            clean=dict(prior,events=new)
            db.execute("""UPDATE games SET cursor=?,steps=?,rev=rev+1,data=?,
                          updated=datetime('now','localtime') WHERE id=?""",(n,len(new),encoded(clean),self.game))

    def poll(self):
        with self.library.lock,self.library.db:
            try:
                stat=self.file.stat()
                stamp=(stat.st_mtime_ns,stat.st_size,stat.st_ino)
                if self.signature!=stamp:
                    self.merge(self.read())
                    self.signature=stamp
            except (ValueError,KeyError,TypeError,AttributeError,RecursionError,OSError):
                self.signature=None
                self.warning="文件写入中、格式有误或暂不可读，已保留上一局面"
        return self.warning
