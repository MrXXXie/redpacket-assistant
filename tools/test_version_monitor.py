#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/version_monitor.py 的离线单元测试（不碰真实 QQ / 微信安装目录）。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import version_monitor as vm  # noqa: E402


class TestQQUtils(unittest.TestCase):
    def test_classify_and_patch(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "QQNT.dll"
            p.write_bytes(b"\x00" * 64 + vm.SIG + b"\x00" * 64)
            self.assertEqual(vm.classify_dll(p), "unpatched")
            ok, msg = vm.patch_dll(p)
            self.assertTrue(ok, msg)
            self.assertEqual(vm.classify_dll(p), "patched")
            ok2, msg2 = vm.patch_dll(p)
            self.assertFalse(ok2)
            self.assertIn("already", msg2)
            self.assertTrue((Path(td) / "QQNT.dll.bak-liteloader").exists())

    def test_unknown_and_missing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "QQNT.dll"
            self.assertEqual(vm.classify_dll(p), "missing")
            p.write_bytes(b"\x01\x02\x03" * 100)
            self.assertEqual(vm.classify_dll(p), "unknown")
            ok, msg = vm.patch_dll(p)
            self.assertFalse(ok)
            self.assertIn("signature not found", msg)

    def test_pending_updates(self):
        with tempfile.TemporaryDirectory() as td:
            vd = Path(td) / "versions"
            vd.mkdir()
            (vd / "9.9.28-46928").mkdir()
            (vd / "9.9.28-46928-9.9.30-48762.zip").write_bytes(b"x")
            res = vm.qq_pending_updates(vd, "9.9.28-46928")
            self.assertEqual(len(res["zips"]), 1)
            self.assertEqual(res["zips"][0]["target"], "9.9.30-48762")
            self.assertEqual(res["dirs"], [])
            # 第九个参数：额外目录
            (vd / "9.9.30-48762").mkdir()
            res2 = vm.qq_pending_updates(vd, "9.9.28-46928")
            self.assertEqual(res2["dirs"], ["9.9.30-48762"])

    def test_litelloader_entry(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ll = root / "LL"
            (ll / "src").mkdir(parents=True)
            (ll / "src" / "main.js").write_text("//", encoding="utf-8")
            vdir = root / "versions" / "9.9.30-48762"
            app = vdir / "resources" / "app"
            app.mkdir(parents=True)
            (app / "package.json").write_text(
                json.dumps({"main": "./application.asar/app_launcher/index.js", "version": "x"}),
                encoding="utf-8",
            )
            ok, _ = vm.entry_state(vdir, ll)
            self.assertFalse(ok)
            ok, msg = vm.apply_entry(vdir, ll)
            self.assertTrue(ok, msg)
            ok2, _ = vm.entry_state(vdir, ll)
            self.assertTrue(ok2)
            self.assertTrue((app / "app_launcher" / "LiteLoader.js").exists())
            pkg = json.loads((app / "package.json").read_text(encoding="utf-8"))
            self.assertEqual(pkg["main"], "./app_launcher/LiteLoader.js")
            self.assertTrue((app / "package.json.bak-versionmonitor").exists())

    def test_plugin_disable_enable(self):
        with tempfile.TemporaryDirectory() as td:
            ll = Path(td)
            cfg_dir = ll / "data" / "grab_redbag_pro"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "config.json").write_text(json.dumps({"enabled": True}), encoding="utf-8")
            self.assertFalse(vm.liteloader_disabled(ll, "grab_redbag_pro"))
            self.assertTrue(vm.set_liteloader_disabled(ll, "grab_redbag_pro", True))
            self.assertTrue(vm.liteloader_disabled(ll, "grab_redbag_pro"))
            self.assertTrue(vm.set_plugin_enabled(ll, "grab_redbag_pro", False))
            self.assertFalse(vm.plugin_config_enabled(ll, "grab_redbag_pro"))
            self.assertTrue(vm.set_liteloader_disabled(ll, "grab_redbag_pro", False))
            self.assertFalse(vm.liteloader_disabled(ll, "grab_redbag_pro"))
            self.assertTrue(vm.set_plugin_enabled(ll, "grab_redbag_pro", True))
            self.assertTrue(vm.plugin_config_enabled(ll, "grab_redbag_pro"))

    def test_task_is_disabled(self):
        for s in ("Disabled", "已禁用", "禁用", "已停用", "停用"):
            self.assertTrue(vm.task_is_disabled(s), s)
        for s in ("Ready", "就绪", "Running", "正在运行", "", None):
            self.assertFalse(vm.task_is_disabled(s), s)

    def test_ver_key(self):
        self.assertEqual(vm.ver_key("9.9.28-46928"), (9, 9, 28, 46928))
        self.assertEqual(vm.ver_key("4.2.2.8"), (4, 2, 2, 8))
        self.assertEqual(vm.ver_key(""), ())


class TestWeixinInfo(unittest.TestCase):
    def test_version_info(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Weixin.exe").write_bytes(b"MZ")
            for name in ("4.2.1.11", "4.2.2.8"):
                d = root / name
                d.mkdir()
                (d / "Weixin.dll").write_bytes(b"MZ")
            orig = vm.get_file_version
            try:
                def fake(path):
                    p = Path(path)
                    if p.name == "Weixin.exe":
                        return "4.2.2.8"
                    return p.parent.name

                vm.get_file_version = fake
                info = vm.weixin_version_info(root)
                self.assertEqual(info["exe_version"], "4.2.2.8")
                self.assertEqual(info["active"]["name"], "4.2.2.8")
                self.assertEqual(info["newer_dirs"], [])
                self.assertEqual([d["name"] for d in info["dirs"]], ["4.2.1.11", "4.2.2.8"])

                # 出现更新目录时 newer_dirs 应报告
                (root / "4.2.3.0").mkdir()
                (root / "4.2.3.0" / "Weixin.dll").write_bytes(b"MZ")
                info2 = vm.weixin_version_info(root)
                self.assertEqual(info2["newer_dirs"], ["4.2.3.0"])
            finally:
                vm.get_file_version = orig


if __name__ == "__main__":
    unittest.main(verbosity=2)
