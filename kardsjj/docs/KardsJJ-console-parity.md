# Kards-Tools 2.0 后台功能对照清单

2026-12-16 · [产品规格](KardsJJ-console-spec.md) · [原版固定版本](https://github.com/CCB-TEAM/Kards-Tools/tree/5d47571cb8055ec32ba1a6d43094b5a59a369c45)

对照本机同版本 app.py、routes.py、console.py 和上游 web/src。共 9 个导航页面、63 个业务接口，含版本查询，不计静态文件和框架自带文档。原接管版的网页包与 2.0 不匹配，不能用它判断分组、计划和观战能力。

“沿用”保留原版操作，“替换”打开新版模块，“扩展”保留入口并增加能力。页面能打开不代表对应业务已执行。“隔离”仅表示本机测试，未验证官服。

**当前进度** 9 个页面已打开，63 个方法与路径都通过了本机隔离调用。计数只表示请求通过统一入口到达对应处理函数，测试程序核对了响应。官服、真实注册表、真实账号和外部程序均未接入本轮验收。批量建号只验证请求交给模拟任务，未创建账号。第 51–53 项使用等待名额的任务，未尝试在对局中强制停止。

| 标记 | 实际验证范围 |
|---|---|
| 隔离 | 临时目录或内存数据，核验本地读写及响应 |
| 模拟 | 经过对应后台接口，外部服务、游戏、注册表写入或相关工作函数被替代 |
| 隔离队列 | 使用实际后台线程与测试账号，游戏传输由模拟器代替 |
| 临时包 | 用构造账号加密、预览、取消、确认及拒绝重复请求，无真实迁移 |

验证记录 · 账号管理 · 挂机中心 · 手动接管 · 角色收藏

## 页面与跨页面验收

| 范围 | 操作与预期 | 状态 |
|---|---|---|
| 原版外观 | 切换主题和导航位置，折叠菜单，刷新后保留 | 隔离 |
| 来源 | 默认原版，切换独立后台清空选择，来源断开不自动切换 | 隔离 |
| 账号管理 | 多组筛选、跨页勾选、列显隐和数量统计，核对批量对象 | 57 个隔离账号 · 确认范围 · 实际启动 |
| 当前账号 | 当前角色进入新版收藏、卡组、装备、表情编辑，持有校验生效 | 已验证角色档案入口，真实持有量待验 |
| 挂机中心 | 观战直达所选对局，手动接管与交还，其他席位不受影响 | 模拟席位 |
| 托管策略 | 单局默认、连续、限局、限时，手动结算后暂停默认、继续或结束 | 独立后台隔离通过 · 设置 · 进度 |
| 历史 | 对局日志、对应回放、行动分析、斩杀和漏斩，缺帧不伪造 | 独立后台公开回放与日志已验证，缺少完整规则状态时不提供分析 |
| 任务中心与脚本 | 进度、明细、失败信息与批量结果一致 | 已验 50% 等待、部分失败、保留进行中任务、脚本明细 |
| 计划与兑换码 | 计划状态、动态群组、有效期和已领取信息可核对 | 已验调度计算、去重和模拟领取，未开启定时执行 |
| 备份与迁移 | 加密账号库与计划、分组分别列明，迁移预览、取消与冲突处理 | 独立后台临时包通过，原版和旧进程仅提示范围 |
| 设置 | 游戏路径、进程、主题与后台选项，敏感配置不写入普通日志 | 主题、设置与密钥不回显已验，进程模拟，全部日志脱敏待审 |

## 接口逐项核对

| 编号 | 页面 | 功能 | 原版方法与路径 | 处理 | 验收 |
|---|---|---|---|---|---|
| 01 | 基础服务 | 核对版本 | `GET /api/version` | 沿用 | 隔离 |
| 02 | 基础服务 | 查看本机状态 | `GET /api/status` | 沿用 | 隔离 |
| 03 | 基础服务 | 检查服务配置 | `GET /api/server-config` | 沿用 | 模拟 |
| 04 | 当前账号 | 资源、等级、统计、卡组及任务 | `GET /api/current/overview` | 扩展 | 模拟 |
| 05 | 当前账号 | 领取军需箱 | `POST /api/current/claim-crate` | 沿用 | 模拟 |
| 06 | 当前账号 | 领取国家等级奖励 | `POST /api/current/claim-nation-reward` | 沿用 | 模拟 |
| 07 | 当前账号 | 完成日常任务 | `POST /api/current/missions/finish` | 沿用 | 模拟 |
| 08 | 当前账号 | 领取免费商店商品 | `POST /api/current/store/claim-free` | 沿用 | 模拟 |
| 09 | 当前账号 | 开启指定卡包 | `POST /api/current/packs/open` | 沿用 | 模拟 |
| 10 | 当前账号 | 开启全部卡包 | `POST /api/current/packs/open-all` | 沿用 | 模拟 |
| 11 | 当前账号 | 单账号兑换 | `POST /api/current/redeem` | 沿用 | 模拟 |
| 12 | 当前账号 | 跳过教程 | `POST /api/current/tutorials/skip-all` | 沿用 | 模拟 |
| 13 | 当前账号 | 领取登录奖励 | `POST /api/current/login-reward/claim` | 沿用 | 模拟 |
| 14 | 任务中心 | 查看任务列表 | `GET /api/tasks` | 沿用 | 隔离 |
| 15 | 任务中心 | 核对单个任务详情 | `GET /api/tasks/{task_id}` | 沿用 | 隔离 |
| 16 | 任务中心 | 清空任务记录 | `DELETE /api/tasks` | 沿用 | 隔离 |
| 17 | 脚本 | 批量领商店免费商品 | `POST /api/scripts/builtin/claim-free-store` | 沿用 | 模拟 |
| 18 | 脚本 | 批量日常任务 | `POST /api/scripts/builtin/daily-routine` | 沿用 | 模拟 |
| 19 | 脚本 | 批量兑换 | `POST /api/scripts/builtin/redeem-batch` | 沿用 | 模拟 |
| 20 | 脚本 | 批量跳过教程 | `POST /api/scripts/builtin/skip-tutorials` | 沿用 | 模拟 |
| 21 | 脚本 | 列出自定义脚本 | `GET /api/scripts/custom` | 沿用 | 隔离 |
| 22 | 脚本 | 运行选定脚本 | `POST /api/scripts/custom/run` | 沿用 | 隔离 |
| 23 | 账号管理 | 账号列表及资产 | `GET /api/accounts` | 沿用 | 隔离 |
| 24 | 账号管理 | 导入本机账号 | `POST /api/accounts/import-current` | 沿用 | 模拟 |
| 25 | 账号管理 | 单个添加 | `POST /api/accounts` | 沿用 | 隔离 |
| 26 | 账号管理 | 批量创建 | `POST /api/accounts/batch-create` | 沿用 | 模拟 |
| 27 | 账号管理 | 查看创建进度 | `GET /api/accounts/batch-create/status` | 沿用 | 隔离 |
| 28 | 账号管理 | 清空批量记录 | `POST /api/accounts/batch-create/clear` | 沿用 | 隔离 |
| 29 | 账号管理 | 生成本机凭据 | `POST /api/accounts/generate` | 沿用 | 模拟 |
| 30 | 账号管理 | 编辑账号 | `PATCH /api/accounts/{account_id}` | 沿用 | 隔离 |
| 31 | 账号管理 | 删除账号 | `DELETE /api/accounts/{account_id}` | 沿用 | 隔离 |
| 32 | 账号管理 | 刷新单个角色 | `POST /api/accounts/{account_id}/refresh` | 沿用 | 模拟 |
| 33 | 账号管理 | 刷新所选或全部 | `POST /api/accounts/refresh-all` | 沿用 | 模拟 |
| 34 | 账号管理 | 切换账号与可选重启 | `POST /api/accounts/{account_id}/switch` | 沿用 | 模拟 |
| 35 | 账号管理 | 绑定邮箱 | `POST /api/accounts/{account_id}/link-email` | 沿用 | 模拟 |
| 36 | 备份与迁移 | 查看本机备份 | `GET /api/backups` | 沿用 | 隔离 |
| 37 | 备份与迁移 | 立即备份 | `POST /api/backups/now` | 沿用 | 模拟 |
| 38 | 备份与迁移 | 还原指定备份 | `POST /api/backups/{backup_id}/restore` | 沿用 | 模拟 |
| 39 | 备份与迁移 | 删除指定备份 | `DELETE /api/backups/{backup_id}` | 沿用 | 隔离 |
| 40 | 备份与迁移 | 导出加密账号库 | `POST /api/vault/export` | 沿用 | 临时包 |
| 41 | 备份与迁移 | 导入加密账号库 | `POST /api/vault/import` | 沿用 | 临时包 |
| 42 | 设置 | 检测游戏路径 | `GET /api/process/detect-exe` | 沿用 | 模拟 |
| 43 | 设置 | 关闭游戏 | `POST /api/process/stop` | 沿用 | 模拟 |
| 44 | 设置 | 启动游戏 | `POST /api/process/launch` | 沿用 | 模拟 |
| 45 | 设置 | 读取设置 | `GET /api/settings` | 沿用 | 隔离 |
| 46 | 设置 | 保存设置 | `PATCH /api/settings` | 沿用 | 隔离 |
| 47 | 挂机中心 | 账号状态与已完成对局 | `GET /api/afk/dashboard` | 扩展 | 隔离队列 |
| 48 | 挂机中心 | 进入指定账号的新版战场 | `GET /api/afk/accounts/{account_id}/battle` | 替换 | 隔离队列 |
| 49 | 挂机中心 | 单账号选国、选牌、指定模式及代码房 | `POST /api/afk/accounts/{account_id}/start` | 扩展 | 隔离队列 · 启动 · 代码房 |
| 50 | 挂机中心 | 批量逐账号选牌、每局按预备卡转经典 | `POST /api/afk/batch-start` | 扩展 | 隔离队列 · 勾选 · 进度 |
| 51 | 挂机中心 | 停止单账号 | `POST /api/afk/accounts/{account_id}/stop` | 沿用 | 隔离队列 |
| 52 | 挂机中心 | 停止所选 | `POST /api/afk/batch-stop` | 沿用 | 隔离队列 |
| 53 | 挂机中心 | 全部停止 | `POST /api/afk/stop-all` | 沿用 | 隔离队列 |
| 54 | 挂机中心 | 清空已完成记录 | `DELETE /api/afk/matches` | 沿用 | 隔离队列 |
| 55 | 挂机中心 | 查看指定对局日志 | `GET /api/afk/logs/{log_file}` | 扩展 | 隔离队列 |
| 56 | 挂机中心 | 刷新账号资产 | `POST /api/afk/accounts/{account_id}/refresh-resources` | 沿用 | 模拟 |
| 57 | 账号管理 | 移动账号分组 | `POST /api/console/group` | 沿用 | 隔离 |
| 58 | 定时任务 | 新建固定名单或动态组计划 | `POST /api/console/plans` | 沿用 | 隔离 |
| 59 | 定时任务 | 暂停、恢复、删除计划 | `POST /api/console/plans/{plan_id}/{action}` | 沿用 | 隔离 |
| 60 | 兑换码 | 录入、启停和维护有效期 | `POST /api/console/codes` | 沿用 | 隔离 |
| 61 | 账号管理 | 角色改名 | `POST /api/console/rename/{account_id}` | 沿用 | 模拟 |
| 62 | 账号管理 | 读取分组、计划、兑换及排队状态 | `GET /api/console` | 沿用 | 隔离 |
| 63 | 兑换码 | 按账号查看已领取记录 | `GET /api/console/claims/{account_id}` | 沿用 | 隔离 |

原版加密包导出账号与设置，导入只应用账号。分组、计划、兑换和排队记录在所属后台的 console.sqlite3 中。独立后台的托管进度和公开回放也不在迁移包内。原版领取调度与挂机是两套任务，保存了计划不能视为运行过计划。
