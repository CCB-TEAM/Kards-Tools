# 离线检查点

检查点保留当次项目脚本、测试、编译输入和来源指纹。指纹是一串用于确认文件内容是否变动的编号。每个版本独立存放在本机的 `data/kards-rules/checkpoints/`，可用批次号反查。重复保存同一批次会复用原件。旧报告、游戏安装包、KLink 原文件、日志和个人对局不随检查点复制。

## 已验证的范围

第一份检查点对应 `27198077-ff0e6eca718c5b43a604`。它保存了 74 个源码和测试文件，在空目录恢复后逐字节一致。历史记录 `control-177b1c6a5de0870a.json` 中，密码通信兵 3 步、另一张卡 2 步的费用、牌区、单位控制权与格位均一致。历史 C# 探针指纹不同，单列在 `source_differences` 中。

**蓝级仅适用于已知目标和顺序的普通单位转移。** 两张卡的完整效果仍为黄色推断。重放从归档的起始局面开始，只使用已明确的出牌和转移指令，逐步计算后与保存的状态比较。不会重跑整套内核试验，也不会启动游戏。

## 开发接口

以下调用在当前项目的 `scripts` 目录运行。`verify_checkpoint` 先核对文件摘要、批次、来源与代码身份。`changed_files` 给出当前工作区有变化的文件和首个不同的行号。

```python
from kards_rules.checkpoints import verify_checkpoint, replay_control, restore_checkpoint
from kards_rules.storage import DATA

run = "27198077-ff0e6eca718c5b43a604"
print(verify_checkpoint(DATA, run)["changed_files"])
result = replay_control(DATA, run, DATA / "27198077/control-177b1c6a5de0870a.json")
print(result["matched"], result["steps"], result["first_difference"])
```

省略重放的最后一个参数可直接使用检查点内的匿名测试局面。恢复源码时使用 `restore_checkpoint(DATA, run, 全新空目录)`。只写新文件，任何已有内容都会阻止恢复。导出过程不会运行旧脚本。

创建检查点需先保存完整报告，随后调用 `create_checkpoint(DATA, report)`。程序还会核对本机版本库中的通过记录。只有与独立审阅过的源码摘要一致的版本才能重放。校验后只装入四个纯函数及一次扣费和移牌更新。遇到未审定的算法时仍可查阅源码，禁止自动执行。
