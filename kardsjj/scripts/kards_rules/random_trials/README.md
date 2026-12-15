# 随机选择与抽牌离线对照

`probe_random(names, programs, seeds=(0, 1, 2, 3))` 使用独立 KLink 源码的临时编译副本。每个种子重建局面，保留原规则警告与失败，全部结果标作 `experimental=True, eligible=False`。只读记录本地伪随机流、传入候选、优先子集、选择下标、洗牌及抽牌去向。不会调用游戏或修改独立内核。

在仓库根目录运行 `python -B -X utf8 -m unittest scripts.kards_rules.random_trials.test_random`。六组回归覆盖同种子与普通驱动对照、优先选择及跳过、抽牌满手、流与局面篡改、依赖或来源不明、非法输入。

## 证据边界

- `randomAudit.streamVerified` 独立复算 32 位种子、单精度取整、空耗和每个范围的游标。`drawVerified` 检查选中牌离开原牌库并进入目标手牌或满手弃牌。只观察抽牌时不会计入随机流验证。
- `fullZonePools` 要求所有候选列表与当时某一完整牌区的顺序和内容相同，并排除全库查询、待选调用和缺失依赖。它仅证明本局面传入了这一组候选。无法据此确认客户端的全局卡池、筛选语义或真实胜率。
- 每条留存 `status`、`seed`、`seedBefore/After`、`cursorBefore/After`、`registry`、`randomAudit`、`missingDependencies` 及原始轨迹摘要。全批留存 `random_info()`、有序卡名、局面、模式、依赖、种子和重复对照差异。只有卡库和程序哈希一致的样本可直接比较。错误或截断样本单列。

## 本机实测

输入为 `27198077-70aec50f77e9c8a870e3` 中有手牌入口且依赖含 `GetRandomCard`、`RandomIntFromRangeWithStream`、`DrawCardsFromDeckBySide`、`DrawSpecificCardFromDeckBySide`、`ShuffleDeckBySide`、`DiscardRandomCardFromHand` 任一名称的已编译程序。按卡名升序，使用默认局面、`baseline` 和种子 1、1、0、2、27198077。与普通 `probe_experimental` 的同种子基线比较，248 张的状态、调用及前后局面差异为 0，重复种子逐条相同。保留 4 张无法绑定的输入。

去重后 992 个样本中 556 个存在完整可核对轨迹，32 个原始执行轨迹截断，404 个没有随机或抽牌记录。随机流复算通过 324 个样本，抽牌核对通过 313 个，候选匹配完整牌区 160 个，分别涉及 81、79、40 张，三类可重复。整区样本仍含 76 个内核警告和 4 个未实现调用。以 `card_event_arctic_convoy` 为例，候选牌库依次剩 4、3 张，种子 1 抽到实例 5、4，种子 0 抽到 5、7。
