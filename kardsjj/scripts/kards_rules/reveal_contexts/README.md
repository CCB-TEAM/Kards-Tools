# 揭示、情报和洗牌的离线事件对照

从官网身份、当前本机静态定义和本次编译程序开始。旧表只提供待核对的触发名称，名称对应和事件含义仍属推断。模块不修改原卡库、内核、评级或游戏状态，不需要在线账号。

## 接入

在同一批次、同一版本下使用尚未裁剪的全池数据。只需传入当前报告里的 cards、catalog 和 helpers。默认筛选还没有可执行证据的官网卡，也能显式传 targets 指定编号列表。

~~~python
from kards_rules import reveal_contexts

result = reveal_contexts.observe(cards, catalog, helpers, seed=seed, manifest=manifest, home=home)
info = reveal_contexts.context_info(home)
group = result["groups"][name]
passed = [s for s in group["samples"] if s["accepted"]]
~~~

读取 group.accepted 和通过的样本。每条样本的 target 记录受试事件、触发实例、执行步号、接收者、求值后的参数、原生返回和槽写入。settlement 记录费用、总部、变化实例、已见牌、牌序、随机候选及消耗。experiment 保存两次原生结果、单独跳过该入口的两次对照及三次干预的指纹。group.counterOnly 或 sample.counterOnly 表示只确认了具名字段的实质写入，后续读取仍有缺口。原样本保留，所有结果均为局部证据，eligible、ok、effect_verified、output_verified 和 live_verified 恒为假。

## 验收范围

- 调用独立内核的 RevealCard、SetCardsSeenByCipher 和 ShuffleDeckBySide。触发器在原位置调度，对照只跳过指定实例的指定入口。揭示本身、手牌可见性、洗牌、扣费和其他回调正常执行。
- 另按程序形状选择真实当前出牌来源。此构建为 card_unit_1st_recon 和 card_unit_n1k1_kyofu，洗牌前生成的 card_event_mikura 也使用当前定义和程序。生成到支援阵线的无程序依赖仅验证本次入场，不证明后续操作。
- Python 单独解释实走路径。核对原始输入、分支、事件前后、费用、输出槽、牌区、增益来源、牌序和随机数消费。旧内核对部分随机池另有排序分支，只有相关两种顺序确实相同才接受。每例在两侧镜像，必须有相应阴性对照。
- 只在临时副本给出已核对的空文本、伤害、字段、入场返回以及两种未消费的标量。原生空返回和未实现诊断完整保留。三处文本仅允许当前空字面量传给唯一显示调用，显示本身未获验证。主动设置回合、入场年龄、可见牌、触发标记和牌区，不推断这些夹具之前的完整历史。

## 构建 27198077 的记录

复验输入为 27198077-7eb4ff783e3697afbf12。当前有 17 张官方卡存在相应程序入口，其中 1 张已有其他证据。本次测试其余 16 张，按揭示、情报、洗牌分别为 6、5、5。另有 2 张只存在旧版符号，未加载旧程序。

196 组中，194 组独立重算和内核观测相符。对照并排除实际经过的未知订阅后，90 组确认局部效果，100 组确认没有相应外部变化，6 组隔离。实际出牌触发 20 组，16 组有通过验收的局部效果。仅确认字段的 10 组已单独标记，其中 92nd Naval Brigade 的 8 组只确认 suppressionException 写入，110e 的另 2 组只确认手中观察时的标记。

| 隔离场景 | 原因 |
|---|---|
| 7th Scottish Borderers 的对方手牌全已知 | getUnseenCardsOppositeSide 返回空值，不能认作已写入整数 0 |
| E7K 揭示其他实例 | 旧订阅 OnOtherCardRevealed 缺当前程序体。自身揭示另用非行动方和压制两组控制条件 |
| Thunder Division 由出牌引发情报 | 在情报入口之前存在 OnBeforeOtherCardPlayedFromHand 订阅缺项。只接受独立情报操作的局部结果 |

项目根目录下运行匿名回归。测试不读游戏或历史报告。实际调度测试需要独立内核和 .NET。

~~~powershell
python -X utf8 -B -m unittest discover -s tests/kards_rules -p test_reveal_contexts.py -v
~~~
