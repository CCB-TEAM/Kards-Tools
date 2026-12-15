# 离线事件对照

此模块只读独立 KLink 的已核对源码，在临时目录编译。输入是已明确提交的规则程序和依赖，不启动客户端。结果只代表离线局面中的观察，所有行均保留 `experimental=true` 和 `eligible=false`。

在项目根目录运行回归测试。

```powershell
python -B -X utf8 tests/kards_rules/test_kernel.py EventSceneTests
```

在脚本中传入重新编译的 `programs` 和明确卡名。每种场景单独创建局面，保持相同种子。

```python
from kards_rules.event_scenes import probe_event_scene, scenes_for

event = "OnEndOfTurn"
for scene in ("reference", *scenes_for(event, programs[name])):
    row, = probe_event_scene([name], programs, event=event, scene=scene)
```

## 读数边界

- `reference` 使用原固定局面。`after_entry` 先由真实内核分派入场方法 3，`after_play` 先从手牌正常出牌。前置选择、目标缺失、未知程序或回调未命中都会单独报告。另有在手、对方回合、出指令、出空军等局面。
- `setupBefore → sceneBefore` 包含前置过程。检查 `setupEntry`、`setupSteps`、`setupHandProgram`、`setupCalls`、`setupWarnings`、`setupUnimplemented`、`setupUnsupportedOps`、`setupFaults`、`setupMissingDependencies` 和 `setupUnverifiedDependencies`。所有前置异常也保留在全程诊断中。
- `before → after` 只包围目标事件的真实指令执行。`changedCards` 记录实例变化，普通出牌扣费、移区及回合开始补费等窗口外行为均被排除。对照使用固定局面和实际前置过程，没有替换目标程序。
- `setupCounters` 与 `changedCounters` 各自记录卡牌内部字段的类型和旧值、新值。它们单独变化时不会自动判定可见效果。
- `mode="baseline"` 保留原返回行为。其余试验模式需要独立审查函数证据和前后重放。未知分支、未解决的选择、缺少生成对象或多个重入窗口均不能计为完整规则。
