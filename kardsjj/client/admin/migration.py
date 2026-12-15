"""Preview an operator-selected portable vault inside the paired process."""
import hashlib
import json
from secrets import token_hex
from threading import Lock
import time

from ..record import require


class Imports:
    def __init__(self):
        self.lock=Lock()
        self.pending={}

    def check(self, fields, *, preview=False):
        from kards_tools import routes, models, coordination
        bundle=fields.get("bundle")
        merge=fields.get("merge",True)
        require(type(merge) is bool and isinstance(bundle,str),"迁移选项无效")
        try:
            envelope=routes.decrypt_portable_json(bundle,fields["passphrase"])
            incoming=[models.StoredAccount.model_validate(a) for a in envelope["accounts"]]
        except Exception:
            raise ValueError("迁移文件或密码无效，请重新选择") from None
        require(incoming,"空账号库不能覆盖目标")
        require(not coordination.occupied(),"独立后台仍有任务在运行，请等空闲后再迁移")
        current=routes.load_vault().accounts
        by_device={a.device_id:a for a in current}
        by_id={a.id:a.device_id for a in current}
        devices={a.device_id for a in incoming}
        require(len(devices)==len(incoming)==len({a.id for a in incoming}),"迁移包内存在重复账号，未写入")
        require(all(by_id.get(a.id,a.device_id)==a.device_id for a in incoming),
                "同一编号对应不同账号，可能关联错误的分组或任务，未写入")
        existing=[by_device[d] for d in devices if d in by_device]
        removed=[a for a in current if a.device_id not in devices] if not merge else []
        # Keep only a short-lived digest, never the passphrase, portable file or vault.
        state=sorted((a.id,a.device_id,a.updated_at,a.alias,a.note,a.tags) for a in current)
        digest=hashlib.sha256(json.dumps([bundle,merge,state]).encode()).digest()
        with self.lock:
            now=time.monotonic()
            self.pending={k:v for k,v in self.pending.items() if v[0]>now}
            if preview:
                ticket=token_hex(16)
                self.pending[ticket]=(now+300,digest)
                return dict(ticket=ticket,total=len(incoming),added=len(incoming)-len(existing),
                            updated=len(existing),removed=len(removed),hasSettings="settings" in envelope,
                            conflicts=sorted(a.alias for a in existing)[:6],
                            leaving=sorted(a.alias for a in removed)[:6])
            token=fields.get("jjTicket")
            saved=self.pending.pop(token,None) if isinstance(token,str) else None
            require(saved and saved[1]==digest,"迁移范围已变化或预览已失效，请重新预览")
        return None
