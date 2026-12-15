# KLink 离线回放和规则交叉验证

2026-12-13 在 Windows 本机验证。读已有离线内核与本项目卡表，不登录、不连接对战、不运行挂机或服务器。界面直接打开两份已保存的 JSON 即可，重新导出才需要 Python 和 .NET 10 SDK。

## 两份可导入的记录

| 文件 | 可观察结果 | 验证范围 |
| --- | --- | --- |
| [example.json](example.json) | 第 8 步移至前线，第 9 步布置「无心漫谈」，第 12 步对方部署第 111 印度旅并触发反制，两卡同时进弃堆。第 15 步对方总部 20 → 19，第 16 步前线防御 3 → 4 | 17 张非总部卡、5 个回合的片段，16 个动作均经本机 KLink 结算。开局和动作是构造的，未使用真实对局 |
| [attack.json](attack.json) | 敌方总部剩 5 点，我方 4 费。永先者团攻击、三号坦克 J 型前移、攻击总部。实际扣费依次为 0、2、2 | 真实卡牌定义的离线构造局。双方明确空手、无敌方单位、无待处理效果。完整和公开视角均可分析 |

在项目根目录运行回归。第二条单独重跑独立交叉验证。后两条将结果保存到尚不存在的新文件。

```powershell
python -B -m unittest client.klink.test_klink -v
python -B -m client.klink.crosscheck
python -B -m client.klink.export_frames --output "$env:TEMP\klink-replay-test.json"
python -B -m client.klink.crosscheck --example "$env:TEMP\klink-attack-test.json"
```

导入自己的获准本地记录时，使用 `--pair 开局快照.json 动作列表.json --side left`，视角也可选 `right`。开局需要 KLink ReplayData 的 summary、starting_info.match_and_starting_data.starting_data，两方总部、起手和有序牌堆。动作文件顶层为 actions。仅支持从左方先手开局的完整顺序片段，允许回合开始、结束、出牌、前移、攻击、手牌选择和选牌答复。拒绝带子动作的输入、调试操作及未知动作。导出文件含双方私有信息，仅限授权本地使用。

## 数据如何得到

- [export_frames.py](export_frames.py) 从 `%USERPROFILE%\Documents\KardsTest\KLink-offline-27198077` 只读复制已有程序集到私有临时目录，校验程序集和本轮使用的四份数据文件。可通过 `KARDS_KLINK_HOME` 指向同一版副本。锁定数据来自 BotData/upstream.lock.json，程序集 SHA-256 为 `609443a911414695c234a7f6cb41a9500cdccb4f4dcf56d8e6e07458fab5ea0c`。此次回放使用默认 CardDatabase 和 card-ir.json，未注入扩展卡。目录名中的 27198077 不能证明全卡已同步。
- [Program.cs](Program.cs) 用零动作 ReplayRunner 获取开局，再重跑实际输入。在每个 onStepped 回调内复制 GameState.AllCards 的值，排除总部，冻结卡牌实例号、原归属、当前控制方、属性、关键词、反制序号及剩余行动次数。牌区按 LocationNumber、CardId 排成从 0 开始的连续编号。前线归属、总部位置另存。卡名显示优先匹配本项目卡表编号，其次匹配唯一英文标题。回放保留内核原始 key。
- played 取 CardsPlayedFromHandByTurn 与 CardsPlayedThisTurn 连续历史的增量。反制在手牌中付费激活，激活不计消耗，触发入弃堆且 EnteredPlayOnTurn 更新时另记一次。第 9 步 played 为空，第 12 步包含 43 和 3。该规则仅验证了普通部署及本样本反制，不承诺所有回手、反制连锁及复用效果的精确先后。
- 回调也会在失败时触发。导出前对齐 ReplayRunner.Report，遇到补入手牌、失败、重复、身份冲突、无法验证的生成牌、总部对不上、目标异常、位置偏差或内核报告未实现调用时拒绝导出。每帧写入前后局面的 SHA-256，供客户端发现后续变化。记录无额外总部观察字段时无法核对来源的真实总部值。回放保守隐藏手牌和牌库身份，未揭示的隐蔽单位也不会标记为公开。普通回放没有开启 analysisReady。

## 验证结果

11 项回归通过，覆盖重建上述两份样本、双方视角、费用与区域、反制计数、哈希篡改、手牌补入、总部偏差、落位错误及损坏输入。找不到指定本机内核时，依赖它的 6 项会显示跳过。

[BoardProbe.cs](BoardProbe.cs) 在每个分支重新构造 KLink 内存局面，调用 MoveUnit、LegalTargets 和 Attack 逐个尝试前移格位、攻击总部与先后顺序。未实现调用、随机数消费或超出验证容量均中止。[crosscheck.py](crosscheck.py) 在相同初始值上运行客户端求解器，比对最大总部伤害与胜负，再把推荐路线从头交给 KLink 执行，逐步比对剩余费用、总部和胜负。过量伤害按总部剩余值封顶。

