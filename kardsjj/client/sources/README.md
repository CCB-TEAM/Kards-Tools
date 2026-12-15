# KardsTool 离线记录导入

双向记牌器可直接打开 [kardstool-demo.json](kardstool-demo.json)。这份样例是 **4 张虚构牌、5 个动作的缩小构造局**，用于检查实例、牌序和费用。双方手牌均经历 1 → 2 → 1，各部署 1 张。没有胜负结论，不使用真实玩家或对局资料。构造局的牌数和首回合抽牌不用于证明正式规则。

## 如何复验

在项目根目录运行 `python -X utf8 -B -m unittest client.sources.test_kardstool`。Windows Python 3.12.8 离线测试覆盖两方视角、同名牌实例、重发、同一张牌回手再出、控制权变化、生成、胜负、缺步、无效参数和输入隔离。失败用例还会核对最后可展示的一步。

`client.sources.convert(raw)` 只读取传入的字典，返回 V1 局面和逐步快照。开局出错时 `ImportIssue.index` 为 0，`partial` 为空。后续出错以 1 为起点，`partial` 仅含已通过结构检查的前缀。主程序的 `client.record.normalize` 会保留这一前缀和中断提示。此模块不访问账号、网络和游戏进程，不载入原版程序或依赖。

## 输入范围

`kardstool-frames/1` 是本项目的**补充记录格式**。要求事先获准的全量双方数据，使用本局临时编号。开局与每一步结算后的快照都必须由来源提供。缺失字段不能靠猜测填充，未知数据不应作为全信息导入。

| 位置 | 必填内容 |
| --- | --- |
| 顶层 | `format` 为 `kardstool-frames/1`，`build` 标识数据版本，`perspective` 为 `left` 或 `right`，附 `match`、`starting_data`、`actions`。仅有完整开局时用空动作列表。 |
| `match` | `player_id_left/right` 为两个不同的整数，`start_side` 为先手，`current_turn` 为 1。每侧含 `kredits_left/right` 与 `max_kredits_left/right`。 |
| `starting_data` | 调度结束后两侧各有 `location_card_left/right`、`starting_hand_left/right`、`deck_left/right`。总部包含 `card_id`、`location`、`location_number`、`faction`、`defense`。手牌从 0 排序，牌库可从 0 或手牌张数开始。 |
| 每步动作 | `action_id` 从 1 连续递增，`action_type`、`player_id`、`turn_number`、`action_data` 和结算后的 `state` 齐备。完全相同的重发只记一次。同号内容冲突、跳号、未知动作会中断。 |
| `state` | `current_turn`、`action_side`、`winner_side`、`hq_left/right`、两侧费用和上限、完整 `cards` 数组。胜负值允许 null、left、right、draw。每一方的各牌区位置从 0 起连续。 |
| 每张非总部卡 | `card_id` 表示本局独立实例，`name` 是定义编号，`display_name` 可选。还有 `location`、`location_number`、`kind`、`kredits`、`operationCost`、`attack`、`defense`、`moves`、`attacks`、`tags`、`armed`、`known`。后续快照必须带 `side` 和 `originalSide`。 |

- `moves` / `attacks` 是剩余次数，`known` 是公开标志。位置名忽略大小写，支持 Hand_Left、Deck_Right 等双方牌区，Board_HQLeft / Board_HQRight 为支援，Board_Frontline 为前线，Discard 为弃牌，Removed 为移出。总部只在面板显示。移出后保留原实例，控制权变化保持原归属，复制使用新编号。
- 开始、结束回合分别用 `XActionStartOfTurn` 和 `XActionEndOfTurn`，附 `action_data.side`。结束回合的 `turn_number` 已增加 1。支持部署、移动、攻击、选手牌与选抽牌的全名及 PC、ML、AC、HT、CS 简写，参数表见 [ARGUMENTS](__init__.py)。`ActionEndMatch` 另核对 `winner_side`。
- 只导出已选定的局面字段和数字动作参数，玩家显示名固定为我方、对方。任意附加字段、原始日志和自由文本不进入事件。输出能逐步展示当时记录的局面，未以规则引擎重算效果、随机数、选择列表和结算结果。格式通过不能证明来源真实、牌库无遗漏或每步行动合法。尚无授权的真实完整样本通过验证。

## 2026-12-13 源码核对

本机只读检查 `Downloads/kards-tools-linux-arm64.zip`，SHA-256 为 `72c73ae45b962cb1d6aa081fb474fa2464dc08f774092661ec5c36314c231221`。包内 `kards_tools/afk_match.py` 第 155–202 行提供开局与调度字段，第 550–567 行记录动作类型、编号和回合，第 642–644 行仅记动作参数键。`afk_manager.py` 第 221–228 行写阶段摘要，第 530–547 行写战绩。两者均缺每步快照，现有摘要单独导入会明确报错。

