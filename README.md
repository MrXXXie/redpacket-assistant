# 自动抢红包助手（QQ / 微信）

> ⚠️ 使用前请先阅读 [docs/SECURITY.md](docs/SECURITY.md)：本项目涉及对 QQNT / PC 微信客户端的非官方修改与自动化操作，存在明确的账号风控与封号风险；仅供学习研究与自用测试。

一套本地运行、自动领取 QQ 群红包与微信群红包的工具集，包含多个可独立部署的组件以及部署脚本。

## 组件

| 组件 | 目录 | 平台 | 原理 | 备注 |
| --- | --- | --- | --- | --- |
| QQ PC 插件 | `qq-litelloader/` | QQNT（Windows / macOS / Linux） | LiteLoaderQQNT 插件，订阅 `nodeIKernelMsgListener/onRecvMsg`，收到 `elementType=9` 红包后调用原生 `nodeIKernelMsgService/grabRedBag` | 需安装 LiteLoaderQQNT 并修补客户端文件校验（见部署文档） |
| QQ NapCat 插件 | `qq-napcat/` | NapCat | 插件监听 `onmessage`，提取 `walletElement`，调用 `ctx.core.context.session.getMsgService().grabRedBag` | 已包含 `dist/index.js` 构建产物，也可 `npm run build` |
| 微信 PC 服务（vxhook 协议） | `wechat-vxhook/` | PC 微信（vxhook / 类似 HTTP hook） | 接收 `type=20001` 消息回调或轮询 `61004`，解析红包 XML，调用 `type=80003` 领取 | 需要外部 vxhook 后端；含离线单元测试 |
| 微信 4.2.2.8 hook 集成 | 不随仓库分发，见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | PC 微信 4.2.2.8 x64 | 使用上游 [aouyyy/xiaoxiong-wechat-4.2.2.8hook](https://github.com/aouyyy/xiaoxiong-wechat-4.2.2.8hook) 的 HTTP API（`/api`，`type=32012` 自动抢红包） | 上游为 **AGPL-3.0**，由 `tools/build-wechat-hook.ps1` 下载并编译 |
| Android 无障碍脚本 | `android-autojs/snatch.js` | 微信 / QQ Android | Auto.js 6：通知监听 + 无障碍点击红包和「開/开/拆红包」 | 兜底方案，依赖界面文案 |
| 工具脚本 | `tools/` | Windows | `version_monitor.py`（QQ/微信版本监测与自动适配）、`patch_qqnt.py`（QQNT 文件校验补丁）、`build-wechat-hook.ps1`（拉取并编译微信 hook）、`start-wechat-hook.ps1`（启动 + 接管 + 开启自动抢红包，供计划任务调用） | — |
| 文档 | `docs/` | — | 安全与封号风险说明、通用部署指南 | — |

## 快速开始

- QQ（LiteLoader）：按 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) 将 `qq-litelloader/` 放入 LiteLoaderQQNT 的 `plugins/` 目录并重启 QQ；设置界面可调整延迟、白名单、防检测暂停等。
- QQ（NapCat）：把 `qq-napcat/` 放入 NapCat 插件目录；主人指令 `#红包 状态`。
- 微信（vxhook）：`cd wechat-vxhook && python server.py --config config.json`（参考 `config.example.json`）。
- 微信（4.2.2.8 hook）：`powershell -ExecutionPolicy Bypass -File tools/build-wechat-hook.ps1`，再运行生成的 `weixin_api_4.2.2.8_noauth.exe --port 8981`；`tools/start-wechat-hook.ps1` 可一键接管并开启 `32012`。
- Android：把 `android-autojs/snatch.js` 导入 Auto.js 6 运行。
- 版本监测：`python tools/version_monitor.py --apply`（QQ/微信自动更新后的补丁、LiteLoader 入口、微信 hook 支持列表检查与自动启停），详见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

详细步骤、配置项与回滚方法见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

## 已验证版本（2027-01-02）

- QQNT `9.9.38-55723` + LiteLoaderQQNT `1.4.1`（`store.js` 已修补 `fs.Dirent.path` → `dirent.parentPath ?? dirent.path` 兼容新版 Node）+ `qq-litelloader` 插件
- PC 微信 `4.2.2.8` x64 + `weixin_api_4.2.2.8_noauth.exe`（`32012` 自动抢红包）。微信自动更新到未适配版本（如 `4.2.2.16`）时，`tools/version_monitor.py` 会自动关闭 `32012`、结束 hook 并禁用 `WeChatRedPacketHook`；需按 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) 回滚到 `4.2.2.8`
- 运行日志写入 `logs/`（不纳入仓库）；状态与快照在 `%LOCALAPPDATA%\RedPacketAssistant\`

## 关键配置速览

- QQ 插件（`qq-litelloader/src/main.js` 默认值，可在设置界面修改）：`randomDelay`（默认 true，30–200ms）、`delayMinMs`/`delayMaxMs`、`whitelistGroups`/`blacklistGroups`、`skipSelf`、`pauseOnCent`、`thanks`、`notifySelf`。
- 微信 vxhook 服务：`callback_token`、`allowed_chats`、`delay_min_ms`/`delay_max_ms`、`notify_only`、`dedupe_max_entries`。
- 微信 hook：`32012` 开启/关闭自动抢红包；`32010` 查询红包、`32011` 领取。

## 目录结构

```
.
├─ README.md
├─ LICENSE                 MIT（本项目自有代码）
├─ THIRD_PARTY.md          第三方组件许可证说明
├─ .gitignore
├─ docs/
│  ├─ SECURITY.md          安全与封号风险评估
│  └─ DEPLOYMENT.md        通用部署指南
├─ qq-litelloader/         LiteLoaderQQNT 插件
├─ qq-napcat/              NapCat 插件（TypeScript，含 dist）
├─ wechat-vxhook/          PC 微信 vxhook 协议服务（Python 标准库）
├─ android-autojs/         Auto.js 脚本
└─ tools/
   ├─ version_monitor.py   QQ/微信版本监测与自动适配
   ├─ test_version_monitor.py
   ├─ patch_qqnt.py        QQNT 文件校验补丁（按偏移特征修改）
   ├─ build-wechat-hook.ps1
   └─ start-wechat-hook.ps1
```

`wechat-4.2.2.8-hook/`（第三方 AGPL 源码与编译产物）仅保留在本地，不纳入本仓库。运行日志在 `logs/`（不纳入仓库）。

## 验证

- `python wechat-vxhook/server.py --selftest`、`python -m unittest discover -s wechat-vxhook -p "test_server.py"`：15 项测试通过。
- `python -m unittest discover -s tools -p "test_version_monitor.py"`：10 项测试通过。
- `node --check`：`qq-litelloader/src/*.js`、`android-autojs/snatch.js`、`qq-napcat/dist/index.js` 通过。
- `npx tsc`（`qq-napcat/`）构建通过。

## 许可证

- 本项目自有代码：MIT，见 [LICENSE](LICENSE)。
- 第三方组件：见 [THIRD_PARTY.md](THIRD_PARTY.md)。微信 4.2.2.8 hook 上游为 AGPL-3.0，不在本仓库内分发，需通过脚本从上游获取并遵守其许可证。
