# 本回合离线分析

本模块只分析**明确标注完整规则的构造局**，只读入记录中的数字、位置和效果。没有账号、网络、游戏进程或外部内核依赖。这里的“已确认”表示在下述模型内经过独立重放，不代表官服效果已核验。普通历史记录缺少规则时可以照常记牌、复盘。

## 复现

在项目根目录用 Windows Python 3.12 运行以下命令。

```powershell
python -B -X utf8 -m unittest -v client.analysis.test_analysis
python -B -X utf8 -c "from client.samples import example; from client.analysis import solve; s=example('lethal')['initial']; print(solve(s)); print(solve(s,'public'))"
```

[突破警戒](example.json) 是可导入的 V1 构造记录。全信息下先打出“佯攻”消耗反制，随后移动“突破部队”、用“清除警戒”移除警戒单位，再攻击总部。费用从 4 降到 0，敌方总部从 7 降到 0。先清警戒会被反制，复验该分支不能斩杀。切换到不透明视角，反制内容不可见，只能在“没有隐藏反制干预”的条件下给出路线。另一份 [完整复盘样例](../fixtures/match.json) 第 23 步可确认 5 点伤害。

2026-12-13 在 Windows Python 3.12.8 运行本地测试。22 项通过，其中 180 个小局面另用所有费用组合求最大伤害，与求解器结果一致。单测也覆盖超时、状态去重、落位、双目标、随机上下界、预留反制的顺序及不同分支、未明单位、同名实例、公开视角字段隔离。测试不加载第三方代码。

## 接口与结论

- `solve(state, mode="full", *, max_nodes=20000, timeout_ms=450)` 从当前行动前的原始记录计算。另一个模式为 `public`。请勿传入已删减的界面显示对象。
- `options(state)` 返回完整记录可选的离线行动。位置从 0 开始。随机伤害逐个列出标有“模拟随机结果”的选项。
- `simulate(state, action)` 在新副本上重新校验行动、目标、费用和结果，返回下一状态。调用方传入的费用不能改写真实花费。非法选择、未知规则或未指定随机值会抛出 `ValueError`。公开视角的建议只供阅读。

| 状态 | 解释 |
| --- | --- |
| `confirmed` | 已复演可取胜的路线，全部允许的随机值均能取胜。只有此状态的 `lethal` 为真。 |
| `conditional` | 只用于不透明视角，必须同时展示 `conditions`，例如要求没有隐藏反制、某次随机结算达到指定点数。 |
| `none` | 所有合法路线都已排除，即使取最有利的随机值也不足。 |
| `unknown` | 缺规则、缺信息、搜索预算用尽，或完整视角下胜负尚取决于随机结果。不能据此认定没有斩杀。 |

`damage` 是可保证扣除的敌方总部防御，最高等于当前剩余防御。发生截断时它只是已找到的下界，无法验证任何结果时为 0。`possibleDamage` 是已找到的有利条件下的伤害。`complete` 表示该模型下最大伤害的搜索已完成，命中剩余防御上限即可证明最优，不必再枚举更长路线。随机上下界已算完时，若只有部分取值能取胜，搜索可以完整而胜负仍然不确定。超时是协作式检查，单次结算与复验可能在预算后结束。

`steps` 含动作说明、费用前后值、伤害、双方总部余量，另有 `reasons`、`nodes`、`elapsedMs`。不透明视角的步骤去除内部实例编号，公开名称相同的牌用当前区域和位置区分。只有经过确认的路线才可参与漏斩认定，且应先核对实际回合胜负。

## 输入约定和支持范围

原始局面遵循 [记录格式](../record.py)。只有构造者已核对全部生效规则时，才设置 `analysisReady: true`。另需独立提供 `analysisHandCounts: {"my": 2, "enemy": 1}` 一类的手牌总数，模拟会同步更新。缺少己方总数或完整模式下总数与记录不符时拒绝确认。公开模式在读取效果前排除双方牌库和敌方手牌。敌方手牌未列全、含暗牌或反制启用情况不明时，不能认定必杀。前线或后排有未明敌方单位时，两种模式都拒绝确认。

