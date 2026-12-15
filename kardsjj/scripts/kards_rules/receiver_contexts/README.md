# 显式接收方的离线对照

这里核对一个问题。当指令写着“取该单位的对方”时，旧内核使用效果来源卡的控制方。临时副本改用这一条指令实际读到的单位当前控制方，再调用原内核的侧别函数。客户端指令位置已核对，函数名、触发订阅名和接收方语义仍依赖推断。

## 接入

在同一批次中先调用 receiver_evidence.run，保留完整报告和原始编译程序。只需要重新编译报告 isolate 字段中的程序。cards 为未裁剪的官网行列表或按编号索引的字典。

~~~python
from kards_rules import analysis, receiver_evidence, receiver_contexts

checks = receiver_evidence.run(cards, helpers=helpers, manifest=manifest,
                               home=home, index=index, seed=seed)
rows = cards if isinstance(cards, dict) else {r["id"]: r for r in cards}
programs = {
    n: analysis.recompile(dict(rows[n], steam_build=checks["build"]), manifest,
                          index, rows[n]["program_sha256"], helpers=helpers)
    for n in checks["isolate"]
}
result = receiver_contexts.run(programs, rows, checks, home=home, seed=seed)
~~~

读取 result["results"][编号]["cases"]。每组保留受试方、目标、是否易主、原有和候选的读取序列、出牌、费用、伤害、双方总部、资源上限、状态和轨迹指纹。unavailable 表示输入、执行或对照未过门槛，不继承旧结果。模块不会改写内核或评级。

## 27198077 的复验

全池在 1,745 张官网卡中定位到 4 条指令。每组两侧镜像，在两个独立进程重复，合计 56 对。12 对实际结算改变，10 对仅目标或可用性查询改变，8 对条件分支改变。14 对跳过显式调用，12 对虽然经过但侧别相同。后两类要求完整观察值一致。

| 位置 | 结果 | 仍待核对 |
|---|---|---|
| Engage Range · CanPlayFromHand @69 | 选择对面普通单位或总部后支付 2 费并造成 2 点伤害。己方、空目标、手牌和费用不足均拒绝 | CanPlay 只扫描是否存在合法目标。失败保留最后的 targetOverride。另核 CanTarget 和实际目标，未试回牌库转换 |
| Special Attack · OnOtherCardDestroyed @738 | 真实出牌支付 3 费并标记己方场上单位。内核转移控制后摧毁同一实例，1 点伤害的总部随当前控制者翻转。获得资源槽的仍是该单位当前控制者 | 未出牌、未标记、普通出牌均跳过该指令 |
| Yamato · OnOtherCardDestroyed @1341 | 真实出牌支付 10 费。己方场上、手牌、牌库中的日方普通单位获标记，异国和敌方未获标记。易主后 2 点伤害的总部翻转 | 未试多重同名来源和隐蔽单位 |
| Kokura’s Sword · OnOtherCardDestroyed @1451 | 轮到哪方行动影响下一步标记检查和支援阵线满员判断。自身被摧毁走隐式调用 @15，保持原行为 | 满员样本的标记由夹具预设。空位下静态候选、随机抽取与后续召唤未测试 |

同一原始指令、当前属性和已存在的分派返回点用于两臂。38 对命令牌另禁用伤害输出补充重跑，逐项检查原生空返回是否会影响结算。只容许该返回值、输出槽和观测记录有差别。逐阶段核对双方所有在场和非在场实例的已采集字段、事件进出、读写、费用、资源上限和随机数消耗。切换行动方是直接设置局面，未经过完整回合。所有伤害均为非致死。以上是离线局面证据，完整卡和官服验证均计 0。

回归使用自行构造的匿名指令。项目根目录运行以下命令。

~~~powershell
python -X utf8 -B -m unittest discover -s tests/kards_rules -p "test_receiver*.py" -v
~~~
