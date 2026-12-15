# 调用接收者核对

用同一张牌改变目标、阵营或编号，检查旧离线内核到底读取哪一张牌。原始客户端指令只在内存中解析。临时副本执行已筛过的只读语句，保留所属函数、输出槽和相邻判断。完整卡牌的触发和结算需要另做验证。

```python
from kards_rules import receiver_evidence as re

out = re.run(cards, helpers=helpers, manifest=manifest, home=home, index=index, seed=seed)
positions = re.sites_for(out, row, "OnOtherCardDestroyed")
status = re.path_status(out, row, trial)
hit = re.touches(out, row, trial)
```

传入同一批次的完整报告卡表、共享库记录、Steam 清单、独立 KLink 根目录和旧符号索引。可省略 index，由模块读取已核验的本机索引。默认只返回汇总、受影响卡牌及隔离清单。需要回看每次调用的字段来源和语句指纹时，向 run 传入 details=True。

## 证据口径

- 原指令的对象作用域、调用长度、参数位置和声明类型可静态核对。函数名来自旧符号匹配，仍属推断。局部变量存在写入者不保证该次执行已经写入。
- offline_pair 表示语句在合成局面中重复执行，调用实参、返回值、实际读取的对象与输出槽均符合离线内核契约。相同形态按去掉位置后的语句去重。只确认语句形态，不扩展到整张卡。
- receiver_conflict 表示旧内核按出牌者取对方，与显式接收者所属方的反方产生不同结果。两种均在离线内核中测得。客户端原生函数体未确认，保留两种解释。
- 空对象会回落到出牌者，查不到编号时单输出可能保留旧值。warnings 仅表明构造负例时出现了该现象，不能据此断言具体对局已经触发。未编译的双目标控制权候选仅计 structural_only。

## 本机构建 27198077 的函数级隔离

| 卡牌编号 | 入口和地址 | GetOppositeSide 调用地址 | 后继操作 |
| --- | --- | ---: | --- |
| card_event_engage_range | CanPlayFromHand 0 | 69 | EqualEqual_ByteByte 110 |
| card_event_special_attack | OnOtherCardDestroyed 665 | 738 | GetLocationCardBySide 779 |
| card_event_yamato | OnOtherCardDestroyed 1268 | 1341 | GetLocationCardBySide 1382 |
| card_unit_kokuras_sword | OnOtherCardDestroyed 1451 | 1451 | IsSideActive 1492 |

path_status 返回 hit 表示有执行证据，skipped 表示分支已跳过，outside 表示独立入口，unknown 表示缺少完整轨迹或身份不符。touches 只对 hit 返回真。不得把 unknown 解释成已确认安全。以 card_event_special_attack 为例，普通出牌入口 546 为 outside，未准备的销毁事件跳过 738，出牌后再触发销毁的记录命中 738。命中只表示经过该调用，双方阵营相同时结果可能相同。

在项目根目录验证。

```powershell
python -X utf8 -B -m unittest discover -s tests/kards_rules -p test_receiver_evidence.py -v
```