| 已核验的构造规则 | 数据约定 |
| --- | --- |
| 单位位置和行动 | 同侧同区 `slot` 从 0 连续编号，不含总部。`hqSlot` 记录总部左侧的单位数，默认 0。移动、部署、离开和死亡会重排。每排最多 5 个单位。`moves`、`attacks` 是剩余次数，移动和攻击分别支付 `op`。 |
| 单位与关键词 | `role` 可为 ground、infantry、tank、artillery、fighter、bomber。缺省 ground。仅处理 guard、pinned、smokescreen、ambush、shock、blitz、fury 和数值 `armor`。坦克移动后保留攻击，普通地面单位从支援线只能攻前线。 |
| 出牌与效果 | 手牌支付 `cost`。单位进支援线，blitz 允许立即行动。单位部署与指令可有 `effect`。damage 支持 hq、unit、enemy 三类目标和 `count: 2` 的两个不同目标。credits 增加可用费用，buff 增加一名友军攻击，adjacent 在部署时强化相邻友军。choose 的 choices 为 2 到 4 个上述选项。 |
| 已激活的反制 | 只支持已预付的 `{"type":"cancel","on":"order"}` 等单次抵消，on 也可为 attack、move、deploy 或 any。多个已激活反制必须有互异的 `armedAt`。依激活顺序消耗首个相符反制，抵消已付费行动，未触发的保留。不预测真实卡牌的其他反制效果。己方已预留费用需返还时拒绝确认。 |
| 随机结果 | 仅支持对敌总部直接伤害的完整取值表，例如 `{"type":"damage","target":"hq","amount":[1,3,4]}`。当前支持的动作没有依赖总部剩余防御的费用、支线或触发，因此全取最小值和全取最大值能界定每条路线的结果。低值路线取胜时，高值只会更早结束。随机目标、抽牌、其他触发链不适用该推理。 |

搜索记忆每个局面的费用、总部状态、卡牌实例、位置、属性、剩余次数、关键词和反制激活状态。访问过的相同状态无需重算。每条推荐路线会从原始局重新枚举每步的合法行动并逐步核验费用、伤害和结算。无牌名推断、单卡特判或未知关键词兜底。当前不支持任意蓝图、追溯抽牌、手牌预留费用返还、玩家切换或跨回合搜索。

## 上游复核与授权记录

以下是独立离线技术探查，未将第三方源码放入客户端执行路径。保留的临时探查副本在 `client/analysis/_offline_checks_2cb1ca56a_7aed4773df/`，包含 5 份固定版本的原文件副本。**该目录不参与运行、单测及分发，不应递归打包。** 运行时只需本目录的 `__init__.py`、`rules.py` 和示例数据 `example.json`。

- koko835606173/kards 的 [纯搜索源码](https://github.com/koko835606173/kards/blob/2cb1ca56a8543a2775c2e1e1d7b67f322861cd0b/kards_adjutant/lethal_solver.py) 和 [原测试](https://github.com/koko835606173/kards/blob/2cb1ca56a8543a2775c2e1e1d7b67f322861cd0b/tests/test_lethal_solver.py) 固定在 2cb1ca56，仓库含 [Apache-2.0](https://github.com/koko835606173/kards/blob/2cb1ca56a8543a2775c2e1e1d7b67f322861cd0b/LICENSE)。临时适配模块导入路径和 pytest 标记，逐个调用原 27 个测试函数，全部通过。独立比较 5 种角色 × 2 排 × 有无警戒 × 5 种费用 × 2 种操作费 × 3 种指令配置，共 600 组，按剩余防御封顶后的伤害及胜负均相符。此矩阵不含反制与随机。参考了缓存、优先搜索总部和基础战斗条件，未沿用忽略反制、未知关键词或截断后直接给否定结论的做法。
- mdzz195/KardsAICore 固定在 7aed4773。[项目来源声明](https://github.com/mdzz195/KardsAICore/blob/7aed4773dfad4e0cb149a5e0bedbe55bd3855341/NOTICE.md) 分别记录了 headless 上游的 Apache-2.0 和部署环境的 MIT 声明，其他来源和游戏派生数据需单独确认。公开发布前须复核相应授权。
- [投影工具](https://github.com/mdzz195/KardsAICore/blob/7aed4773dfad4e0cb149a5e0bedbe55bd3855341/tools/project_match.py) 以构造记录实测，能保持牌库顺序、区分首次与后续抽牌、记录部署移动和攻击。未登记的部署实例会被跳过，不能作为完整状态证据。[集成文档](https://github.com/mdzz195/KardsAICore/blob/7aed4773dfad4e0cb149a5e0bedbe55bd3855341/docs/INTEGRATION.md) 及 [Worker.sync](https://github.com/mdzz195/KardsAICore/blob/7aed4773dfad4e0cb149a5e0bedbe55bd3855341/runtime/worker.py#L457-L535) 支持按前缀增量同步。只抽取原同步方法配合替代会话，验证了重复请求、增量前缀、回退重建、首差定位和失败回滚，未启动实际服务或自动决策。
- [简化参考引擎](https://github.com/mdzz195/KardsAICore/blob/7aed4773dfad4e0cb149a5e0bedbe55bd3855341/runtime/kards_headless/engine.py) 在已有己方前线时验证了坦克移动、攻击、复制状态、逐次扣费及过期请求拒绝。首次进入空前线会在反制处理路径导入缺失的 `kards_headless.effect_runtime`，实测抛出 `ModuleNotFoundError`。该缺件仅在这条参考模型路径复现。另已检查 [动作构造](https://github.com/mdzz195/KardsAICore/blob/7aed4773dfad4e0cb149a5e0bedbe55bd3855341/worker/action_builder.py) 的字段关系，未运行完整 Kismet 虚拟机、自动对局或任何账号功能。
