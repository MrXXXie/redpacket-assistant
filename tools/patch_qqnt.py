#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QQNT.dll 文件校验补丁（参考 QQNTFileVerifyPatch 的 x64 公开补丁思路）。

匹配特征（x64）：
    48 89 CE 48 8B 11 4C 8B 41 08 49 29 D0 48 8B 49 18 E8
把特征末尾的 `E8 rel32`（call 校验函数，5 字节）替换为
    B8 01 00 00 00   (mov eax, 1)
使文件完整性校验的返回值恒为“通过”。

用法：
    python patch_qqnt.py                         # 自动查找最新 versions\\*\\QQNT.dll
    python patch_qqnt.py --dll X:\\...\\QQNT.dll
    python patch_qqnt.py --restore [--dll ...]   # 从 .bak-liteloader 恢复

退出码：0 成功/已是补丁状态；2 未找到特征（版本不匹配）；3 补丁点字节异常；1 文件错误。
注意：仅用于你有权测试的机器；修改客户端文件有账号风险，详见 docs/SECURITY.md。
"""
import argparse
import glob
import os
import shutil
import sys

SIG = bytes.fromhex("4889CE488B114C8B41084929D0488B4918E8")
PATCH = bytes.fromhex("B801000000")  # 替换末尾的 E8 rel32（5 字节）
BACKUP_SUFFIX = ".bak-liteloader"


def default_dll():
    for base in (
        r"C:\Program Files\Tencent\QQNT\versions",
        r"C:\Program Files (x86)\Tencent\QQNT\versions",
        r"D:\Program Files\Tencent\QQNT\versions",
    ):
        cands = glob.glob(os.path.join(base, "*", "QQNT.dll"))
        if cands:
            return max(cands, key=os.path.getmtime)
    return None


def restore(dll):
    bak = dll + BACKUP_SUFFIX
    if not os.path.exists(bak):
        print("backup not found:", bak)
        return 1
    shutil.copy2(bak, dll)
    print("restored:", dll)
    return 0


def patch(dll):
    if not os.path.exists(dll):
        print("DLL not found:", dll)
        return 1
    with open(dll, "rb") as f:
        data = bytearray(f.read())

    # 已打过补丁：特征前缀 + mov eax,1
    patched_pattern = SIG[:-1] + PATCH
    pi = data.find(patched_pattern)
    if pi >= 0:
        print(f"already patched at 0x{pi:x}")
        return 0

    idx = data.find(SIG)
    if idx < 0:
        print("signature not found (unsupported QQNT version or different check)")
        return 2

    call_pos = idx + len(SIG) - 1
    current = bytes(data[call_pos:call_pos + 5])
    print(f"signature at 0x{idx:x}, call at 0x{call_pos:x}, bytes={current.hex(' ')}")
    if current[0] != 0xE8:
        print("unexpected bytes at patch point:", current.hex(" "))
        return 3

    bak = dll + BACKUP_SUFFIX
    if not os.path.exists(bak):
        print("backing up ->", bak)
        shutil.copy2(dll, bak)

    data[call_pos:call_pos + 5] = PATCH
    tmp = dll + ".patching"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dll)

    with open(dll, "rb") as f:
        f.seek(call_pos)
        chk = f.read(5)
    print("verify bytes:", chk.hex(" "), "OK" if chk == PATCH else "MISMATCH")
    return 0 if chk == PATCH else 3


def main():
    ap = argparse.ArgumentParser(description="QQNT.dll file-verify patch helper")
    ap.add_argument("--dll", default=None, help="path to QQNT.dll (default: auto-detect newest)")
    ap.add_argument("--restore", action="store_true", help="restore from .bak-liteloader")
    args = ap.parse_args()

    dll = args.dll or default_dll()
    if not dll:
        print("QQNT.dll not found; pass --dll")
        return 1
    print("target:", dll)
    if args.restore:
        return restore(dll)
    return patch(dll)


if __name__ == "__main__":
    sys.exit(main())
