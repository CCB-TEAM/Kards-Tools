# 原生调用签名候选

适用于 Steam 构建 27198077 的明文负导入 0x1c 和 0x68。每张牌单独读取其调用位置、变量所有者、赋值目标与下一处静态引用。负导入编号和局部变量名编号分属两个范围，均不跨卡复用。程序不会启动游戏、读取进程、写入客户端或执行推测的规则。

## 使用

在项目根目录运行下列 Python 代码，观察完整报告或只指定一张卡。编号键只在单条记录内有效。

~~~python
import sys
sys.path.insert(0, "scripts")
from kards_rules import inventory, native_signatures as api, storage

run = storage.read(storage.DATA / "latest.json")["run_id"]
report = storage.read(storage.DATA / "27198077" / run / "report.json")
rows = {r["id"]: r for r in report["cards"] if r.get("official_id")}
key = "card_event_air_raid"
proof = api.inspect_report(report, targets=[key])
item = dict(rows[key], steam_build=proof["source"]["steam_build"])
hints = api.bindings(proof, item, inventory.read_record(item))
print(proof["summary"], sorted(hints))
~~~

默认目标是有本地程序、尚未生成或编译的官网卡。显式 targets 会把指定卡从全部参照中移除，即使它本来能编译。观察函数仍需完整身份清单以核对来源。队列可复用现有内核索引和辅助声明，调用 observe(cards, catalog, helpers, index=index, targets=targets)。输入摘要由 input_summary 生成。批次接入已核验整份 proof_sha256 后，可以对单卡用 reconstruct 重建同一份提示。bindings 会另外复查实际安装的库摘要、卡片内容和调用位置。

每个提示含有候选名、接收库、显式出参 outputs、独立的赋值标志 assignment、站点 sites 和局部名 locals。参数编号从零开始，赋值结果在 locals 里的 parameter 为 None。变量按函数、局部名编号与序号定位，序号 0 保留原名，序号 n 大于 0 时追加下划线和 n 减一。next_pc 表示按程序位置看到的下一次引用，不承诺运行时可以到达。consensus_outputs 仅表示可匹配参照的出参标注相同，空列表与未知值 None 含义不同。

## 约束与反例

- 参照只接受当前客户端重新编译、通过程序摘要核对的独立样本。整卡逐次留出之外，另将重复调用结构组同时留出。每次移除相应记录的标签、类型、拼写、形状和导入顺序证据。
- 默认暴露循环结构、类型唯一、局部名称顺序和导入顺序交集三种候选。负导入先后关系至少需要两张其他卡支持且无相反观察。多个候选间使用成对约束，无法证明词典完备。整个次序矛盾时只允许独立识别的循环。邻居、接收对象或后续读取只形成额外条件候选，须显式传入 allow_context=True。
- 每个名字与识别方法的组合至少需要两张独立卡支持，并在两种留出中都没有错误且通过变量、出参和接收库核对。历史上出现过把 BooleanOR 认成 BooleanAND、把 IsLocatedInHand 认成 IsLocatedOnBoard 的情形。validation.counterexamples 保留实测错误和输出不一致的记录。
- getHasGameplayTag 有两种大小写及冲突的出参标注。Map_Find 变元 2 及 Split 变元 2、3 使用额外生成变量，不能仅绑定普通赋值结果。此类调用保持阻断。所有输出均为离线推断，既不升级整卡也不自动执行。

## 构建 27198077 的离线复核

5eb74a2c 批次含 1,448 张编译卡，1,435 张可作为参照。131 张原缺口中 128 张使用这些导入，共 1,758 次。853 次为默认结构候选，80 次为可选条件候选，1,693 次具有出参位置共识。完整候选涉及 116 张卡的 921 个局部输出。仅 4 张的此类调用全部获得候选，仍需核对其余入口和依赖。

将同一批数据在内存中重新编译后，graph_deltas 另恢复 9 张。1,457 张编译卡仍只有 1,435 张参与学习。剩余 122 张共 1,591 次调用，814 次默认候选、72 次条件候选，1,570 次具有出参位置共识。比例随目标和基线变化。

两次验证各有 12,842 次出参位置共识与参照相符。逐卡留出中三类默认识别共命中 7,136 次方法名，未观察到错名，其中 92 次有拼写、出参或额外变量问题。弱条件路径原始识别共错 56 次，重复结构留出共错 58 次。通过留出只说明与现有参照一致，仍可能存在未收录的原生方法。

运行测试

~~~powershell
python -X utf8 -B -m unittest discover -s tests/kards_rules -p 'test_native_signatures.py' -v
~~~
