# 独立事件和局部函数实验

本模块从当前构建的明文函数重建一个完整的事件入口，或一个完整的本地覆盖函数。允许两个签名来源提供标签，禁止从目标卡旧程序复制语句。生成的入口只供检查与隔离测试，不会装入正式模拟器。

## 调用

在项目根目录使用本机已核对的报告。

~~~python
import sys
sys.path.insert(0, "scripts")
from kards_rules import storage, shared_signatures, native_signatures, signature_bodies

run = storage.read(storage.DATA / "latest.json")["run_id"]
report = storage.read(storage.DATA / "27198077" / run / "report.json")
shared = shared_signatures.inspect_report(report)
native = native_signatures.inspect_report(report)
proof = signature_bodies.inspect_report(report, shared, native, include_programs=True)
print(proof["summary"])
~~~

队列可直接传入两份未裁剪的签名结果。observe(cards, catalog, shared_proof, native_proof, helpers, index=index) 接收已在内存中的索引和辅助函数证据。两份签名的目标集合、卡池、清单、训练程序摘要须一致。targets 可取两份目标的子集。即使只生成一张卡，训练仍排除原始集合的全部卡。run_trials=False 可只生成不运行。默认不在结果中保留临时程序，include_programs=True 会在 cards[id].entries[name].program 返回它。input_summary 和 totals 分别复核输入与计数。

## 核对方法

- 从目标函数原始地址、控制流栈、变量声明、局部接收者和每个参数独立生成。保留分支的两个出口。所有路径必须先写后读，局部函数的每个出口都要写完全部结果。跳过无入口名、调用不齐、未知循环、未知类型或受限适配的路径。
- 只有本地声明表、静态属性槽和字段宽度同时核实，才读出单一四字节数值默认值。复核基线的三个同布局参照均与原实例值一致。位置与位置编号的成对读取还要核对连续字段、旧位置返回名、原接收对象以及下一次移动是否实际消费这些返回值。
- 条件候选保留完整程序以便比较，暂不运行。两个结构明确的事件在私有临时目录中从独立 KLink 源码构建并执行。观察器记录原始返回值，不替换函数实现。程序显式传入两个目标，不证明选中它们或出牌本身合法。每组调用在独立进程重复核对。
- 整条链验证先从两类签名和入口训练中同时移除只依赖 GetOppositeSide、GetLocationCardBySide、DamageCard 的全部五张参照。两条完整入口共八条语句与事后对照逐字段一致，另外三张因事件名歧义保留缺口。此项只能检验可重建的样本。

## 实测边界

在 27198077 的 5eb74a2c 批次上，131 张待生成卡中 12 张共 13 个入口获得实验投影，其中 8 个为结构候选，5 个为条件候选。包含与既有独立实验重叠的入口，不能将 13 个入口计入整卡增量。

- 单目标和双目标选择在左右镜像及不同目标顺序下共 16 组。原始默认值为 2。只在内存里将实例值改为 3，实际扣除值随之改为 3。两种声明选项共覆盖四条控制分支边中的三条。缺失的布尔返回值在这些入口没有被读取，读取它会阻止执行。
- 两次连续变位共 12 组。同一对象 4 组位置不变，同排不同对象 4 组两次调用都返回成功但最终位置未变。跨排 4 组都改变了所属行，其中 2 组的行内序号不同于初始对位。结果按实际位置分别记录，不证明官服行为。

运行测试

~~~powershell
python -X utf8 -B -m unittest discover -s tests/kards_rules -p 'test_signature_bodies.py' -v
~~~
