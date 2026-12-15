# 老练形态的真实父项调用

复用 veteran_profiles 已核对的 44 对普通、老练形态以及 veteran_trials 的当前版本重编译、临时部署和属性检查。测试入口是实际出牌、移动、战斗、回合切换、修复和销毁等操作。每个局面另跑一次只移除目标升级模板的对照，双方分别构造并对齐结果。完整测试在独立 KLink 临时副本中执行。

    from kards_rules.veteran_contexts import observe
    out = observe(cards, catalog, helpers, seed=27198077, home=home, manifest=manifest)

参数与 veteran_trials.observe 相同。默认只选择缺失记录中含 MakeVeteran 或未核对目标形态的未通过源卡，也可通过 targets 指定完整卡名集合。out["groups"] 保存各源卡结果，out["summary"] 汇总。原有试验和旧文件不被覆盖。

每个场景包含可用模板组和缺模板组，各执行五次。先跑两次原始标量返回，再用数值 0、1、0 重放，布尔槽对应假、真、假。干预记录需与编译时未读取证明、程序地址和真实写入一致。两侧使用同一作用对象、结算属性、位置和费用，才计入 accepted。原始返回保持未知，事件注册名称沿用经当前入口和数量核对的推断。升级后的后续回合行为和官服一致性均未核实。

构建 27198077 的批次 27198077-acacf85e7319325dc378 中，15 张原阻塞源卡形成 168 个单侧场景，126 个观察到升级，92 个组成 46 组镜像一致的结算，涉及 13 张源卡和 26 个目标模板。另 2 个无升级目标的阴性对照均未升级。两张仍阻塞的部署单位在当前目标声明中不带部署关键词，独立内核实际保留该关键词。扩至 43 个调用者后，原 15 张源卡的整组结果逐项一致。

独立回归

    python -X utf8 -B -m unittest discover -s tests/kards_rules -p "test_veteran*.py" -v
