# Start Weixin (if needed) and the 4.2.2.8 HTTP hook (if needed), then attach to the
# current main Weixin process and enable auto red packet grabbing (32012).
# Intended for a logon scheduled task; can also be run manually.
param(
    [string]$HookExe = "",
    [int]$Port = 8981,
    [string]$LogFile = ""
)
$ErrorActionPreference = "SilentlyContinue"
if (-not $LogFile) { $LogFile = Join-Path (Split-Path -Parent $PSScriptRoot) "logs\wechat-hook-runtime.log" }
$logDir = Split-Path -Parent $LogFile
if ($logDir -and -not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }

function Write-Log([string]$msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
    try { Add-Content -Path $LogFile -Value $line -Encoding UTF8 } catch {}
}

function Invoke-WxApi([int]$type, $data = $null) {
    if ($null -ne $data) {
        $body = @{ type = $type; data = $data } | ConvertTo-Json -Compress -Depth 8
    } else {
        $body = @{ type = $type } | ConvertTo-Json -Compress
    }
    return Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api" -Method Post `
        -ContentType "application/json" -Body $body -TimeoutSec 20
}

function Find-WeixinExe {
    foreach ($p in @(
        "C:\Program Files\Tencent\Weixin\Weixin.exe",
        "C:\Program Files (x86)\Tencent\Weixin\Weixin.exe",
        "D:\Program Files\Tencent\Weixin\Weixin.exe"
    )) { if (Test-Path $p) { return $p } }
    return $null
}

function Get-WeixinMainPid {
    $p = Get-CimInstance Win32_Process -Filter "Name='Weixin.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -notmatch '--type=' } |
        Select-Object -First 1
    if ($p) { return [int]$p.ProcessId }
    return 0
}

function Resolve-HookExe {
    if ($HookExe -and (Test-Path $HookExe)) { return (Resolve-Path $HookExe).Path }
    $cands = @(
        (Join-Path $PSScriptRoot "..\wechat-4.2.2.8-hook\build\weixin_api_4.2.2.8_noauth.exe"),
        (Join-Path $PSScriptRoot "..\vendor\wechat-4.2.2.8-hook\build\weixin_api_4.2.2.8_noauth.exe"),
        (Join-Path $PSScriptRoot "..\weixin_api_4.2.2.8_noauth.exe")
    )
    foreach ($c in $cands) { if (Test-Path $c) { return (Resolve-Path $c).Path } }
    return $null
}

Write-Log "=== start-wechat-hook ==="

$hook = Resolve-HookExe
if (-not $hook) {
    Write-Log "hook exe not found; run tools/build-wechat-hook.ps1 first"
    exit 1
}

# 1. Ensure the Weixin main process is running
$wpid = Get-WeixinMainPid
if ($wpid -le 0) {
    $exe = Find-WeixinExe
    if ($exe) {
        Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe)
        Write-Log "started Weixin: $exe"
        Start-Sleep -Seconds 12
        $wpid = Get-WeixinMainPid
    }
}
if ($wpid -le 0) {
    Write-Log "Weixin main process not found; abort"
    exit 1
}
Write-Log "Weixin main pid=$wpid"

# 2. Ensure the hook process is running
$hookProc = Get-Process -Name "weixin_api_4.2.2.8_noauth" -ErrorAction SilentlyContinue
if (-not $hookProc) {
    $hookDir = Split-Path $hook
    Start-Process -FilePath $hook -ArgumentList "--port", "$Port" `
        -WorkingDirectory $hookDir -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $hookDir "hook-stdout.log") `
        -RedirectStandardError (Join-Path $hookDir "hook-stderr.log")
    Write-Log "started hook: $hook"
    Start-Sleep -Seconds 2
}

# 3. Wait for the API
$ready = $false
for ($i = 0; $i -lt 20; $i++) {
    try {
        $null = Invoke-WxApi 90001
        $ready = $true
        break
    } catch {
        Start-Sleep -Milliseconds 500
    }
}
if (-not $ready) {
    Write-Log "hook API not ready on port $Port"
    exit 1
}

# 4. Attach to the current main process (re-attach after a client restart)
try {
    $null = Invoke-WxApi 10002 @{ pid = $wpid }
    Write-Log "attach ok pid=$wpid"
} catch {
    Write-Log ("attach failed: " + $_.Exception.Message)
}

# 5. Enable auto red packet
try {
    $r = Invoke-WxApi 32012 @{ enable = 1 }
    Write-Log ("auto_redpacket enabled: " + ($r.data | ConvertTo-Json -Compress))
} catch {
    Write-Log ("enable auto_redpacket failed: " + $_.Exception.Message)
}

Write-Log "done"
