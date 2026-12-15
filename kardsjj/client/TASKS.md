# 本机离线回归检查

双击项目根目录的 [Check-KardsJJ.cmd](../Check-KardsJJ.cmd) 即可检查一次。窗口显示四项结果后等待按键。任务会按顺序运行 Python 客户端测试、前端类型检查、前端离线测试和构建文件检查。代码改动后重新检查请使用 `restart`。

## 暂停和恢复

在项目根目录另外打开 PowerShell，按需执行一条命令。

| 需要的操作 | 命令 |
| --- | --- |
| 当前一项结束后暂停 | `.\Check-KardsJJ.cmd pause` |
| 查看最近进度 | `.\Check-KardsJJ.cmd status` |
| 继续未通过或未执行的检查 | `.\Check-KardsJJ.cmd resume` |
| 从第一项重新检查 | `.\Check-KardsJJ.cmd restart` |

默认进度与每次检查的日志保存在 `data/tracker/queue/`。可直接创建空文件 `data/tracker/queue/PAUSE` 请求暂停。使用 `resume` 会清除暂停标记。需要从头检查时先移除暂停标记，随后运行 `restart`。同一目录一次只允许一个队列。窗口意外关闭后，下一次恢复会从未保存成功的检查重新开始。

某项失败时继续运行其余独立检查，日志会保留。Python 有跳过用例时会标明“存在跳过项”，例如本机缺少指定的 KLink 内核。进程退出码 0 表示成功，1 表示未全部通过，2 表示暂停。命令行需要立即返回时可用 `.\Check-KardsJJ.cmd run`。

## 检查范围

- Python 使用 `python -X utf8 -B -m unittest discover -s client -t .`。只运行客户端测试，KLink 测试使用临时目录和本机已有内核。
- 前端使用 `replay-ui/node_modules/.bin` 中已有的 `tsc.cmd -p tsconfig.app.json` 和 `vitest.cmd run --config vite.tracker.config.ts`，避开旧桥接配置。
- 构建检查只读取 `client/dist/tracker.html` 和其中实际引用的脚本、样式。不会重建界面、安装依赖、启动游戏或设置常驻任务。

单独验证队列控制时，运行 `python -X utf8 -B -m unittest -v client.test_tasks`。完整试跑可把 `--test-dir output\queue-check` 加在命令末尾。暂停、恢复和查看进度也应使用相同的测试目录，避免影响正式进度。
