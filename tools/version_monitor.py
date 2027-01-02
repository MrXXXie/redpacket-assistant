#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QQ / 微信客户端版本监测与规则自动适配（Windows，仅标准库）。

功能：
  1. QQNT：
     - 读取 `versions\\config.json` 的 `curVersion`，识别当前版本目录；
     - 检测 `QQNT.dll` 文件校验补丁状态（已补 / 未补 / 未知特征）；
     - --apply 时：QQ 未运行时自动备份并打补丁；为新版本目录自动配置
       LiteLoader 入口（package.json + app_launcher/LiteLoader.js）；
     - 检测待安装的更新包（`versions\\*.zip`）与新版本目录；
     - 当前版本 `QQNT.dll` 特征不匹配时自动停用插件并告警，恢复后自动启用。
  2. 微信（Weixin）：
     - 读取 `Weixin.exe` / 活跃版本目录 `Weixin.dll` 的文件版本；
     - 版本不在 hook 支持列表内时：--apply 下关闭 `32012` 自动抢红包、
       结束 hook 进程、禁用 `WeChatRedPacketHook` 计划任务并告警；
     - 版本恢复受支持后重新启用任务并运行（重新接管 + 开启自动抢红包）；
     - 检测多余的新版本目录。
  3. 输出：
     - 追加日志到 `logs/version_monitor.log`（项目根目录 logs/）；
     - 快照写入 `%LOCALAPPDATA%\\RedPacketAssistant\\last_report.json`；
     - 状态写入 `%LOCALAPPDATA%\\RedPacketAssistant\\monitor_state.json`。

用法：
    python tools/version_monitor.py            # 只读检查（默认，不改任何东西）
    python tools/version_monitor.py --json     # 输出 JSON 报告
    python tools/version_monitor.py --apply    # 执行自动适配（安全默认：异常先停用）
