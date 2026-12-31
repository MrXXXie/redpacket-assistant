#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wechat-vxhook/server.py 的离线自测（不访问网络、不启动真实服务）"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server  # noqa: E402


class TestParse(unittest.TestCase):
    def test_redpacket_xml(self):
        rp = server.parse_redpacket(server.REDPACKET_XML, 49)
        self.assertIsNotNone(rp)
        self.assertEqual(rp["title"], "恭喜发财，大吉大利")
        self.assertEqual(rp["sendusername"], "wxid_sender001")
        self.assertIn("wxpay://", rp["nativeurl"])

    def test_non_redpacket(self):
        self.assertIsNone(server.parse_redpacket(server.REDPACKET_XML, 1))
        self.assertIsNone(server.parse_redpacket("<msg><appmsg><type>5</type></appmsg></msg>", 49))
        self.assertIsNone(server.parse_redpacket("plain text", 49))
        self.assertIsNone(server.parse_redpacket(None, 49))
        self.assertIsNone(server.parse_redpacket("<msg><broken", 49))

    def test_wcpayinfo_without_type(self):
        xml = "<msg><appmsg><title>红包</title><wcpayinfo><sendusername>u1</sendusername></wcpayinfo></appmsg></msg>"
        rp = server.parse_redpacket(xml, 49)
        self.assertIsNotNone(rp)
        self.assertEqual(rp["sendusername"], "u1")

    def test_payloads(self):
        self.assertEqual(
            server.build_claim_payload("123@chatroom", 456),
            {"type": 80003, "data": {"wxid": "123@chatroom", "msgid": "456"}},
        )
        self.assertEqual(
            server.build_latest_payload("123@chatroom", 10),
            {"type": 61004, "data": {"wxid": "123@chatroom", "num": 10}},
        )


class TestValidate(unittest.TestCase):
    def test_valid(self):
        ok, _ = server.validate_payload({
            "type": 20001,
            "data": {"from": "a@chatroom", "msgid": "m1", "msgtype": 49, "content": server.REDPACKET_XML},
        })
        self.assertTrue(ok)

    def test_bad(self):
        cases = [
            [1],
            "x",
            {"type": "not-int"},
            {"type": 20001, "data": []},
            {"type": 20001, "data": {"from": "", "msgid": "m"}},
            {"type": 20001, "data": {"from": "a", "msgid": "m", "content": "x" * (server.MAX_CONTENT + 1)}},
            {"type": 20001, "data": {"from": "a" * (server.MAX_FIELD + 1), "msgid": "m"}},
            {"no_type": 1},
            [{"type": 20001, "data": {"from": "a", "msgid": "m"}}] * (server.MAX_BATCH + 1),
        ]
        for payload in cases:
            ok, _ = server.validate_payload(payload)
            self.assertFalse(ok, payload if not isinstance(payload, list) else "list-too-long")

    def test_on_event_ignores_other_types_and_bad_lists(self):
        svc = server.RedPacketService(dict(server.DEFAULT_CONFIG))
        try:
            svc.on_event({"type": 20002, "data": []})
            svc.on_event([{"type": 20001, "data": {"from": "a", "msgid": "m"}}] * (server.MAX_BATCH + 1))
            self.assertEqual(svc.stats_snapshot()["detected"], 0)
        finally:
            svc.close()


def make_event(chat="123@chatroom", sender="wxid_sender001", msgid="m1", msgtype=49, content=None):
    return {
        "type": 20001,
        "data": {
            "from": chat,
            "sender": sender,
            "receive": "wxid_me",
            "msgid": msgid,
            "msgtype": msgtype,
            "sub_type": 5,
            "content": server.REDPACKET_XML if content is None else content,
            "timestamp": int(time.time()),
        },
    }


