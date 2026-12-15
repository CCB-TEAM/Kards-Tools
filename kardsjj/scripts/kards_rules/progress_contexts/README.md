# 属性、额度与老练回调

`observe(cards, catalog, helpers, *, seed, manifest, home, targets)` 在临时 KLink 副本中执行四种底层操作，按 `declarations.entries(row)` 选取六类入口。先用 `event_checks._broadcast` 核对干预与重复，再用 `evidence.validate(sample, row)` 复核入口、变化发生时点、真实结果与对照。组级核验 `g["program_sha256"] == row["program_sha256"] and not g.get("issues")`。

- `MakeVeteran` 从同构建身份审计选出有完整升级模板的基础单位。记录升级后的旧实例及旁观者效果，比较同阵营、敌方、缺升级、目标离场和压制。
- `GainKreditSlot` 检查额度实际增减、正负标记、上下界和手牌与场上差异。即使有广播，额度被截断或根本未改变也不计入通过。
- `ChangeDefense` 观察两种事前干预和一次事后回调。事前函数可能只改变返回值，仍需另有可重复的最终差异。随机结算独立核对有序候选、实例、种子和随机数消耗。
- `ChangeAttack` 检查临时额外加攻的嵌套来源和闪击的授予、撤回。撤回前先在两组中通过相同程序真实授予，随后只对照第二次事件。

每组使用双方镜像、相同输入重复和返回值扰动。旧表只有攻击、防御数值差异时采用当前客户端与官网双方吻合的值并保留差异字段。已观察到的压制状态自身加成、满手溢出，以及只有扩展版才触发生成单位入场的路径均隔离。观察者自身依赖未核实先前升级的分支保留缺项。

通过只表示黄色局部离线证据。操作由离线内核直接发起，未验证费用来源、完整出牌链、下回合或实战一致性。运行 `python -B tests/kards_rules/test_progress_contexts.py` 可用匿名简化程序复验。真实内核测试依赖独立离线版本与 .NET。
