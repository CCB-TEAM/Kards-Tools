# 原生查询和事件条件的离线复核

接口为 `kards_rules.operand_sources.inspect_operands(inventory_result=data)`。项目根目录下运行
`python -X utf8 -B tests/kards_rules/test_operand_sources.py` 即可回归。
`run_trials=False` 只检查当前明文记录与五折留出结果。
`include_programs=True` 在返回值中附加候选指令，仅供本机临时分析。

## 限制

- 没有旧符号的卡与指令变更卡都不参与训练。单张卡所有入口一起留出。
- `validation.families` 将旧单一候选、排序排除、新实参组合假设和继承字段证据分开统计。旧单一候选和实参组合都存在反例。所有额外假设保留黄色，不直接绑定。
- `validation.operations` 比较单条操作的接收对象、参数、输出与目标位置。`complete_entries` 只计从完整入口到返回的比较。两项分母不同。
- `cards` 与 `changed_cards` 仅收录可隔离试验的完整入口。事件由测试器直接调用，没有验证正常调度和出牌合法性。旗标、效果来源、持有方和第几个输入对象都由测试局面明确指定。
- `original_cases` 使用原独立内核的函数语义。`alternate_cases` 只在临时进程内对显式对象的 `GetOppositeSide` 做对照。两者都不能代表官服结论。

## 当前构建的歧义

同回合比较的两种运算会改变结算。每组两个候选程序仅比较符号不同，`winner` 始终为空。
在真实时间顺序约束下，当前回合不会早于出场回合，因此两条“大于等于”假设的否分支保留为未测。

伤害调用的布尔返回值在原内核没有写入。仅当整个入口没有读取该结果时，才允许把其余效果列为离线观测。
`unfilled_damage_outputs` 独立保留此数字。代码不会补写布尔值，也不会把空值当成假。