"""
import argparse
import csv
import ctypes
import ctypes.wintypes as wt
import io
import json
import mmap
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SIG = bytes.fromhex("4889CE488B114C8B41084929D0488B4918E8")
PATCH = bytes.fromhex("B801000000")
PATCHED = SIG[:-1] + PATCH
BACKUP_SUFFIX = ".bak-liteloader"
QQ_DIR_RE = re.compile(r"^\d+\.\d+\.\d+-\d+$")
QQ_ZIP_RE = re.compile(r"^(\d+\.\d+\.\d+-\d+)-(\d+\.\d+\.\d+-\d+)\.zip$")
WEIXIN_DIR_RE = re.compile(r"^\d+\.\d+\.\d+\.\d+$")
DEFAULT_WECHAT_SUPPORTED = ["4.2.1.52", "4.2.1.53", "4.2.2.8"]
DEFAULT_HOOK_API = "http://127.0.0.1:8981/api"
DEFAULT_HOOK_PROCESS = "weixin_api_4.2.2.8_noauth.exe"
DEFAULT_TASK_NAME = "WeChatRedPacketHook"
DEFAULT_SLUG = "grab_redbag_pro"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def ver_key(v):
    if not v:
        return ()
    return tuple(int(x) for x in re.findall(r"\d+", str(v)))


def state_dir():
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or "."
    d = Path(base) / "RedPacketAssistant"
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def write_json_atomic(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def run(cmd, timeout=20):
    try:
        r = subprocess.run(
            cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW
        )
        out = (r.stdout or b"").decode("mbcs", errors="replace")
        err = (r.stderr or b"").decode("mbcs", errors="replace")
        return r.returncode, out, err
    except Exception as e:  # noqa: BLE001
        return -1, "", str(e)


def get_file_version(path):
    """读取 PE 文件 VERSIONINFO 的固定版本号（4 段）。"""
    try:
        ver = ctypes.WinDLL("version", use_last_error=True)
        ver.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wt.DWORD
        ver.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p]
        ver.GetFileVersionInfoW.restype = wt.BOOL
        ver.VerQueryValueW.argtypes = [
            ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.UINT)
        ]
        ver.VerQueryValueW.restype = wt.BOOL
        size = ver.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
            return None
        p = ctypes.c_void_p()
        ln = wt.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(p), ctypes.byref(ln)):
            return None
        arr = ctypes.cast(p, ctypes.POINTER(wt.DWORD))
        ms, ls = arr[2], arr[3]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        return None


def is_process_running(image_name):
    code, out, _ = run(["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"])
    if code != 0:
        return False
    low = image_name.lower()
    for line in out.splitlines():
        s = line.strip()
        if s.startswith('"') and low in s.lower():
            return True
    return False


def kill_process(image_name):
    code, _, _ = run(["taskkill", "/IM", image_name, "/F"])
    return code == 0


def task_status(name):
    code, out, _ = run(["schtasks", "/Query", "/TN", name, "/FO", "CSV", "/NH"])
    if code != 0:
        return None
    try:
        row = next(csv.reader(io.StringIO(out)))
        return row[-1].strip() if row else None
    except Exception:
        return None


def task_is_disabled(status):
    """schtasks 的状态文本随系统语言变化（Ready / 就绪 / Disabled / 已禁用...）。"""
    if not status:
        return False
    s = status.strip().lower()
    return s in ("disabled", "已禁用", "禁用", "已停用", "停用") or "禁用" in status


def task_change(name, enable):
    flag = "/ENABLE" if enable else "/DISABLE"
    code, _, _ = run(["schtasks", "/Change", "/TN", name, flag])
    return code == 0


def task_run(name):
    code, _, _ = run(["schtasks", "/Run", "/TN", name])
    return code == 0


# --------------------------------------------------------------------------
# QQNT
# --------------------------------------------------------------------------
def find_qqnt_root(arg=None):
    cands = [arg] if arg else []
    cands += [
        os.environ.get("QQNT_ROOT", ""),
        r"C:\Program Files\Tencent\QQNT",
        r"C:\Program Files (x86)\Tencent\QQNT",
        r"D:\Program Files\Tencent\QQNT",
    ]
    for c in cands:
        if c and (Path(c) / "versions").exists():
            return Path(c)
    return None


def find_liteloader_root(qqnt_root, arg=None):
    cands = [arg] if arg else []
    env = os.environ.get("LITELOADERQQNT_PROFILE")
    if env:
        cands.append(os.path.join(env, "LiteLoaderQQNT"))
        cands.append(env)
    if qqnt_root:
        cands.append(str(qqnt_root / "LiteLoaderQQNT"))
        cands.append(str(qqnt_root / "LiteLoader"))
    for c in cands:
        if c and (Path(c) / "src" / "main.js").exists():
            return Path(c)
    return None


def classify_dll(path):
    p = Path(path)
    if not p.exists():
        return "missing"
    try:
        with open(p, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            if mm.find(PATCHED) >= 0:
                return "patched"
            if mm.find(SIG) >= 0:
                return "unpatched"
            return "unknown"
    except Exception:
        return "error"


def patch_dll(path):
    p = Path(path)
    if not p.exists():
        return False, "dll missing"
    try:
        with open(p, "rb") as f:
            data = bytearray(f.read())
    except PermissionError:
        return False, "file is locked (is QQ running?)"
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    if data.find(PATCHED) >= 0:
        return False, "already patched"
    idx = data.find(SIG)
    if idx < 0:
        return False, "signature not found"
    call_pos = idx + len(SIG) - 1
    if data[call_pos] != 0xE8:
        return False, f"unexpected byte 0x{data[call_pos]:02x} at 0x{call_pos:x}"
    bak = p.with_name(p.name + BACKUP_SUFFIX)
    if not bak.exists():
        try:
            shutil.copy2(p, bak)
        except Exception as e:  # noqa: BLE001
            return False, f"backup failed: {e}"
    data[call_pos:call_pos + 5] = PATCH
    tmp = p.with_name(p.name + ".patching")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, p)
    except Exception as e:  # noqa: BLE001
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        return False, f"write failed: {e}"
    if classify_dll(p) != "patched":
        return False, "verify failed"
    return True, f"patched at 0x{call_pos:x}"


def entry_state(version_dir, liteloader_root):
    app = Path(version_dir) / "resources" / "app"
    pkg_path = app / "package.json"
    launcher = app / "app_launcher" / "LiteLoader.js"
    main_js = Path(liteloader_root) / "src" / "main.js"
    if not pkg_path.exists() or not main_js.exists():
        return False, "missing package.json or LiteLoader main.js"
    pkg = read_json(pkg_path, None)
    if not isinstance(pkg, dict):
        return False, "package.json unreadable"
    want_main = "./app_launcher/LiteLoader.js"
    want_content = "require(String.raw`" + str(main_js) + "`);"
    ok = pkg.get("main") == want_main and launcher.exists() and \
        launcher.read_text(encoding="utf-8", errors="replace").strip() == want_content
    return ok, "ok" if ok else "LiteLoader entry not configured"


def apply_entry(version_dir, liteloader_root):
    app = Path(version_dir) / "resources" / "app"
    pkg_path = app / "package.json"
    launcher = app / "app_launcher" / "LiteLoader.js"
    main_js = Path(liteloader_root) / "src" / "main.js"
    if not pkg_path.exists() or not main_js.exists():
        return False, "missing package.json or LiteLoader main.js"
    pkg = read_json(pkg_path, None)
    if not isinstance(pkg, dict):
        return False, "package.json unreadable"
    ok, _ = entry_state(version_dir, liteloader_root)
    if ok:
        return False, "already configured"
    bak = pkg_path.with_name("package.json.bak-versionmonitor")
    if not bak.exists():
        try:
            shutil.copy2(pkg_path, bak)
        except Exception as e:  # noqa: BLE001
            return False, f"backup failed: {e}"
    try:
        launcher.parent.mkdir(parents=True, exist_ok=True)
        launcher.write_text("require(String.raw`" + str(main_js) + "`);\n", encoding="utf-8")
        pkg["main"] = "./app_launcher/LiteLoader.js"
        write_json_atomic(pkg_path, pkg)
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    ok2, _ = entry_state(version_dir, liteloader_root)
    return ok2, "entry updated" if ok2 else "entry verify failed"


def original_main(version_dir):
    """从备份中找出 LiteLoader 之前的原始 main 字段。"""
    app = Path(version_dir) / "resources" / "app"
    for name in ("package.json.bak-versionmonitor", "package.json.bak-liteloader"):
        p = app / name
        if p.exists():
            cfg = read_json(p, None)
            if isinstance(cfg, dict):
                main = cfg.get("main")
                if isinstance(main, str) and main and "LiteLoader" not in main:
                    return main
    return "./application.asar/app_launcher/index.js"


def revert_entry(version_dir, liteloader_root=None):
    """把 package.json 的 main 恢复为非 LiteLoader 入口。
    未打补丁（或特征未知）时改入口会让 QQ 报“文件已损坏”，先回退入口保证 QQ 能正常启动。"""
    app = Path(version_dir) / "resources" / "app"
    pkg_path = app / "package.json"
    if not pkg_path.exists():
        return False, "no package.json"
    pkg = read_json(pkg_path, None)
    if not isinstance(pkg, dict):
        return False, "package.json unreadable"
    want = original_main(version_dir)
    if pkg.get("main") == want:
        return False, "already original"
    pkg["main"] = want
    try:
        write_json_atomic(pkg_path, pkg)
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    return True, "reverted"


def ensure_liteloader_node_compat(liteloader_root, apply, alerts, applied):
    """LiteLoader 1.4.1 的 store.js 使用 fs.Dirent.path，新版 QQ 的 Node 已改为 parentPath。"""
    if not liteloader_root:
        return
    store = Path(liteloader_root) / "src" / "main" / "store.js"
    if not store.exists():
        return
    try:
        t = store.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return
    if "dirent.path" in t and "dirent.parentPath" not in t:
        alerts.append("LiteLoader store.js 使用已移除的 fs.Dirent.path，新版 QQ Node 下会启动报错")
        if apply:
            try:
                bak = store.with_name("store.js.bak-versionmonitor")
                if not bak.exists():
                    shutil.copy2(store, bak)
                t2 = t.replace(
                    'path.join(dirent.path, dirent.name, "manifest.json")',
                    'path.join(dirent.parentPath ?? dirent.path, dirent.name, "manifest.json")',
                )
                if t2 != t:
                    store.write_text(t2, encoding="utf-8")
                    applied.append("已修补 LiteLoader store.js 兼容 Dirent.parentPath")
            except Exception as e:  # noqa: BLE001
                alerts.append(f"修补 LiteLoader store.js 失败: {e}")


def list_qq_version_dirs(versions_dir):
    vd = Path(versions_dir)
    if not vd.exists():
        return []
    return sorted(
        [d for d in vd.iterdir() if d.is_dir() and QQ_DIR_RE.match(d.name)],
        key=lambda d: ver_key(d.name),
    )


def qq_pending_updates(versions_dir, cur_version):
    vd = Path(versions_dir)
    zips = []
    if vd.exists():
        for z in vd.glob("*.zip"):
            m = QQ_ZIP_RE.match(z.name)
            if not m:
                continue
            target = m.group(2)
            if target != cur_version:
                zips.append({"file": z.name, "target": target})
    dirs = []
    stale = []
    for d in list_qq_version_dirs(vd):
        if d.name == cur_version:
            continue
        if (d / "QQNT.dll").exists():
            dirs.append(d.name)
        else:
            stale.append(d.name)
    return {"zips": zips, "dirs": dirs, "stale_dirs": stale}


def liteloader_disabled(liteloader_root, slug):
    if not liteloader_root:
        return False
    p = Path(liteloader_root) / "data" / "LiteLoader" / "config.json"
    cfg = read_json(p, {})
    return slug in (cfg.get("disabled_plugins") or [])


def set_liteloader_disabled(liteloader_root, slug, disabled):
    if not liteloader_root:
        return False
    p = Path(liteloader_root) / "data" / "LiteLoader" / "config.json"
    cfg = read_json(p, {})
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.setdefault("enable_plugins", True)
    cfg.setdefault("disabled_plugins", [])
    cfg.setdefault("deleting_plugins", {})
    lst = list(cfg.get("disabled_plugins") or [])
    changed = False
    if disabled and slug not in lst:
        lst.append(slug)
        changed = True
    if not disabled and slug in lst:
        lst = [s for s in lst if s != slug]
        changed = True
    if changed:
        cfg["disabled_plugins"] = lst
        try:
            write_json_atomic(p, cfg)
        except Exception:
            return False
    return changed


def plugin_config_enabled(liteloader_root, slug):
    if not liteloader_root:
        return None
    p = Path(liteloader_root) / "data" / slug / "config.json"
    if not p.exists():
        return None
    cfg = read_json(p, None)
    if isinstance(cfg, dict):
        return bool(cfg.get("enabled", True))
    return None


def set_plugin_enabled(liteloader_root, slug, enabled):
    if not liteloader_root:
        return False
    p = Path(liteloader_root) / "data" / slug / "config.json"
    if not p.exists():
        return False
    cfg = read_json(p, None)
    if not isinstance(cfg, dict):
        return False
    if bool(cfg.get("enabled", True)) == enabled:
        return False
    cfg["enabled"] = enabled
    try:
        write_json_atomic(p, cfg)
    except Exception:
        return False
    return True


def check_qq(cfg, apply, state, alerts, applied):
    qq = {"root": None, "cur_version": None, "active_dir": None, "dll_state": None,
          "pending": None, "running": False, "plugin": {}, "versions": []}
    root = find_qqnt_root(cfg.qqnt_root)
    if not root:
        alerts.append("未找到 QQNT 安装目录")
        return qq
    qq["root"] = str(root)
    versions_dir = root / "versions"
    vcfg = read_json(versions_dir / "config.json", {})
    cur = vcfg.get("curVersion") or ""
    dirs = list_qq_version_dirs(versions_dir)
    qq["versions"] = [d.name for d in dirs]
    if not cur and dirs:
        cur = dirs[-1].name
    qq["cur_version"] = cur
    active = versions_dir / cur if cur else None
    if not active or not active.exists():
        active = dirs[-1] if dirs else None
        if active:
            qq["cur_version"] = active.name
    qq["active_dir"] = str(active) if active else None
    qq["pending"] = qq_pending_updates(versions_dir, qq["cur_version"])
    qq["ready_version"] = vcfg.get("readyVersion") or ""

    if qq["pending"]["zips"]:
        alerts.append(
            "QQ 已下载待安装更新包: " + ", ".join(
                f"{z['file']} -> {z['target']}" for z in qq["pending"]["zips"])
        )
    if qq["pending"]["dirs"]:
        alerts.append("检测到非当前 QQ 版本目录: " + ", ".join(qq["pending"]["dirs"]))
    if qq["pending"].get("stale_dirs"):
        alerts.append("检测到残留 QQ 版本目录（缺少 QQNT.dll）: " + ", ".join(qq["pending"]["stale_dirs"]))

    qq["running"] = is_process_running("QQ.exe")
    qq_running = qq["running"]

    liteloader_root = find_liteloader_root(root, cfg.liteloader_root)
    qq["liteloader"] = str(liteloader_root) if liteloader_root else None
    slug = cfg.slug
    plugin_dir = (liteloader_root / "plugins" / slug) if liteloader_root else None
    qq["plugin"] = {
        "dir_present": bool(plugin_dir and (plugin_dir / "manifest.json").exists()),
        "disabled_in_liteloader": liteloader_disabled(liteloader_root, slug),
        "enabled_in_config": plugin_config_enabled(liteloader_root, slug),
    }

    if not active:
        alerts.append("未找到任何 QQNT 版本目录")
        return qq

    # --- 当前版本：状态 / 自动适配 ---
    dll = active / "QQNT.dll"
    state_before = classify_dll(dll)
    entry_ok, entry_msg = entry_state(active, liteloader_root) if liteloader_root else (False, "LiteLoader 不存在")
    qq["entry_ok"] = entry_ok
    qq["dll_state_before"] = state_before
    ensure_liteloader_node_compat(liteloader_root, apply, alerts, applied)

    if state_before in ("unknown", "missing"):
        alerts.append(f"QQ {qq['cur_version']} 的 QQNT.dll 特征不匹配（{state_before}），无法自动修补")
        if apply:
            changed = set_liteloader_disabled(liteloader_root, slug, True)
            if set_plugin_enabled(liteloader_root, slug, False):
                changed = True
            if changed:
                applied.append("因 QQNT.dll 不匹配，已停用 QQ 抢红包插件")
            if entry_ok:
                ok, msg = revert_entry(active, liteloader_root)
                if ok:
                    applied.append(f"QQ {qq['cur_version']} 未打补丁，已回退 LiteLoader 入口（{msg}）")
            state["qq_disabled_by_monitor"] = True
        qq["monitor_disabled"] = bool(state.get("qq_disabled_by_monitor"))
        qq["dll_state"] = state_before
        entry_ok_after, _ = entry_state(active, liteloader_root) if liteloader_root else (False, "")
        qq["entry_ok"] = entry_ok_after
    else:
        if state_before == "unpatched":
            if qq_running:
                alerts.append("QQ 正在运行且当前版本未打补丁；关闭 QQ 后监视器会自动修补")
                # 未打补丁却改了 LiteLoader 入口会让 QQ 报“文件已损坏”，先回退入口保证 QQ 能启动
                if apply and entry_ok:
                    ok, msg = revert_entry(active, liteloader_root)
                    if ok:
                        applied.append(f"QQ {qq['cur_version']} 未打补丁，已回退 LiteLoader 入口（关闭 QQ 后自动修补并恢复）")
            elif apply:
                ok, msg = patch_dll(dll)
                applied.append(f"QQ {qq['cur_version']} QQNT.dll: {msg}")
                if not ok:
                    alerts.append(f"修补 QQNT.dll 失败: {msg}")

        # 只有在 QQNT.dll 已打补丁时才配置 LiteLoader 入口
        state_mid = classify_dll(dll)
        if state_mid == "patched":
            if liteloader_root:
                eok, emsg = entry_state(active, liteloader_root)
                if not eok:
                    if apply:
                        ok, msg = apply_entry(active, liteloader_root)
                        applied.append(f"QQ {qq['cur_version']} LiteLoader 入口: {msg}")
                        if not ok:
                            alerts.append(f"配置 LiteLoader 入口失败: {msg}")
                    else:
                        alerts.append(f"QQ {qq['cur_version']} 的 LiteLoader 入口未配置（{emsg}）")
            else:
                alerts.append("未找到 LiteLoaderQQNT（src/main.js），无法配置入口")

        state_after = classify_dll(dll)
        qq["dll_state"] = state_after
        entry_ok_after, _ = entry_state(active, liteloader_root) if liteloader_root else (False, "")
        qq["entry_ok"] = entry_ok_after

        if state_after == "patched" and entry_ok_after and qq["plugin"]["dir_present"]:
            if state.get("qq_disabled_by_monitor") and apply and not qq_running:
                c1 = set_liteloader_disabled(liteloader_root, slug, False)
                c2 = set_plugin_enabled(liteloader_root, slug, True)
                if c1 or c2:
                    applied.append("QQ 恢复正常，已重新启用 QQ 抢红包插件")
                state["qq_disabled_by_monitor"] = False
            qq["monitor_disabled"] = bool(state.get("qq_disabled_by_monitor"))
        else:
            qq["monitor_disabled"] = bool(state.get("qq_disabled_by_monitor"))
            if state_after == "patched" and not qq["plugin"]["dir_present"]:
                alerts.append("QQ 插件目录不存在: " + str(plugin_dir))

    # --- 待安装的新版本目录（若已解压）：同样修补/配置 ---
    pending_dir_states = {}
    for name in qq["pending"]["dirs"]:
        pdir = versions_dir / name
        if not pdir.is_dir():
            continue
        pdll = pdir / "QQNT.dll"
        st = classify_dll(pdll)
        pinfo = {"dll_state": st}
        if st in ("unknown", "missing"):
            alerts.append(f"新版本目录 {name} 的 QQNT.dll 特征不匹配（{st}）")
        elif st == "unpatched":
            if qq_running:
                alerts.append(f"新版本目录 {name} 未打补丁；QQ 关闭后监视器会自动修补")
                eok, _ = entry_state(pdir, liteloader_root) if liteloader_root else (False, "")
                if apply and eok:
                    ok, msg = revert_entry(pdir, liteloader_root)
                    if ok:
                        applied.append(f"新版本目录 {name} 未打补丁，已回退 LiteLoader 入口")
            elif apply:
                ok, msg = patch_dll(pdll)
                applied.append(f"待更新版本 {name} QQNT.dll: {msg}")
                pinfo["dll_state"] = classify_dll(pdll)
                if not ok:
                    alerts.append(f"修补待更新版本 {name} QQNT.dll 失败: {msg}")
        if liteloader_root and pinfo.get("dll_state", st) == "patched":
            eok, _ = entry_state(pdir, liteloader_root)
            if not eok:
                if apply and not qq_running:
                    ok, msg = apply_entry(pdir, liteloader_root)
                    applied.append(f"待更新版本 {name} LiteLoader 入口: {msg}")
                pinfo["entry_ok"] = entry_state(pdir, liteloader_root)[0]
            else:
                pinfo["entry_ok"] = True
        pending_dir_states[name] = pinfo
    qq["pending_dirs"] = pending_dir_states
    return qq


# --------------------------------------------------------------------------
# 微信
# --------------------------------------------------------------------------
def find_weixin_root(arg=None):
    cands = [arg] if arg else []
    cands += [
        os.environ.get("WEIXIN_ROOT", ""),
        r"C:\Program Files\Tencent\Weixin",
        r"C:\Program Files (x86)\Tencent\Weixin",
        r"D:\Program Files\Tencent\Weixin",
    ]
    for c in cands:
        if c and (Path(c) / "Weixin.exe").exists():
            return Path(c)
    return None


def weixin_version_info(root):
    root = Path(root)
    exe = root / "Weixin.exe"
    exe_ver = get_file_version(exe) if exe.exists() else None
    dirs = []
    for d in root.iterdir() if root.exists() else []:
        if d.is_dir() and WEIXIN_DIR_RE.match(d.name):
            dll = d / "Weixin.dll"
            dirs.append({
                "name": d.name,
                "dll_version": get_file_version(dll) if dll.exists() else None,
                "has_dll": dll.exists(),
            })
    dirs.sort(key=lambda x: ver_key(x["name"]))
    active = None
    for d in dirs:
        if exe_ver and d["name"] == exe_ver:
            active = d
            break
    if active is None and dirs:
        active = dirs[-1]
    newer = [d["name"] for d in dirs if active and ver_key(d["name"]) > ver_key(active["name"])]
    return {"exe_version": exe_ver, "active": active, "dirs": dirs, "newer_dirs": newer}


def hook_api_call(api_url, typ, data=None, timeout=8):
    payload = {"type": typ}
    if data is not None:
        payload["data"] = data
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        api_url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
        return json.loads(raw)
    except Exception:
        return None


def check_wechat(cfg, apply, state, alerts, applied):
    wx = {"root": None, "exe_version": None, "active_version": None, "dll_version": None,
          "supported": None, "supported_list": list(cfg.supported_wechat), "dirs": [],
          "newer_dirs": [], "hook_running": False, "hook_api": None, "task_state": None}
    root = find_weixin_root(cfg.weixin_root)
    if not root:
        alerts.append("未找到微信安装目录")
        return wx
    wx["root"] = str(root)
    info = weixin_version_info(root)
    wx["exe_version"] = info["exe_version"]
    if info["active"]:
        wx["active_version"] = info["active"]["name"]
        wx["dll_version"] = info["active"]["dll_version"]
    wx["dirs"] = [d["name"] for d in info["dirs"]]
    wx["newer_dirs"] = info["newer_dirs"]
    ver = wx["dll_version"] or wx["exe_version"]
    wx["active_version"] = ver
    wx["supported"] = ver in cfg.supported_wechat if ver else None
    if wx["newer_dirs"]:
        alerts.append("微信存在较新的版本目录: " + ", ".join(wx["newer_dirs"]))

    wx["hook_running"] = is_process_running(cfg.hook_process)
    api = hook_api_call(cfg.hook_api, 90001)
    if api and isinstance(api, dict):
        wx["hook_api"] = {
            "msg": api.get("msg"),
            "attached": (api.get("data") or {}).get("attached"),
            "requests": (api.get("data") or {}).get("requests"),
        }
    wx["task_state"] = task_status(cfg.task_name)

    if ver and not wx["supported"]:
        msg = (f"微信版本 {ver} 不在 hook 支持列表 {cfg.supported_wechat} 内；"
               "需要等待上游适配或回滚到受支持版本")
        alerts.append(msg)
        if apply:
            if wx["hook_api"] is not None:
                hook_api_call(cfg.hook_api, 32012, {"enable": 0})
                applied.append("微信版本不受支持：已关闭 32012 自动抢红包")
            if wx["hook_running"]:
                if kill_process(cfg.hook_process):
                    applied.append("微信版本不受支持：已结束 hook 进程")
            if wx["task_state"] and not task_is_disabled(wx["task_state"]):
                if task_change(cfg.task_name, False):
                    applied.append(f"微信版本不受支持：已禁用计划任务 {cfg.task_name}")
            state["wechat_disabled_by_monitor"] = True
        wx["monitor_disabled"] = bool(state.get("wechat_disabled_by_monitor"))
    elif ver and wx["supported"]:
        if state.get("wechat_disabled_by_monitor") and apply:
            if task_change(cfg.task_name, True):
                applied.append(f"微信版本恢复受支持：已启用计划任务 {cfg.task_name}")
            if task_run(cfg.task_name):
                applied.append(f"微信版本恢复受支持：已运行计划任务 {cfg.task_name}")
            state["wechat_disabled_by_monitor"] = False
        wx["monitor_disabled"] = bool(state.get("wechat_disabled_by_monitor"))
        if not wx["hook_running"] and not task_is_disabled(wx["task_state"]):
            # 版本正常但 hook 未运行：仅提示（由登录任务或手动启动）
            if not state.get("wechat_hook_alerted"):
                alerts.append("微信版本受支持，但 hook 未运行（计划任务会在登录时启动）")
                state["wechat_hook_alerted"] = True
        else:
            state["wechat_hook_alerted"] = False
    return wx


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="QQ / 微信客户端版本监测与规则自动适配")
    ap.add_argument("--apply", action="store_true", help="执行自动适配（默认只读检查）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 报告")
    ap.add_argument("--qqnt-root", default=None)
    ap.add_argument("--liteloader-root", default=None)
    ap.add_argument("--weixin-root", default=None)
    ap.add_argument("--hook-api", default=DEFAULT_HOOK_API)
    ap.add_argument("--hook-process", default=DEFAULT_HOOK_PROCESS)
    ap.add_argument("--task-name", default=DEFAULT_TASK_NAME)
    ap.add_argument("--slug", default=DEFAULT_SLUG)
    ap.add_argument("--supported-wechat", default=",".join(DEFAULT_WECHAT_SUPPORTED))
    ap.add_argument("--log-file", default=str(Path(__file__).resolve().parent.parent / "logs" / "version_monitor.log"))
    ap.add_argument("--state-file", default=str(state_dir() / "monitor_state.json"))
    cfg = ap.parse_args()
    cfg.supported_wechat = [s.strip() for s in cfg.supported_wechat.split(",") if s.strip()]
    try:
        if sys.stdout:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if sys.stderr:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    state_path = Path(cfg.state_file)
    state = read_json(state_path, {})
    if not isinstance(state, dict):
        state = {}

    alerts = []
    applied = []
    qq = check_qq(cfg, cfg.apply, state, alerts, applied)
    wx = check_wechat(cfg, cfg.apply, state, alerts, applied)

    report = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "apply": bool(cfg.apply),
        "qq": qq,
        "wechat": wx,
        "alerts": alerts,
        "applied": applied,
    }
    try:
        write_json_atomic(state_path, state)
        write_json_atomic(state_dir() / "last_report.json", report)
    except Exception:
        pass

    lines = []
    lines.append(f"[{report['time']}] version_monitor apply={report['apply']}")
    lines.append(
        f"  QQ: cur={qq.get('cur_version')} dll={qq.get('dll_state')} "
        f"entry_ok={qq.get('entry_ok')} running={qq.get('running')} "
        f"pending={qq.get('pending')} plugin={qq.get('plugin')}"
    )
    lines.append(
        f"  WeChat: ver={wx.get('active_version')} supported={wx.get('supported')} "
        f"hook_running={wx.get('hook_running')} api={wx.get('hook_api')} task={wx.get('task_state')}"
    )
    for a in alerts:
        lines.append("  [ALERT] " + a)
    for a in applied:
        lines.append("  [APPLIED] " + a)
    text = "\n".join(lines) + "\n"
    try:
        Path(cfg.log_file).parent.mkdir(parents=True, exist_ok=True)
        with open(cfg.log_file, "a", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass

    if cfg.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
