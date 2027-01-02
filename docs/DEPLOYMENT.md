# 部署指南（Windows）

> 仅在你有权测试的机器和账号上操作。部署前请阅读 [SECURITY.md](SECURITY.md)。

## 0. 前置条件

- Windows 10 / 11 x64，管理员权限
- Python 3.10+（用于 `wechat-vxhook`、`tools/patch_qqnt.py`、单元测试）
- Node.js 18+（仅重建 `qq-napcat` 时需要）
- Zig（`pip install ziglang`，仅编译微信 hook 时需要）
- QQNT（Windows 版）或 NapCat
- PC 微信 **4.2.2.8 x64**（微信 hook 的偏移只校准了 4.2.1.52 / 4.2.1.53 / 4.2.2.8）

## 1. QQ：LiteLoaderQQNT + 插件

### 1.1 安装 LiteLoaderQQNT

1. 安装与你 QQ 版本匹配的 [LiteLoaderQQNT](https://github.com/LiteLoaderQQNT/LiteLoaderQQNT)（验证过 1.4.1 与 QQNT `9.9.28-46928`），解压到例如：
   `C:\Program Files\Tencent\QQNT\LiteLoaderQQNT`
2. 修改 QQ 启动入口（以 `9.9.28-46928` 为例，路径为
   `C:\Program Files\Tencent\QQNT\versions\9.9.28-46928\resources\app`）：
   - 先备份 `package.json` 为 `package.json.bak`；
   - 创建目录 `app_launcher`，并在其中创建 `LiteLoader.js`，内容：
     ```js
     require(String.raw`C:\Program Files\Tencent\QQNT\LiteLoaderQQNT\src\main.js`);
     ```
   - 把 `package.json` 的 `"main"` 改为 `"./app_launcher/LiteLoader.js"`。

### 1.2 绕过 QQNT 文件校验

> LiteLoader 1.4.1 在 Windows 新版 QQNT 上需要绕过文件完整性检查。旧版公开的 `dbghelp.dll` DllHijack（1.1.2，2024 年发布）在 QQ `9.9.28-46928` 上实测不兼容（QQ 启动即退出），不要使用。

使用本项目脚本：

```powershell
# 自动查找 QQNT\versions\*\QQNT.dll 并修补，原始文件备份为 QQNT.dll.bak-liteloader
python tools/patch_qqnt.py
# 指定 DLL：
python tools/patch_qqnt.py --dll "C:\Program Files\Tencent\QQNT\versions\9.9.28-46928\QQNT.dll"
# 恢复原文件：
python tools/patch_qqnt.py --restore --dll "...\QQNT.dll"
```

脚本做的事（仅适用于匹配的特征）：
- 在 `QQNT.dll` 中查找 x64 字节序列
  `48 89 CE 48 8B 11 4C 8B 41 08 49 29 D0 48 8B 49 18 E8`
  （对应文件校验函数里对 `memcmp` 的调用）；
- 将末尾 `E8 rel32`（5 字节 `call`）改为 `B8 01 00 00 00`（`mov eax, 1`），使校验恒通过；
- 找不到特征或版本不匹配时脚本以退出码 2 结束，不会盲目改文件。

> 仅建议在离线/测试环境验证成功后再正常使用。QQ 更新后新版本的 `QQNT.dll` 需要重新确认特征。

### 1.3 安装插件

1. 把 `qq-litelloader/` 整个目录复制到
   `<LiteLoaderQQNT>\plugins\grab_redbag_pro\`。
2. 完全退出并重启 QQ。
3. 打开 QQ 设置 → 插件设置页「自动抢红包助手 Pro」，或直接编辑
   `<LiteLoaderQQNT>\data\grab_redbag_pro\config.json`。
4. 日志中过滤 `[GrabRedBag]` 查看订阅与领取结果。

回滚：恢复 `package.json` 与 `QQNT.dll.bak-liteloader`，删除 `app_launcher\LiteLoader.js`、`LiteLoaderQQNT\`，重启 QQ。

### 1.4 QQ 自动更新后的兼容事项（9.9.38+）

- **“文件已损坏”原因**：QQ 自动更新出新版本（如 `9.9.38-55723`）后，新版本目录的 `QQNT.dll` 还没有打校验补丁；如果此时已经把 `package.json` 的 `main` 改成了 LiteLoader 入口，QQ 的完整性校验就会失败并提示“文件已损坏”。
- **正确顺序**：先关闭 QQ → 对新版本 `QQNT.dll` 打补丁（`python tools\patch_qqnt.py --dll <新版本\QQNT.dll>` 或运行 `python tools\version_monitor.py --apply`）→ 再写入 LiteLoader 入口 → 启动 QQ。监视器已按此顺序执行：未打补丁且 QQ 运行中时只会告警并回退 LiteLoader 入口，QQ 关闭后自动修补并恢复入口。
- **LiteLoader 与新版 Node 的兼容**：QQ 9.9.38 内置的 Node 已移除 `fs.Dirent.path`，LiteLoader 1.4.1 的 `src/main/store.js` 需要把 `dirent.path` 改为 `dirent.parentPath ?? dirent.path`（否则启动时报 `The "path" argument must be of type string. Received undefined`）。本机已修补并备份 `store.js.bak-qq938`，`tools/version_monitor.py --apply` 也会自动检测并修补该处（备份名为 `store.js.bak-versionmonitor`）。
- **核对命令**：`python tools/version_monitor.py` 应显示 `dll=patched entry_ok=True`；如为 `unpatched`，关闭 QQ 后运行 `--apply`。

## 2. QQ：NapCat 插件（可选）

```powershell
cd qq-napcat
npm install
npm run build          # 生成 dist/index.js
```

把整个 `qq-napcat` 目录（含 `dist/`）放入 NapCat 插件目录后重启 NapCat。需要 NapCat 版本暴露 `ctx.core.context.session.getMsgService().grabRedBag`；指令见源码 `#红包 状态`。

## 3. 微信：4.2.2.8 HTTP hook

> 上游 [aouyyy/xiaoxiong-wechat-4.2.2.8hook](https://github.com/aouyyy/xiaoxiong-wechat-4.2.2.8hook) 采用 **AGPL-3.0**。本仓库不内嵌其源码/二进制，`tools/build-wechat-hook.ps1` 仅从上游拉取并在本地编译。

### 3.1 安装微信 4.2.2.8

1. 获取微信 4.2.2.8 x64 安装包（大小 259,696,368 字节，SHA256
   `86278f093c0dd2f9c4845fc97f896c3c56e135bece08937088235a171a742cf5`），安装到默认路径
   `C:\Program Files\Tencent\Weixin`。
2. 备用方法（若静默安装报错）：用 `7zr.exe` 解包安装包，把其中的 `4.2.2.8\` 目录复制到
   `C:\Program Files\Tencent\Weixin\4.2.2.8\`，并把根目录的 `Weixin.exe`、`Uninstall.exe` 替换（先备份旧文件）。

### 3.2 构建 hook

```powershell
# 需要 Python 与 ziglang（pip install ziglang）
powershell -ExecutionPolicy Bypass -File tools/build-wechat-hook.ps1
# 产物：wechat-4.2.2.8-hook\build\weixin_api_4.2.2.8_noauth.exe
```

### 3.3 运行与接管

```powershell
# 启动 HTTP 服务（默认 127.0.0.1:8981）
.\wechat-4.2.2.8-hook\build\weixin_api_4.2.2.8_noauth.exe --port 8981
```

接口为 `POST http://127.0.0.1:8981/api`，请求体 `{"type": <编号>, "data": {...}}`，响应 `{"type":..., "msg":"ok", "data":...}`：

| type | 作用 | data |
| --- | --- | --- |
| `10001` | 枚举微信进程 | — |
| `10002` | 接管指定主进程 | `{"pid": 1234}` |
| `10006` | 当前登录账号信息 | — |
| `32010` | 红包详情预览（不领取） | `{"content": "<msg>...</msg>"}` 或 `nativeurl` 等 |
| `32011` | 领取红包 | 同上 |
| `32012` | 自动抢红包开关 | `{"enable": 1}` / `{"enable": 0}` |
| `90001` | 指标（`attached` 等） | — |

快速命令（PowerShell）：

```powershell
$api = "http://127.0.0.1:8981/api"
function WxApi($type, $data = $null) {
  $b = if ($null -ne $data) { @{ type = $type; data = $data } | ConvertTo-Json -Compress } else { @{ type = $type } | ConvertTo-Json -Compress }
  Invoke-RestMethod -Uri $api -Method Post -ContentType "application/json" -Body $b -TimeoutSec 20
}
WxApi 10002 @{ pid = (Get-CimInstance Win32_Process -Filter "Name='Weixin.exe'" | Where-Object { $_.CommandLine -notmatch '--type=' } | Select-Object -First 1).ProcessId }
WxApi 32012 @{ enable = 1 }
```

### 3.4 开机自启（可选）

`tools/start-wechat-hook.ps1` 会：检测/启动微信主进程 → 若 hook 未运行则启动 → 等待 API 就绪 → `10002` 接管当前主进程 → `32012` 开启自动抢红包。支持参数 `-HookExe`、`-Port`、`-LogFile`。

注册登录任务（管理员 PowerShell）：

```powershell
$script = (Resolve-Path ".\tools\start-wechat-hook.ps1").Path
$action = New-ScheduledTaskAction -Execute "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" `
  -Argument ("-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"" + $script + "`"")
$trigger = New-ScheduledTaskTrigger -AtLogOn
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName "WeChatRedPacketHook" -Action $action -Trigger $trigger -Principal $principal -Force
```

停止/删除：

```powershell
Stop-ScheduledTask -TaskName WeChatRedPacketHook -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName WeChatRedPacketHook -Confirm:$false
Get-Process weixin_api_4.2.2.8_noauth -ErrorAction SilentlyContinue | Stop-Process -Force
```

回滚微信版本：恢复根目录备份的 `Weixin.exe` / `Uninstall.exe` 后删除 `4.2.2.8\` 目录，重启微信。

## 4. 微信：vxhook 协议服务（替代方案）

适用于已运行 vxhook / 兼容 HTTP hook（`type=20001/80003/61004`）的环境：

```powershell
cd wechat-vxhook
Copy-Item config.example.json config.json   # 按需修改
python server.py --config config.json
python server.py --config config.json --dry-run   # 只识别不领取
python server.py --selftest
python -m unittest discover -p "test_server.py"
```

- 回调地址：`POST http://127.0.0.1:19099/wx/callback`（只接受 `Content-Type: application/json`）。
- 配置 `callback_token` 后，回调需带 `X-Callback-Token` 头或 `?token=`；`listen_host` 非回环地址时必须配置 token。
- 健康检查：`GET /health`（配置 token 时同样需鉴权）。
- 识别规则：`msgtype=49`，`appmsg/type=2001` 或含 `<wcpayinfo>`；领取调用 `type=80003`。

## 5. Android：Auto.js 6

1. 安装 Auto.js 6，开启无障碍服务与通知读取权限。
2. 导入 `android-autojs/snatch.js` 并运行。
3. 顶部 `CONFIG` 可调：`enableWechat`、`enableQQ`、`scanIntervalMs`、`afterClickDelayMs`、`excludeKeywords`、随机延迟。

## 7. 版本监测与自动适配

`tools/version_monitor.py` 监测 QQNT / 微信客户端版本并在 `--apply` 下自动适配规则：

```powershell
python tools\version_monitor.py             # 只读检查（默认）
python tools\version_monitor.py --json      # 输出 JSON 报告
python tools\version_monitor.py --apply     # 执行自动适配
python -m unittest discover -s tools -p "test_version_monitor.py"
```

| 对象 | 检查 | `--apply` 自动处理 |
| --- | --- | --- |
| QQNT | `versions\config.json` 的 `curVersion`、版本目录、`QQNT.dll` 补丁状态、LiteLoader 入口、待安装 zip（如 `9.9.28-46928-9.9.30-48762.zip`） | QQ 未运行时修补 `QQNT.dll`（先备份）、为新版本目录写入 LiteLoader 入口；特征不匹配时在 LiteLoader `disabled_plugins` 停用插件并告警，恢复后自动启用 |
| 微信 | `Weixin.exe` / 活跃 `Weixin.dll` 版本、是否在支持列表、较新版本目录、hook 进程/API/计划任务状态 | 版本不受支持时关闭 `32012`、结束 hook、禁用 `WeChatRedPacketHook` 并告警；恢复受支持后重新启用并运行该任务 |

日志写到 `logs/version_monitor.log`，状态与最近报告在 `%LOCALAPPDATA%\RedPacketAssistant\`。默认只读，只有 `--apply` 才改动文件/进程/任务。

建议注册登录 + 每 30 分钟运行的计划任务（管理员 PowerShell）：

```powershell
$script = (Resolve-Path ".\tools\version_monitor.py").Path
$action = New-ScheduledTaskAction -Execute "pythonw.exe" -Argument ('"' + $script + '" --apply')
$trigger1 = New-ScheduledTaskTrigger -AtLogOn
$trigger2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 30)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName "RedPacketVersionMonitor" -Action $action -Trigger $trigger1,$trigger2 -Principal $principal -Force
```

## 8. 常见问题

- **QQ 启动即退出**：通常是 `QQNT.dll` 未修补或包版本不匹配；恢复 `package.json` 后再运行 `python tools/patch_qqnt.py`，确认输出 `verify bytes: b8 01 00 00 00 OK`。
- **QQ 插件没生效**：检查 `LiteLoaderQQNT\data\grab_redbag_pro\config.json` 是否生成；查看 QQ 日志中是否有 `[GrabRedBag]` 输出。
- **微信 10001 返回空列表**：直接按主进程 PID 调用 `10002` 即可；主进程是命令行中不带 `--type=` 的那个 `Weixin.exe`。
- **微信更新后 hook 失效**：hook 只校准 4.2.1.52 / 4.2.1.53 / 4.2.2.8；更新到其他版本（例如 4.2.2.16）时监测脚本会自动关闭 `32012`、结束 hook 并禁用 `WeChatRedPacketHook`。恢复方法：关闭微信 → 把新版目录改名（如 `4.2.2.16.bak-...`，避免启动器选中）→ 用 7zr 解包保存的 `weixin_4.2.2.8.exe`，把其中的 `4.2.2.8\` 目录和根目录 `Weixin.exe`、`Uninstall.exe` 复制回安装目录覆盖 → 运行 `python tools\version_monitor.py --apply`（或等下一轮 30 分钟监测）自动重新启用并运行 `WeChatRedPacketHook`。