| 项目 | 2026-12-13 本机实测 |
| --- | --- |
| 输入 | 9 种真实单位，12 种一至两张单位的布局 × 7 档费用 × 6 档总部值 |
| 结果 | 504 个局面全部一致，142 个可斩杀，362 个不可斩杀 |
| 复验 | KLink 共访问 2,359 个可达路径节点，逐步复验建议路线 552 步，无差异 |

只覆盖已部署己方单位的前移和攻击总部。交叉验证不能外推到出牌、敌方单位、反制、随机、其他卡池或官服。未将普通回放自动标为可分析。搜索样本仅使用核实过的两张单位、已知的空手牌计数与已确认的行动属性。

## 上游调查与复用范围

| 来源与版本 | 实际检查及复用 | 许可记录 |
| --- | --- | --- |
| 本机独立 KLink，来源为 [KLink-dotnet 2aeb1fa](https://github.com/Xuewu-awa/KLink-dotnet/tree/2aeb1fa7d02656b5e1b2a62a97087410b4f79b9d/KLink.Bot)，数据锁 [Xuewu-awa/KLink-bot 8951556](https://github.com/Xuewu-awa/KLink-bot/tree/89515569c036b295e14aeaa4d759d50891192b20) | 直接调用本机已构建的 KLink.Bot.dll。没有更改原内核，也未将二进制文件复制进项目 | 本机 LICENSE 和 BotData/LICENSE 为 GPL v3 |
| [Xuewu-awa/KLink-bot 67e5489](https://github.com/Xuewu-awa/KLink-bot/tree/67e5489f4386d3dc0b62ad96bb853b46f6b6efcd)，2026-10-23 | [与数据锁提交相差 187 个提交](https://github.com/Xuewu-awa/KLink-bot/compare/89515569c036b295e14aeaa4d759d50891192b20...67e5489f4386d3dc0b62ad96bb853b46f6b6efcd)。对照了 [ReplayRunner](https://github.com/Xuewu-awa/KLink-bot/blob/67e5489f4386d3dc0b62ad96bb853b46f6b6efcd/src/KLink.Bot/Replay/ReplayRunner.cs#L325)、[GameState](https://github.com/Xuewu-awa/KLink-bot/blob/67e5489f4386d3dc0b62ad96bb853b46f6b6efcd/src/KLink.Bot/Engine/GameState.cs)、MatchEngine 与 CardInstance。新版补入主国和盟国初始化，调整费用与抑制处理。[SelfTest](https://github.com/Xuewu-awa/KLink-bot/blob/67e5489f4386d3dc0b62ad96bb853b46f6b6efcd/tools/BotSim/SelfTest.cs) 有回合去重、生成卡别名及反制激活顺序用例。本轮只核对该上游源码，未整库替换 | [GPL v3](https://github.com/Xuewu-awa/KLink-bot/blob/67e5489f4386d3dc0b62ad96bb853b46f6b6efcd/LICENSE) |
| [CCB-TEAM/kards-sim 5067a25](https://github.com/CCB-TEAM/kards-sim/tree/5067a25321456e191ae4083ce098b8a2e49a31ca)，2026-09-26 | [Core/GameState](https://github.com/CCB-TEAM/kards-sim/blob/5067a25321456e191ae4083ce098b8a2e49a31ca/KardsSim/Core/GameState.cs#L47) 有双侧手牌、牌库、战场、弃牌和共享前线。[HttpServer.View](https://github.com/CCB-TEAM/kards-sim/blob/5067a25321456e191ae4083ce098b8a2e49a31ca/KardsSim/Server/HttpServer.cs#L639-L657) 仅返回牌库和弃堆总数。[LegalActions 和 Apply](https://github.com/CCB-TEAM/kards-sim/blob/5067a25321456e191ae4083ce098b8a2e49a31ca/KardsSim/Engine/GameEngine.Actions.cs)、Kismet、Bridge、[CardTests](https://github.com/CCB-TEAM/kards-sim/blob/5067a25321456e191ae4083ce098b8a2e49a31ca/KardsSim/CardTests.cs) 适合另做规则验证。Generated 目录有 1,672 份 .cs，含索引和依赖文件 | 未在该提交文件树见 LICENSE 或 COPYING，分发前确认授权 |

另做了一次 kards-sim 状态兼容试验。在独立临时目录只编译该提交 KardsSim/Core 的 11 份 C# 源文件和本地测试入口，.NET 10 构建 0 警告、0 错误。构造器需要 decks.json，提供空预设后把示例的 17 个局面依次装入内存，通过 AllCards、FindCard 和 Deck 索引核对 289 次实例的定义编号、防御、控制方、牌堆顺序和反制标记，激活共出现于 3 帧。该试验只覆盖状态容器，没有执行 kards-sim 的蓝图结算、HTTP 服务或整套 CardTests。其[生成的无心漫谈逻辑](https://github.com/CCB-TEAM/kards-sim/blob/5067a25321456e191ae4083ce098b8a2e49a31ca/KardsSim/Generated/Germany/Base/events/card_event_careless_talk.g.cs)含触发后造成 3 点伤害的调用，与本机第 12 步观察一致。
