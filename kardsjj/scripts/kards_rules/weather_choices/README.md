# 已在手的初阶天气牌

`weather_choices.observe(cards, catalog, helpers, seed=seed, manifest=manifest, home=home, targets=None)` 使用与 `hand_catalog` 相同的精简输入。按 `fixtures.matches(row)` 选取候选，事件为 `OnHandTargetSelected`。接入时调用 `evidence.pair(group)` 重新验收整组，再对黄色样本调用 `evidence.validate(sample, row)`。需要检查组内 `program_sha256` 与卡片一致、`issues` 为空。

构建 27198077 的历史报告 5eb74a2c6e1728b0cccf 上，3 张来源各检查双方的全部 9 种双选组合、拒选和满手，一共 66 个场景、288 个变体。官网与客户端两套预备名单各运行两次。任意一侧、任意组合或边界缺失，整张卡保留红色。

- 初始手牌显式调用一次 `PlayCard`。旧内核会额外调度一次效果，产生两次选择。单选对照仅跳过额外的调度。没有验证自动出牌或官服应答次数。
- 首次查询检查 1,745 张卡的读取顺序、脚本筛选和随机数，第二次检查是否沿用前一次的选项。对照中跳过全部应答、仅跳过末次应答，或推迟一次回合入口。原程序中最后一次实际执行的应答保存对应实例。
- 连续四次 `EndTurn`，检查普通抽牌、实例、指挥点、队列、子卡回合回调、返回值和清空引用。选中实例进入弃牌区，下一己方回合生成新实例，手满则不能计入手牌。没有打出生成的子卡。
- 本机 12 张卡有至少两个标签槽。仅在本卡名称按词序排列的假设下，9 张的两个槽都可能容纳 `subtype.*`，与选项并集相符。单独记录放宽该假设时随机范围与最终选项的变化。没有据此确认标签、分组、轻中重顺序或实战效果。

在项目根目录运行 `python -X utf8 -B tests/kards_rules/test_weather_choices.py -v`。缺少归档输入、离线内核或对应构建时，真实回归会明确跳过。
