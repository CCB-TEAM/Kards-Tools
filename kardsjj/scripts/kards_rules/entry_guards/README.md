# 出牌前的目标查询

本模块只研究客户端的 CanPlayFromHand 入口。它从本版指令重建局部目标查询，并在两个独立的离线 KLink 进程中交叉核对虚拟局面。不会启动游戏、修改原内核、接入正式模拟器或改变整卡等级。

## 复核

在项目根目录运行以下测试。完整测试需要已核对的本机客户端、独立 KLink 内核、dotnet 和同构建批次报告。

~~~powershell
python -X utf8 -B -m unittest discover -s tests/kards_rules -p 'test_entry_guards.py' -v
~~~

已有完整签名的报告可直接读取。默认结果仅保留候选程序摘要。

~~~python
import sys
sys.path.insert(0, "scripts")
from kards_rules import entry_guards, storage

run = storage.read(storage.DATA / "latest.json")["run_id"]
report = storage.read(storage.DATA / "27198077" / run / "report.json")
proof = entry_guards.inspect_report(report)
print(proof["summary"])
~~~

队列可调用 entry_guards.observe(cards, catalog, shared_proof, native_proof, helpers, index=index)。input_summary 核对两份签名的来源、摘要和留出集合，totals 重新计算计数。targets 允许只检查指定卡，训练仍排除两份原始签名中的整组目标。run_trials=False 跳过内核，include_programs=True 在 cards[id].entry.program 返回临时程序。

## 可重复证据

在构建 27198077 的 54073f4a 批次上，122 张未生成卡有 24 个符合声明的查询入口。

- 对 380 个严格对齐的参考入口，216 个可完整表示。比较整个函数的接收对象、参数顺序、同一变量的重复读写、局部名称排序、每个分支和全部五个输出。只保留非空字符串常量的摘要用于匹配。没有读取卡面描述来决定效果。
- 每次留出一整张参考卡。去掉非空常量摘要后，84 次匹配，1 次误判。保留摘要后，189 次匹配，0 次误判。其余不预测。反例在 validation.cards 中，错误地将 IsAirUnit 识别成 IsUnit 的弱匹配不能单独采用。
- 测试另从两类签名和入口样本中同时移除十张按当前方法长度和声明选择的完整卡牌。六张重建的全部可达语句与事后对照逐字段一致，四张分别因参数类型、未支持的操作数或证据不足而隔离。
- 待生成组有十个完整单目标候选，其中两个与 signature_bodies 重叠。双方镜像共 260 组局面，含 20 组空目标对照。两次进程重放一致。九个入口在非空目标上同时出现允许与拒绝。另一个只在空目标下拒绝，保留 no_signal。两处临时目标覆写已还原。查询结果依赖推断的符号，不证明正常出牌或整卡效果。

## 双目标缺口

11 个入口使用共享方法 158。十处能追踪到方法 27 寻找可选第二目标，以及明确给出第二目标时调用本地双参数方法的两种路径。九个外层分支完整，一个是多选入口的局部分支，共 58 条结果路径。寻找候选时查询结果仍携带第一目标，直接检查目标对时携带第二目标。另一个入口没有唯一的方法 27 调用。

pair_library 记录相同构建的共享方法证据。cards[id].dual 保存出口、目标槽、局部函数依赖及缺失位置。41 处局部调用仍无可靠符号，跨对象回调名也未确认。双目标只保留结构记录，全部禁止执行。