[Kards-Core df07b6b 的模型](https://github.com/kardswalker/Kards-Core/blob/df07b6bf0eb00f1b578bb74b264766e9eaf5bbb8/src/models.rs)与 KardsTool 的开局和动作字段接近。[导出整理](https://github.com/kardswalker/Kards-Core/blob/df07b6bf0eb00f1b578bb74b264766e9eaf5bbb8/tools/prepare_pvp_replay.py#L43-L66)保存 sides、actions、action_ids、winner、reason。[回放验证](https://github.com/kardswalker/Kards-Core/blob/df07b6bf0eb00f1b578bb74b264766e9eaf5bbb8/src/pvp_replay.rs#L39-L155)还能反向检查调度和先后手的 4 / 5 张起手牌。[动作应用接口](https://github.com/kardswalker/Kards-Core/blob/df07b6bf0eb00f1b578bb74b264766e9eaf5bbb8/src/afk_bridge.rs#L107-L117)只返回回合与结束标志。[回合末快照](https://github.com/kardswalker/Kards-Core/blob/df07b6bf0eb00f1b578bb74b264766e9eaf5bbb8/src/ai.rs#L817-L944)未包含此处全部逐牌字段。直接导入上述未补齐的原始文件无法得到完整双方记录。下一步可在获准的离线逐步回调里，将 [State](https://github.com/kardswalker/Kards-Core/blob/df07b6bf0eb00f1b578bb74b264766e9eaf5bbb8/engine/src/model.rs#L692-L706) 与卡表、区域次序合并成每步快照。[许可文件](https://github.com/kardswalker/Kards-Core/blob/df07b6bf0eb00f1b578bb74b264766e9eaf5bbb8/LICENSE)标注 fyserver Noncommercial Source License 1.0.0。

以下仓库均通过公开源码静态核对。仅记录有关设计和许可文件标识，未运行这些项目或移入其程序、素材。对外分发前仍需单独核实授权。

| 仓库与版本 | 离线设计及本次取舍 | 许可文件 |
| --- | --- | --- |
| [CCB-TEAM/kards-client-headless 020598a](https://github.com/CCB-TEAM/kards-client-headless/blob/020598af04211572f52587be90dd96761e39b7c2/Tools/HeadlessCore/README.md) | Rust 对局与界面分离，完整状态可按动作传递。其 [SelfTest](https://github.com/CCB-TEAM/kards-client-headless/blob/020598af04211572f52587be90dd96761e39b7c2/Tools/HeadlessKards/SelfTest.cs#L107-L114)会篡改单步摘要检查回放失败。规则注明为子集。 | Apache-2.0 |
| [CCB-TEAM/FyClient c8a192c](https://github.com/CCB-TEAM/FyClient/blob/c8a192c707bfb184ab93af0384d9370c474432ce/README.md) | C# 测试客户端可参考开局、调度、行动、终局的阶段划分。未核实独立完整回放能力。 | 根目录未见 LICENSE |
| [HeCPDF/Kards-recorder 5aa6c7a](https://github.com/HeCPDF/Kards-recorder/blob/5aa6c7ace4cb3835abaa3ebe03104749404d512c/templates/index.html#L550-L580) | 剩余牌和已出牌可分组展示。[按局、玩家和牌实例去重](https://github.com/HeCPDF/Kards-recorder/blob/5aa6c7ace4cb3835abaa3ebe03104749404d512c/main.py#L1135-L1142)有回手再出时少计的风险，本适配器按动作编号和内容核对。 | MIT，文件保留 PandaXHFF 署名 |
| [PandaXHFF/Kards-recorder 5ee93d4](https://github.com/PandaXHFF/Kards-recorder/blob/5ee93d404a1d18a870c5cb7750d9ef4127a1f112/templates/index.html#L101-L131) | 起手按实例、牌库按位置显示。这里把两个标识分开保存，换区仍能找到同一张牌。 | MIT |
| [zyjshb/KardsVox 5cb5aed](https://github.com/zyjshb/KardsVox/blob/5cb5aed15623f48219a7a8185d8171f4cc124360/KardsVox.Core/MatchStateMachine.cs) | 仅参考进入、进行、结束、离开等状态及[重复通知测试](https://github.com/zyjshb/KardsVox/blob/5cb5aed15623f48219a7a8185d8171f4cc124360/KardsVox.Core/StateMachineSelfTest.cs)。导入只采用文件中的明确事件。 | 根目录未见 LICENSE |
| [PJ1059/KARDS-Deck-Tracker effac42](https://github.com/PJ1059/KARDS-Deck-Tracker/blob/effac420204f773558145fa0b44bb243bd3f5f5d/app/lib/deck-code.ts#L39-L68) | 卡组码按份数分组，还要处理单字符尾项。[敌方未知数量独立维护](https://github.com/PJ1059/KARDS-Deck-Tracker/blob/effac420204f773558145fa0b44bb243bd3f5f5d/app/lib/enemy-pool.ts)，[下一张概率](https://github.com/PJ1059/KARDS-Deck-Tracker/blob/effac420204f773558145fa0b44bb243bd3f5f5d/app/page.tsx#L108-L114)按张数除剩余总数，适用于等可能抽取。 | GPL-3.0 |
