# Download and build the WeChat 4.2.2.8 HTTP hook from upstream (AGPL-3.0, not bundled here).
# Output: ..\wechat-4.2.2.8-hook\build\weixin_api_4.2.2.8_noauth.exe
param(
    [string]$Python = "python",
    [string]$Zig = "",
    [switch]$Force
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dest = Join-Path $root "wechat-4.2.2.8-hook"
$repoZip = "https://codeload.github.com/aouyyy/xiaoxiong-wechat-4.2.2.8hook/zip/refs/heads/main"

function Find-BuildRoot([string]$dir) {
    if (Test-Path (Join-Path $dir "src\main.cpp")) { return $dir }
    $inner = Get-ChildItem $dir -Recurse -Filter "*.zip" -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match "4\.2\.2\.8" } | Select-Object -First 1
    if ($inner) {
        $ext = Join-Path $dir "_inner"
        Expand-Archive $inner.FullName $ext -Force
        $sub = Get-ChildItem $ext -Directory | Select-Object -First 1
        if ($sub -and (Test-Path (Join-Path $sub.FullName "src\main.cpp"))) { return $sub.FullName }
    }
    return $null
}

if ($Force -and (Test-Path $dest)) { Remove-Item $dest -Recurse -Force }

$buildRoot = $null
if ((Test-Path (Join-Path $dest "build.ps1")) -and (Test-Path (Join-Path $dest "src\main.cpp"))) {
    $buildRoot = $dest
}

if (-not $buildRoot) {
    Write-Host "[*] downloading upstream source..."
    $tmpZip = Join-Path $env:TEMP ("wchook-" + [guid]::NewGuid().ToString("N") + ".zip")
    $tmpDir = Join-Path $env:TEMP ("wchook-" + [guid]::NewGuid().ToString("N"))
    Invoke-WebRequest -Uri $repoZip -OutFile $tmpZip -UseBasicParsing -TimeoutSec 180
    Expand-Archive $tmpZip $tmpDir -Force
    $outer = Get-ChildItem $tmpDir -Directory | Select-Object -First 1
    $srcRoot = Find-BuildRoot $outer.FullName
    if (-not $srcRoot) { throw "cannot locate build.ps1/src/main.cpp in upstream archive" }
    if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Copy-Item (Join-Path $srcRoot "*") $dest -Recurse -Force
    # Keep upstream license/readme next to the source for AGPL-3.0 notice compliance.
    foreach ($n in @("LICENSE", "LICENSE.md", "README.md")) {
        $f = Join-Path $outer.FullName $n
        if (Test-Path $f) { Copy-Item $f (Join-Path $dest ("UPSTREAM_" + $n)) -Force }
    }
    Remove-Item $tmpZip -Force -ErrorAction SilentlyContinue
    Remove-Item $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
    $buildRoot = $dest
}

if (-not $Zig) {
    try {
        $out = & $Python -c "import ziglang, os; print(os.path.join(os.path.dirname(ziglang.__file__), 'zig.exe'))" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { $Zig = ($out | Select-Object -First 1).Trim() }
    } catch {}
    if (-not $Zig -or -not (Test-Path $Zig)) {
        $cmd = Get-Command zig.exe -ErrorAction SilentlyContinue
        if ($cmd) { $Zig = $cmd.Source }
    }
    if (-not $Zig -or -not (Test-Path $Zig)) {
        Write-Host "[*] installing ziglang via pip..."
        & $Python -m pip install ziglang --quiet
        $out = & $Python -c "import ziglang, os; print(os.path.join(os.path.dirname(ziglang.__file__), 'zig.exe'))"
        $Zig = ($out | Select-Object -First 1).Trim()
    }
}

if (-not $Zig -or -not (Test-Path $Zig)) { throw "zig.exe not found; pass -Zig or install ziglang" }
Write-Host "[*] zig: $Zig"

$env:ZIG = $Zig
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $buildRoot "build.ps1")
if ($LASTEXITCODE -ne 0) { throw "build failed ($LASTEXITCODE)" }

$exe = Join-Path $buildRoot "build\weixin_api_4.2.2.8_noauth.exe"
if (-not (Test-Path $exe)) { throw "build output not found: $exe" }
Write-Host "[+] built: $exe"
