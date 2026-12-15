# 反制补充对照

在临时目录中重编译已锁定的独立 KLink 源码，运行付费激活、取消退款及未激活对照。只读取原环境。局面使用带抽牌效果的匿名出牌者、双方可区分的高费手牌或多名随机候选单位。原来的 reaction 记录、空返回提示和本地调用诊断均保留。

接入时传入本次重编译的反制程序及可执行依赖、输出点证明、全卡记录和同批次静态池。

    from kards_rules.reaction_contexts import context_info, observe
    signature = context_info(home)["context_sha256"]
    groups = observe(programs, proofs, home, seed, helpers,
                     rows=by_id, catalog=pool_result, targets=names)

默认仅抽取 programs 中已编译且原 reaction 未通过的反制。显式指定 targets 时，缺失源程序会留下拒绝记录。每组保留 baseline 摘要、samples、observed、accepted 和 accepted_count。取 accepted 的单个样本查看 settlement 和 experiment，分别对应实际差异、重复试验及验证证据。失败组有独立 issue，原样本不会被覆盖。

同一场景先运行两次不替换缺失标量的对照，再按低值、高值、低值重放。只有当前程序的缺失输出没有被读取、两种干预路径相同且有反制本身以外的可回读结算才可标黄。生成和转换另查当前版本静态字段、实际对象编号和输出槽。随机操作逐项重算有序候选、随机流和受影响实例。直接从激活列表派发与普通事件订阅分开记录。

固定批次 27198077-76766ce12fb8d54eb5d4 的 22 张原未通过反制，在种子 27198077 及 1 下分别检查 78 个局面。各有 36 个有效触发对照，35 个结算通过，涉及 20 张卡。9 个随机局面的选中实例均随种子改变。另 2 张分别缺衍生单位触发名证据和全池递归选择证据。一个多重回调局面仍拒绝。结果只说明本次离线局面，所有样本的 output_verified、eligible 和 ok 均为假。

从项目根目录运行回归检查

    python -X utf8 -B -m unittest discover -s tests/kards_rules -p "test_reaction*.py" -v
