# KARDS Tools (`kards-tools`)

本地 KARDS 账号工作台与多账号管理工具：
- **后端本体**：UV Python + FastAPI（原生 `winreg` 读写 `HKCU\SOFTWARE\Kards`，Windows DPAPI + AES-256-GCM 加密存储本地凭证）
- **前端界面**：Node.js + Vite + React + TypeScript + Tailwind CSS v4 + Sonner

## 核心功能

1. **当前账号工作台**：查看本机激活账号的资产（金币/钻石/粉尘/门票/天梯星）、五国等级与生涯统计，一键领取商店免费商品、每日任务奖励、军需箱、主战国等级奖励，开启卡包、复制卡组码、兑换码兑换。
2. **脚本与批量自动化**：内置「一键领取商店免费」「一键日常收菜」「多账号批量兑换码」，并自动扫描 `scripts/*.py` 自定义 Python 脚本（注入已鉴权的 `ScriptContext`）。
3. **多账号与一键换号**：多账号集中管理与资产总览，支持配置游戏路径实现一键「关闭游戏 → 写入注册表 → 重启 KARDS」，以及邮箱绑定/切换。
4. **备份与跨机迁移**：自动创建注册表历史快照并支持一键还原；支持设置迁移密码导出/导入 `.kards-vault` 加密文件。

## 2.0 控制台

Windows 发布包已包含构建后的页面和挂机引擎。关闭旧服务后，在原目录双击 `启动kards-tools.bat`。浏览器打开 http://127.0.0.1:3939/ 。本地安装仍需 Python 3.11+ 或 uv。首次安装依赖可能需要联网。开发环境可使用下方命令重新构建。

- 原有账号库、密钥、会话、历史和设置仍在 `data`，也支持原来的 `KARDS_TOOLS_DATA_DIR`。主题保存在浏览器内，沿用原地址和浏览器即可读取。请勿混用多份服务写入同一数据目录。
- 新增的 `console.sqlite3` 保存分组、领取计划、兑换码、待处理队列及成功记录。旧版加密迁移文件只迁移账号。迁移控制台信息时先停服务，再另外复制此数据库及对应账号库。请妥善保管数据目录。
- 账号管理支持多组筛选、跨页勾选和自定义显示列。分组筛选只改变可见行，点击“全选筛选结果”后才会加入已选范围。切换功能前检查已选数量，特别留意筛选外的账号。
- 单个新建时勾选云端注册才会立即创建游戏账号。导入旧号、本地生成凭证均不会触发新号自动兑换。兑换码的截止日含当天，以服务所在机器的日期为准。永久表示本地不设截止日，游戏服务器决定能否领取。
- 定时领取默认为每 4 小时一次。动态组每次都重新计算成员，固定名单只跟随选中的账号 ID。服务运行时关闭网页不影响调度。服务停机期间不执行，重启后每个错过的计划最多补一次。同账号的待领取请求合并，暂停或删除计划不撤销已经入队的任务。查看任务中心确认实际结果。
- 挂机时长留空为不限，从取得运行名额开始计时。默认到期后打完当前对局再停。立即停止会请求中断当前操作。后台同时最多 24 个挂机账号，脚本与领取最多 12 个并发执行。重启服务不会重新开启挂机或自动重跑中断的自定义脚本。
- 回退前停止服务。还原旧版程序和前端后保留数据目录，旧版忽略新增数据库。密钥与加密账号库应成对保留。

## 源码目录

| 目录 | 内容 |
|---|---|
| `kards_tools/` | FastAPI、账号库、调度、挂机及断线恢复 |
| `web/` | React 控制台、观战页面及界面素材 |
| [core/](core/README.md) | 独立 Rust 工作区，包含对局规则、卡牌定义、AI、回放与 Blueprint VM |
| `tools/` | 本地构建工具 |
| `scripts/` | 内置脚本和离线回放诊断 |
| `tests/` | Python 回归测试 |

## 从源码启动

需要 Python 3.11+、uv、Node.js 22 和 Rust stable。Windows 上请安装 MSVC C++ 构建工具。以下命令在仓库根目录执行。

```sh
uv sync --locked
npm --prefix web ci
npm --prefix web run build
uv run python tools/build_engine.py
uv run kards-tools
```

构建脚本先在临时目录中验证引擎能独立启动，再安装到 `bin/`。更新引擎前请先停掉挂机进程。以后可以直接使用 Windows 启动脚本或 `./start.sh`。默认地址为 http://127.0.0.1:3939 。

源码不预置 API Key。需要时请在设置页填写 X-Api-Key。已有加密账号库中的配置仍然有效。

## 人机挂机与排查

普通对局使用本仓库构建的 `bin/kards-afk-engine.exe`（其他平台无扩展名）。无需启动 fyserver、安装游戏客户端或提供外部卡表。可以用 `KARDS_AFK_ENGINE` 指定兼容 `--afk-bridge` 的程序。

挂机端通过标准输入输出调用引擎。动作出现偏差时先尝试局部重放，必要时拉取重连历史并重建状态。相同历史仍然无法通过校验时，保留错误并执行原有异常结算。逐局日志位于 `data/afk_logs/`，跟随 `KARDS_TOOLS_DATA_DIR`。包含回放输入的失败日志可以在本地检查。

```sh
uv run python scripts/trace_afk_replay.py <日志路径>
uv run python -m unittest discover -s tests -q
cargo test --manifest-path core/Cargo.toml --release --workspace --locked
```

请勿提交账号库、密钥、数据库、个人日志、原始对局、备份或发布包。运行数据在根目录 `data/`，可分发的静态配置在 `kards_tools/data/` 和 `core/engine/data/`。

## 许可

根目录保留 [AGPL-3.0 许可文本](LICENSE)。独立进程 [core/](core/) 保留上游 [fyserver Noncommercial Source License](core/LICENSE) 及其声明。KARDS 名称、卡牌和游戏素材归原权利人所有。
