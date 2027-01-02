# 后续计划（Backlog）

> 2027-01-01 记录；同日完成第一批（版本监测与自动适配）。

## 1. 客户端版本监测与规则自动适配（已完成）

脚本：`tools/version_monitor.py`；测试：`tools/test_version_monitor.py`（8 项）。

### QQ
- [x] 读取 `QQNT\versions\config.json` 的 `curVersion` 识别当前版本目录。
- [x] 检测 `QQNT.dll` 文件校验补丁状态（`patched` / `unpatched` / `unknown` / `missing`）。
- [x] `--apply`：QQ 未运行时自动备份并打补丁；为当前及已解压的新版本目录自动配置 LiteLoader 入口（`package.json` + `app_launcher/LiteLoader.js`，先备份 `package.json.bak-versionmonitor`）。
- [x] 检测待安装更新包（`versions\*.zip`，如 `9.9.28-46928-9.9.30-48762.zip`）与非当前版本目录并告警。
- [x] 当前版本 `QQNT.dll` 特征不匹配时：自动在 LiteLoader `disabled_plugins` 禁用插件、插件配置 `enabled=false` 并告警；恢复后自动重新启用。
- [x] QQ 运行时发现未打补丁会告警并等待 QQ 关闭后修补（不尝试改被锁文件）。
- [x] 修复 QQ 9.9.38-55723 自动更新后的“文件已损坏”：新版本 QQNT.dll 未打补丁时不再写入 LiteLoader 入口，已应用的入口自动回退；QQ 关闭后自动修补并恢复入口。
- [x] LiteLoader `store.js` 的 `fs.Dirent.path` 兼容修补（改为 `dirent.parentPath ?? dirent.path`），并纳入监测脚本自动检测/修补；残留的无 `QQNT.dll` 旧版本目录单独报告。

### 微信
- [x] 读取 `Weixin.exe` 与活跃版本目录 `Weixin.dll` 文件版本；检测多余的新版本目录。
- [x] 版本不在支持列表（4.2.1.52 / 4.2.1.53 / 4.2.2.8，可用 `--supported-wechat` 指定）时：`--apply` 下调用 `32012` 关闭自动抢红包、结束 hook 进程、禁用 `WeChatRedPacketHook` 计划任务并告警。
- [x] 版本恢复受支持后：`--apply` 下重新启用并运行 `WeChatRedPacketHook`（自动接管 + 开启 `32012`）。
- [x] 查询 hook API `90001`（`attached`）与计划任务状态（兼容中文系统“就绪/已禁用”等本地化文本）。

## 2. 执行方式（已接入）
- 计划任务 `RedPacketVersionMonitor`：登录时 + 每 30 分钟运行 `pythonw.exe "tools\version_monitor.py" --apply`，最高权限。
- 日志：`logs/version_monitor.log`；状态/快照：`%LOCALAPPDATA%\RedPacketAssistant\monitor_state.json`、`last_report.json`。
- 安全默认：只读检查需显式加 `--apply` 才改动；发现异常先停用插件/自动抢红包，不盲目应用未知偏移。

## 3. 后续可做（未开始）
- [ ] 待更新 zip 未解压时无法预打补丁：可在新版本首次启动前解包并打补丁（需先确认更新包格式与校验）。
- [ ] 更新包出现时的通知（弹窗/推送），当前仅写日志。
- [ ] 微信 hook 上游适配新版本后，自动下载/更新 hook 构建。
- [ ] 为 QQNT 文件校验特征提供版本库（按 QQNT 版本记录已验证的偏移位置）。