class TestService(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self._orig_post = server.post_json

        def fake_post(url, payload, timeout=8):
            self.calls.append((url, payload))
            return {"type": 80003, "data": {"retcode": 0, "recAmount": 321, "amount": 321}}

        server.post_json = fake_post
        cfg = dict(server.DEFAULT_CONFIG)
        cfg["skip_self"] = True
        cfg["only_group_chats"] = True
        cfg["delay_min_ms"] = 0
        cfg["delay_max_ms"] = 0
        self.cfg = cfg

    def tearDown(self):
        server.post_json = self._orig_post

    def _wait_until(self, cond, timeout=2.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if cond():
                return True
            time.sleep(0.01)
        return cond()

    def test_claim_flow(self):
        svc = server.RedPacketService(dict(self.cfg))
        try:
            svc.on_event(make_event())
            self.assertTrue(self._wait_until(lambda: svc.stats_snapshot()["claimed"] == 1))
            self.assertEqual(len(self.calls), 1)
            url, payload = self.calls[0]
            self.assertEqual(url, self.cfg["vxhook_api"])
            self.assertEqual(payload["type"], 80003)
            self.assertEqual(payload["data"], {"wxid": "123@chatroom", "msgid": "m1"})
            self.assertEqual(svc.stats_snapshot()["amount_cents"], 321)
        finally:
            svc.close()

    def test_dedupe(self):
        svc = server.RedPacketService(dict(self.cfg))
        try:
            msg = make_event()["data"]
            svc.handle_message(msg)
            svc.handle_message(msg)
            self.assertTrue(self._wait_until(lambda: svc.stats_snapshot()["claimed"] == 1))
            time.sleep(0.1)
            self.assertEqual(len(self.calls), 1, "同一 (群,msgid) 只应领取一次")
            self.assertEqual(svc.stats_snapshot()["detected"], 2)
            self.assertFalse(svc._mark_seen("123@chatroom\x00m1"))
        finally:
            svc.close()

    def test_poison_filtered_event_does_not_block_legit(self):
        cfg = dict(self.cfg)
        cfg["allowed_chats"] = ["allowed@chatroom"]
        svc = server.RedPacketService(cfg)
        try:
            # 被过滤的群先到、同 msgid：不能占坑
            svc.handle_message(make_event(chat="evil@chatroom", msgid="m_poison")["data"])
            svc.handle_message(make_event(chat="allowed@chatroom", msgid="m_poison")["data"])
            self.assertTrue(self._wait_until(lambda: svc.stats_snapshot()["claimed"] == 1))
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(self.calls[0][1]["data"]["wxid"], "allowed@chatroom")
        finally:
            svc.close()

    def test_dedupe_cross_chat_not_confused(self):
        svc = server.RedPacketService(dict(self.cfg))
        try:
            svc.handle_message(make_event(chat="a@chatroom", msgid="same")["data"])
            svc.handle_message(make_event(chat="b@chatroom", msgid="same")["data"])
            self.assertTrue(self._wait_until(lambda: svc.stats_snapshot()["claimed"] == 2))
            self.assertEqual(len(self.calls), 2)
        finally:
            svc.close()

    def test_bounded_seen(self):
        cfg = dict(self.cfg)
        cfg["notify_only"] = True
        cfg["dedupe_ttl_sec"] = 86400
        svc = server.RedPacketService(cfg)
        try:
            for i in range(9000):
                svc._mark_seen(f"c\x00m{i}")
            self.assertLessEqual(len(svc._seen), 8000)
            self.assertEqual(len(self.calls), 0)
        finally:
            svc.close()

    def test_filters(self):
        cfg = dict(self.cfg)
        cfg["blacklist_keywords"] = ["恭喜"]
        svc = server.RedPacketService(cfg)
        try:
            msg = make_event()["data"]
            self.assertFalse(svc.pass_filters(msg["from"], msg["sender"], "恭喜发财", msg["receive"]))
            svc2 = server.RedPacketService(dict(self.cfg))
            self.assertFalse(svc2.pass_filters("wxid_private", "u", "红包", "wxid_me"))
            svc2.close()
        finally:
            svc.close()

    def test_self_and_notify_only(self):
        cfg = dict(self.cfg)
        cfg["skip_self"] = True
        svc = server.RedPacketService(cfg)
        try:
            self.assertFalse(svc.pass_filters("123@chatroom", "wxid_me", "红包", "wxid_me"))
            cfg["notify_only"] = True
            svc.cfg = cfg
            svc.on_event(make_event(msgid="m2", sender="wxid_other"))
            time.sleep(0.05)
            self.assertEqual(len(self.calls), 0)
        finally:
            svc.close()

    def test_amount_decimal_string(self):
        original = server.post_json

        def fake_post(url, payload, timeout=8):
            self.calls.append((url, payload))
            return {"type": 80003, "data": {"retcode": 0, "recAmount": "1.5"}}

        server.post_json = fake_post
        svc = server.RedPacketService(dict(self.cfg))
        try:
            svc.handle_message(make_event(msgid="m_dec")["data"])
            self.assertTrue(self._wait_until(lambda: svc.stats_snapshot()["claimed"] == 1))
            self.assertEqual(svc.stats_snapshot()["amount_cents"], 1)
        finally:
            svc.close()
            server.post_json = original


if __name__ == "__main__":
    unittest.main(verbosity=2)
