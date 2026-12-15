# 回合结束与开始的离线对照

本模块只核验指定的一次跨回合结算。它读取当前客户端编译结果，在临时目录编译独立 KLink，运行真实的 `MatchEngine.EndTurn`，再按相同种子重放。原始 KLink、卡库、客户端和账号均不写入。

## 接入

在已将项目 `scripts` 加入 Python 导入路径的进程中运行

```python
from kards_rules import turn_contexts

result = turn_contexts.observe(
    report["cards"], report["catalog"], report["helpers"], seed=27198077,
)
summary = result["summary"]
groups = result["groups"]
```

可传 `manifest`、`home` 和 `targets`。默认选取有官网编号、已编译、未标记可执行、具备相应回合入口的卡，并排除已有伤害与揭示入口的候选。指定名单时仍要求真实编译入口。每组保留原始运行记录的摘要和指纹。接入队列要检查 `group["accepted"]` 和 `group["counter_only"]`。后者只证明已有标志或计数被更改。所有记录保留 `eligible=False`、`output_verified=False` 和 `effect_verified=False`。

## 如何判断

1. 从卡牌声明和当前指令生成双方局面。前置行为使用出牌、回手、升为老兵、上回合状态等真实内核操作。二选一出牌还要核对目标校验的每次输入与五个输出。
2. 两个实验都跑完整回合调度。对照只在注册与查找完成后跳过目标回调，其余回调、正常抽牌、费用刷新和压制倒计时保留。分别重复两次，检查窗口开始前状态一致。
3. 从初始状态重算前置、窗口、结束状态，逐次检查输出槽、缺失返回、警告、动作和选择。无法确认的返回只允许有声明与静态未读证据的双值对照，或有已核实共享函数及实际回读的专门路径。未知程序、未结束选择、多重同名入口和无法复算的副作用拒绝通过。
4. `difference.in_window` 保存进入与退出回调时的变化，`difference.final_vs_control` 保存对照结算到实际结算的差异。两处均有可归因差异才计入。仅初始化临时变量、仅改动随机位置、只在窗口内短暂变化均不计入。结果还须有双方相反身份的镜像，指定前置还要有未激活反例。手牌选择需覆盖所有可选位置。

## 两个可独立复用的读值试验

- `bindings.stage_tags(program)` 返回副本和候选调用点，要求结构体、局部槽、无别名、紧随其后的布尔判断和无其他跳转入口。先用原程序复现，再按 `validate_tag` 核对实参、接收卡、原返回值、落槽和实际读取位置。输出签名仍属推断。
- `bindings.stage_revealed(scratch)` 仅接受系统临时目录中的独立源码副本。调用方将 `LookupReceipts.cs` 加入临时编译，逐场调用 `LookupReceipts.Begin(trial, position)` 采集读取。先前存储值和原始非空返回均保留，只有字段回退读取为空时才试用当前卡的 `IsRevealed`。用 `validate_reveal` 核对真、假两种状态，并保留原始未修改对照。基础依赖见 `bindings.dependency_info()`。两项试验均未修改公共引擎。

## 复现

从仓库根目录运行 `python -B -X utf8 tests/kards_rules/test_turn_contexts.py -v`。只跑快速匿名夹具与反例时在命令末尾加 `BindingChecks ActualTurns`。

已归档输入 `27198077-431b2efa12d05cfa4ce9` 的 52 张候选中有 3 张注册信息不足。其余生成 334 场，88 场组成 44 对镜像，包含 20 张有可见局面变化和 9 张仅计数变化的卡。226 场为可重复阴性，其中 28 场只有临时状态变化。20 场因依赖、重复触发或结算后差异消失而拒绝。注册和部分函数语义仍依赖已有映射，结果只适用于被测路径。
