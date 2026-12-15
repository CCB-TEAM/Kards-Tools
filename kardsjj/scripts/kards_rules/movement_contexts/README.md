# 移动事件的局部证据

调用 `movement_contexts.declarations.entries(row)` 筛选候选，
`movement_contexts.observe(rows, catalog, helpers, seed=seed, manifest=manifest, home=home, targets=sorted(previous))`
可直接使用 `event_checks.run` 重建的卡牌记录。正例再经过通用 `_broadcast`
和 `movement_contexts.evidence.validate(sample, row)`。
`group["program_sha256"]` 绑定当前程序，未处理的入口在 `unavailable_events`，
单独失败的局面在 `samples[].issues`。撤退从 `local_events` 取签名，其余从 `entries` 取入口。

- 实际调用移动、支付出牌或强制撤退。按实例核对旧区、新区、前线归属、槽位、操作费、剩余攻击次数和移动后的第二次操作。
  测试局面只覆盖从支援线向空前线或己方前线末尾的合法前进。对手占领、前线已满、错方、行动资格和费用不足分别验证原地拒绝。
- 在临时内核副本中记录实际触发的参数、回调顺序、未消费的输出和前后状态。仅关闭本次被核对的源实例和入口。
  第二次独立执行、返回值扰动、双方换位及反例均通过后才允许黄色局部证据。
- 位置回调、邻接单位、前线变更后从手牌入场、相邻生成后的子单位移动和撤退抽牌分别归因。
  已有邻接名单或计数根据初始位置预置。只改持久字段、只改邻接历史、满手溢出、局部结果缺失和递归触及上限分别记录。
- 无官服实战。旧内核中的触发注册和枚举命名仍依赖间接证据。未验证正式整卡、任意站位、跨回合或牌组合法性。

测试命令为 `python -X utf8 -B -m unittest discover -s tests/kards_rules -p test_movement_contexts.py -v`。
使用匿名小程序和临时目录，完整测试需要独立离线内核及 .NET。
