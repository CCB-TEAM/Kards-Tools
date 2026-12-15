# 离场、压制与重置的离线验证

调用方用 `declarations.entries(row)` 筛选当前程序，再按 `event_checks` 的基线传入独立批次。
输入须含已核对的资源身份和字段、当前构建官网卡池及对应程序指纹。
读取本机文件和旧内核，编译、插桩、执行只在临时目录中进行。

```python
batch = exit_contexts.observe(rows, catalog, helpers, seed=seed, manifest=manifest,
                             home=home, targets=sorted(previous))
```

- 实际执行销毁、移到牌库顶、压制或重置。需要先获得限制的局面先实际出牌并检查支付。
  同一局面只跳过目标实例的指定入口，保留动作本身、同名第二个实例和嵌套回调。
- Python 从同一批程序独立计算选定分支，逐步对齐接收方、参数、写入、移动、销毁顺序、随机游标和完整观测状态。
  每场分别重跑两次原始和关闭入口的版本，再检验三次返回值扰动，双方换位并匹配反例。
- 查看 `groups[id].accepted_events` 和每条 `samples[].settlement.changes`。只有最终仍保留、能够归因到该入口的差异才可作为黄色局部证据。
  `counterOnly` 仅表示持久字段有变化。重置用的既有字段来自同程序其他可达写入点的键和类型，初值在局面中预置，未证明写入入口已执行。
- 满手溢出单独记录。缺失动态池、未知自定义字段读取、触发器歧义和未核实的子程序均不通过。
  仅核对本次动作的效果，不证明交战合法性、后续收益、实战一致性或整个规则可启用。

在项目根目录运行 `python -X utf8 -B -m unittest discover -s tests/kards_rules -p test_exit_contexts.py -v`。
测试程序和卡牌均为匿名合成，完整测试需要 .NET 和独立离线内核。
