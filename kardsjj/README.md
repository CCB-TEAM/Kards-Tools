# KardsJJ · 本机记牌、复盘与 AI 训练

该分支保留仓库根目录的 Kards-Tools。KardsJJ 的入口、源码和命令都在本目录。先看[操作说明](client/README.md)和[对战规格](docs/KardsJJ-battle-spec.md)。

**战斗代码暂不支持全卡。** 代码房可带预备卡，仍须持有组内卡牌。缺卡或卡组失效时不能用该组开局，代码房失败后不转公开匹配。离线训练可使用[日波自残测试牌表](client/offline/jp-pl.txt)，不会写入账号收藏。

## 从源码启动

在 Windows 上准备 Git、Python 3.12、Node.js 22.12 或更高版本及 Rust MSVC 工具链。独立后台还需 uv。用 PowerShell 完整克隆此分支，保留 Git 历史。仅下载源码 ZIP 会缺少准备脚本需要的 Git 对象。

```powershell
git clone --branch kardsjj https://github.com/CCB-TEAM/Kards-Tools.git
Set-Location Kards-Tools/kardsjj
python -X utf8 -B prepare_sources.py
Push-Location replay-ui
npm.cmd ci --ignore-scripts
.\node_modules\.bin\tsc.cmd -b
.\node_modules\.bin\vite.cmd build --config vite.tracker.config.ts
Pop-Location
cargo build --release --locked --manifest-path client/offline/Cargo.toml --target-dir data/offline-core/target
.\Start-KardsJJ.cmd
```

打开「对局库 → 播放示例」，或在「对战大厅 → 本机练习」试用日波自残。准备脚本从上游提交 `5d47571cb8055ec32ba1a6d43094b5a59a369c45` 提取对应源码，写入本目录下的 `data/offline-core` 和 `data/kardstool-local`。已有源码不一致时会停止并保留原件。

## 可选的后台与接管验证

在本目录运行。检查使用隔离账号数据和模拟对局。选牌测试依赖后台构建生成的路由表，应在构建后运行。

```powershell
uv sync --project data/kardstool-local/console-v2 --frozen --no-install-project --python 3.12
python -X utf8 -B -m client.admin.build
python -X utf8 -B -m unittest client.test_matching
cargo fetch --locked --manifest-path data/offline-core/source/core/Cargo.toml
python -X utf8 -B -m client.control.build
$python = ".\data\kardstool-local\console-v2\.venv\Scripts\python.exe"
& $python -X utf8 -B -m client.admin.check
& $python -X utf8 -B -m client.control.check
& $python -X utf8 -B -m client.control.check --right
.\Start-KardsJJ-Admin-Demo.cmd
```

## 训练与测试

`models/` 保存已有策略和训练进度。准备脚本只复制策略供推理，保留本机已有策略。旧进度依赖原引擎指纹，重新编译后建议用新名字开始训练。

```powershell
python -X utf8 -B -m client.offline.train --deck-file client/offline/jp-pl.txt --name jp-pl-study --games 24 --tests 8
Push-Location replay-ui
.\node_modules\.bin\vitest.cmd run --config vite.tracker.config.ts src/tracker
Pop-Location
```

本分支不包含账号、私人对局、游戏图片、旧蓝图缓存或编译产物。图片缺失时部分卡面和外观不完整。可按[本地素材说明](assets/tracker-ui/README.md)配置有权使用的文件。完整 Python 和前端回归还需要 `assets/collection/`、`replay-ui/public/cards/` 的本机图片及 `evidence/` 下的旧版回放测试样本。上面的基础检查无需这些资料。

## 使用范围

请分别阅读[仓库许可证](../LICENSE)、[内核许可证](../core/LICENSE)和[第三方权利说明](../core/README.md)。内核仅用于许可范围内的本机非商业研究、测试与开发，不可据此搭建公共服务或替代官方服务。

Required Notice: Copyright (C) 2026 CCB-TEAM
