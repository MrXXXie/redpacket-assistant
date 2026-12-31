#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
微信自动抢红包服务（vxhook HTTP 后端，仅用 Python 标准库）

流程：
  vxhook 回调(type=20001 消息) ──POST──▶ 本服务 /wx/callback
        或 本服务轮询(type=61004 获取最新 N 条消息)
  ──▶ 识别红包（msgtype=49，appmsg/type=2001 或含 <wcpayinfo>）
  ──▶ 过滤 / 去重 / 延迟
  ──▶ POST vxhook /api {"type":80003,"data":{"wxid":群wxid,"msgid":红包msgid}} 领取
  ──▶ 打印结果（成功时输出金额）

安全：
  - 回调只接受 Content-Type: application/json
  - 配置 callback_token 后，回调需带 X-Callback-Token 头或 ?token= 查询参数
  - listen_host 为非回环地址时必须配置 callback_token，否则拒绝启动
  - 请求体上限 1MiB，严格 UTF-8，JSON 解析失败/过深返回 400
  - 同一 (群, msgid) 只领取一次，去重表有界（默认 8000）

使用：
  cp config.example.json config.json      # 按需修改
  python server.py --config config.json
  python server.py --config config.json --dry-run    # 只识别不领取
  python server.py --selftest
"""
import argparse
import hmac
import json
import logging
import random
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = logging.getLogger("wx-redpacket")

MAX_BODY = 1024 * 1024          # 请求体上限 1MiB
MAX_FIELD = 512                 # wxid/msgid/sender 长度上限
MAX_CONTENT = 256 * 1024        # 红包 XML 长度上限
MAX_BATCH = 200                 # 单次回调最多事件数
MAX_SEEN = 8000                 # 去重表上限
MAX_PENDING = 64                # 待领取队列上限
MAX_API_RESP = 2 * 1024 * 1024  # vxhook 响应读取上限

DEFAULT_CONFIG = {
    "listen_host": "127.0.0.1",
    "listen_port": 19099,
    "vxhook_api": "http://127.0.0.1:8981/api",
    "callback_path": "/wx/callback",
    "callback_token": "",          # 非空=回调需带 X-Callback-Token 或 ?token=
    "enabled": True,
    "notify_only": False,
    "skip_self": True,
    "only_group_chats": True,
    "allowed_chats": [],           # 为空=不限制；群wxid 或发送者wxid，命中即处理
    "blacklist_chats": [],
    "whitelist_senders": [],
    "blacklist_senders": [],
    "whitelist_keywords": [],      # 红包标题包含任一才抢
    "blacklist_keywords": [],      # 红包标题包含任一不抢
    "delay_min_ms": 0,
    "delay_max_ms": 120,
    "dedupe_ttl_sec": 600,
    "dedupe_max_entries": 8000,
    "poll_chats": [],              # 轮询模式：群 wxid 列表；回调模式留空
    "poll_interval_ms": 500,
    "poll_lookback_sec": 120,
}


# --------------------------------------------------------------------------
# 红包 XML 解析
# --------------------------------------------------------------------------
def parse_redpacket(content, msgtype, sub_type=0):
    """解析微信消息 XML，若是红包返回 dict，否则返回 None。

    返回: {"title": str, "wishing": str, "sendusername": str, "nativeurl": str}
    """
    try:
        if int(msgtype) != 49:
            return None
    except (TypeError, ValueError):
        return None

    if not content or "<" not in str(content):
        return None
    text = str(content).strip()
    if len(text) > MAX_CONTENT:
        return None

    appmsg = None
    try:
        root = ET.fromstring(text)
        if root.tag == "msg":
            app = root.find("appmsg")
        elif root.tag == "appmsg":
            app = root
        else:
            app = root.find(".//appmsg")
        if app is not None:
            appmsg = app
    except (ET.ParseError, ValueError, RecursionError):
        appmsg = None

    title = ""
    app_type = ""
    wcpayinfo = None
    if appmsg is not None:
        t = appmsg.find("title")
        if t is not None and t.text:
            title = t.text.strip()
        ty = appmsg.find("type")
        if ty is not None and ty.text:
            app_type = ty.text.strip()
        wcpayinfo = appmsg.find("wcpayinfo")

    if app_type and app_type != "2001" and wcpayinfo is None:
        return None
    if app_type != "2001" and wcpayinfo is None:
        return None

    sendusername = ""
    nativeurl = ""
    wishing = title
    if wcpayinfo is not None:
        su = wcpayinfo.find("sendusername")
        if su is not None and su.text:
            sendusername = su.text.strip()
        nu = wcpayinfo.find("nativeurl")
        if nu is not None and nu.text:
            nativeurl = nu.text.strip()
        rc = wcpayinfo.find("recommand")
        if rc is not None and rc.text:
            wishing = rc.text.strip()
        if not title:
            sn = wcpayinfo.find("sendnickname")
            title = sn.text.strip() if (sn is not None and sn.text) else "微信红包"

    return {
        "title": title or "微信红包",
        "wishing": wishing or "微信红包",
        "sendusername": sendusername,
        "nativeurl": nativeurl,
    }


def build_claim_payload(chat_wxid, msgid):
    """领取红包请求体：vxhook type=80003"""
    return {
        "type": 80003,
        "data": {"wxid": str(chat_wxid), "msgid": str(msgid)},
    }


def build_latest_payload(chat_wxid, num=10):
    """获取最新 N 条消息请求体：vxhook type=61004"""
    return {
        "type": 61004,
        "data": {"wxid": str(chat_wxid), "num": int(num)},
    }


# --------------------------------------------------------------------------
# vxhook HTTP 客户端
# --------------------------------------------------------------------------
def post_json(url, payload, timeout=8):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(MAX_API_RESP).decode("utf-8", errors="replace")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return {"_raw": body}


# --------------------------------------------------------------------------
# 业务逻辑
# --------------------------------------------------------------------------
class RedPacketService:
    def __init__(self, config, dry_run=False):
        self.cfg = config
        self.dry_run = dry_run
        self._lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self._seen = OrderedDict()  # dedupe key -> timestamp
        try:
            self._seen_max = max(100, int(config.get("dedupe_max_entries") or MAX_SEEN))
        except (TypeError, ValueError):
            self._seen_max = MAX_SEEN
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="claim")
        self._pending = threading.BoundedSemaphore(MAX_PENDING)
        self._stop = threading.Event()
        self._poll_thread = None
        self.stats = {"detected": 0, "claimed": 0, "failed": 0, "amount_cents": 0}

    # ------------------------------ 统计 ------------------------------
    def _bump(self, key, delta=1):
        with self._stats_lock:
            self.stats[key] = self.stats.get(key, 0) + delta

    def stats_snapshot(self):
        with self._stats_lock:
            return dict(self.stats)

    # ------------------------------ 去重 ------------------------------
    def _prune(self):
        ttl = float(self.cfg.get("dedupe_ttl_sec") or 600)
        now = time.time()
        with self._lock:
            while self._seen:
                k, v = next(iter(self._seen.items()))
                if now - v <= ttl and len(self._seen) <= self._seen_max:
                    break
                self._seen.popitem(last=False)

    def _mark_seen(self, key):
        ttl = float(self.cfg.get("dedupe_ttl_sec") or 600)
        now = time.time()
        with self._lock:
            if key in self._seen:
                return False
            self._seen[key] = now
            # 过期裁剪 + 容量上限（任何路径都不超过上限）
            while self._seen:
                k, v = next(iter(self._seen.items()))
                if now - v <= ttl and len(self._seen) <= self._seen_max:
                    break
                self._seen.popitem(last=False)
            return True

    # ------------------------------ 过滤 ------------------------------
    @staticmethod
    def _norm_list(v):
        if isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()]
        return []

    def pass_filters(self, chat, sender, title, self_wxid=""):
        cfg = self.cfg
        if cfg.get("skip_self", True) and self_wxid and sender == self_wxid:
            LOG.info("跳过自己发送的红包 sender=%s", sender)
            return False

        if cfg.get("only_group_chats", True) and not chat.endswith("@chatroom"):
            LOG.info("非群聊红包，跳过 chat=%s", chat)
            return False

        allowed = self._norm_list(cfg.get("allowed_chats"))
        if allowed and chat not in allowed and sender not in allowed:
            LOG.info("不在 allowed_chats，跳过 chat=%s sender=%s", chat, sender)
            return False

        if chat in self._norm_list(cfg.get("blacklist_chats")):
            LOG.info("群黑名单，跳过 chat=%s", chat)
            return False

        wl_senders = self._norm_list(cfg.get("whitelist_senders"))
        if wl_senders and sender not in wl_senders:
            LOG.info("发送者不在白名单，跳过 sender=%s", sender)
            return False
        if sender in self._norm_list(cfg.get("blacklist_senders")):
            LOG.info("发送者黑名单，跳过 sender=%s", sender)
            return False

        lower_title = str(title or "").lower()
        for kw in self._norm_list(cfg.get("blacklist_keywords")):
            if kw.lower() in lower_title:
                LOG.info("命中关键词黑名单 %s，跳过", kw)
                return False
        wl_kw = self._norm_list(cfg.get("whitelist_keywords"))
        if wl_kw and not any(k.lower() in lower_title for k in wl_kw):
            LOG.info("未命中关键词白名单，跳过")
            return False
        return True

    # ------------------------------ 处理消息 ------------------------------
    def on_event(self, payload):
        """处理 vxhook 回调 JSON（单条或列表，仅 type=20001 进入消息处理）。"""
        if isinstance(payload, list):
            if len(payload) > MAX_BATCH:
                LOG.warning("回调列表过长(%d)，忽略", len(payload))
                return
            for item in payload:
                if isinstance(item, dict):
                    self.on_event(item)
            return
        if not isinstance(payload, dict):
            return
        if payload.get("type") != 20001:
            return
        data = payload.get("data")
        if not isinstance(data, dict):
            return
        self.handle_message(data)

    def handle_message(self, data):
        """data 字段：from, msgid, msgtype, sub_type, content, sender, receive, timestamp"""
        if not isinstance(data, dict):
            return
        cfg = self.cfg
        if not cfg.get("enabled", True):
            return

        try:
            msgtype = int(data.get("msgtype", 0))
        except (TypeError, ValueError):
            msgtype = 0
        if msgtype != 49:
            return

        chat = str(data.get("from") or "").strip()
        msgid = str(data.get("msgid") or "").strip()
        sender = str(data.get("sender") or "").strip()
        self_wxid = str(data.get("receive") or "").strip()
        content = data.get("content")
        if not chat or not msgid:
            return
        if len(chat) > MAX_FIELD or len(msgid) > MAX_FIELD or len(sender) > MAX_FIELD:
            return
        if content is None or len(str(content)) > MAX_CONTENT:
            return

        rp = parse_redpacket(content, msgtype, data.get("sub_type", 0))
        if not rp:
            return
        if not sender:
            sender = str(rp.get("sendusername") or "").strip()

        self._bump("detected")

        if not self.pass_filters(chat, sender, rp["title"], self_wxid):
            return

        # 过滤通过后才占位，键含群 wxid，避免跨群/被拒不占坑
        if not self._mark_seen(f"{chat}\x00{msgid}"):
            return

        LOG.info(
            "发现红包 chat=%s sender=%s msgid=%s title=%s",
            chat,
            sender or "?",
            msgid,
            rp["title"],
        )

        if cfg.get("notify_only") or self.dry_run:
            LOG.info("[仅通知/演练] 不领取 msgid=%s", msgid)
            return

        if not self._pending.acquire(blocking=False):
            self._bump("failed")
            LOG.warning("领取队列已满，丢弃 msgid=%s", msgid)
            return
        try:
            self._pool.submit(self._claim_task, chat, msgid)
        except RuntimeError:
            self._pending.release()
            self._bump("failed")
            LOG.warning("线程池已关闭，丢弃 msgid=%s", msgid)

    def _claim_task(self, chat, msgid):
        try:
            lo = max(0, int(self.cfg.get("delay_min_ms", 0) or 0))
            hi = max(lo, int(self.cfg.get("delay_max_ms", 0) or 0))
            delay_ms = random.randint(lo, hi)
            if delay_ms > 0:
                time.sleep(delay_ms / 1000.0)

            payload = build_claim_payload(chat, msgid)
            LOG.debug("请求 vxhook: %s", json.dumps(payload, ensure_ascii=False))
            try:
                resp = post_json(self.cfg.get("vxhook_api"), payload)
            except urllib.error.URLError as e:
                self._bump("failed")
                LOG.error("调用 vxhook 失败 msgid=%s: %s", msgid, e)
                return
            except Exception as e:  # noqa: BLE001
                self._bump("failed")
                LOG.error("领取异常 msgid=%s: %s", msgid, e)
                return

            rdata = resp.get("data") if isinstance(resp, dict) else None
            retcode = rdata.get("retcode") if isinstance(rdata, dict) else None
            ok = (resp.get("type") == 80003) if isinstance(resp, dict) else False
            if not ok or (retcode not in (None, 0)):
                self._bump("failed")
                LOG.warning("领取失败 msgid=%s resp=%s", msgid, json.dumps(resp, ensure_ascii=False)[:500])
                return

            raw_amount = None
            if isinstance(rdata, dict):
                raw_amount = rdata.get("recAmount", rdata.get("amount"))
            amount = None
            if raw_amount is not None and raw_amount != "":
                try:
                    amount = int(float(str(raw_amount)))
                except (TypeError, ValueError):
                    self._bump("failed")
                    LOG.warning("领取响应金额无法解析 msgid=%s raw=%r", msgid, raw_amount)
                    return

            if amount is not None and amount > 0:
                self._bump("claimed")
                self._bump("amount_cents", amount)
                snap = self.stats_snapshot()
                LOG.info(
                    "领取成功 msgid=%s 金额=%.2f 元 累计=%d 个 / %.2f 元",
                    msgid,
                    amount / 100.0,
                    snap["claimed"],
                    snap["amount_cents"] / 100.0,
                )
            elif amount == 0:
                LOG.info("红包已领完或未领到 msgid=%s", msgid)
            else:
                self._bump("claimed")
                LOG.info("领取响应成功（未返回金额） msgid=%s resp=%s", msgid, json.dumps(resp, ensure_ascii=False)[:300])
        finally:
            self._pending.release()

    # ------------------------------ 轮询 ------------------------------
    def start_polling(self):
        chats = self._norm_list(self.cfg.get("poll_chats"))
        if not chats:
            LOG.info("未配置 poll_chats，仅回调模式运行")
            return
        self._poll_thread = threading.Thread(target=self._poll_loop, name="wx-poller", daemon=True)
        self._poll_thread.start()
        LOG.info("轮询模式启动，共 %d 个聊天", len(chats))

    def _poll_loop(self):
        interval = max(100, int(self.cfg.get("poll_interval_ms", 500) or 500)) / 1000.0
        lookback = float(self.cfg.get("poll_lookback_sec", 120) or 120)
        chats = self._norm_list(self.cfg.get("poll_chats"))
        while not self._stop.is_set():
            for chat in chats:
                if self._stop.is_set():
                    break
                try:
                    resp = post_json(self.cfg.get("vxhook_api"), build_latest_payload(chat, 20))
                    msgs = ((resp or {}).get("data") or {}).get("msglist") or []
                    now = time.time()
                    for m in msgs:
                        if not isinstance(m, dict):
                            continue
                        try:
                            ts = float(m.get("timestamp") or 0)
                        except (TypeError, ValueError):
                            ts = 0
                        if ts and now - ts > lookback:
                            continue
                        self.handle_message(m)
                except urllib.error.URLError as e:
                    LOG.debug("轮询 %s 失败: %s", chat, e)
                except Exception as e:  # noqa: BLE001
                    LOG.warning("轮询 %s 异常: %s", chat, e)
            self._stop.wait(interval)

    def close(self):
        self._stop.set()
        try:
            self._pool.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            self._pool.shutdown(wait=False)


# --------------------------------------------------------------------------
# HTTP 回调服务
# --------------------------------------------------------------------------
def make_handler(service, callback_path):
    class Handler(BaseHTTPRequestHandler):
        server_version = "WxRedPacket/1.1"
        timeout = 5  # 读请求/写响应超时，防慢速连接占用线程

        def _send(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
                pass

        def _authorized(self):
            token = str(service.cfg.get("callback_token") or "")
            if not token:
                return True
            got = self.headers.get("X-Callback-Token") or ""
            if not got:
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                got = (qs.get("token") or [""])[0]
            return hmac.compare_digest(str(got or ""), token)

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/health":
                if not self._authorized():
                    self._send(401, {"ok": False, "msg": "unauthorized"})
                    return
                self._send(200, {"ok": True, "stats": service.stats_snapshot()})
            else:
                self._send(404, {"ok": False, "msg": "not found"})

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            if path != callback_path:
                self._send(404, {"ok": False, "msg": "not found"})
                return

            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._send(415, {"ok": False, "msg": "unsupported media type"})
                return

            if not self._authorized():
                self._send(401, {"ok": False, "msg": "unauthorized"})
                return

            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n <= 0 or n > MAX_BODY:
                self._send(400, {"ok": False, "msg": "bad content length"})
                return

            try:
                raw = self.rfile.read(n)
            except (socket.timeout, TimeoutError):
                self._send(408, {"ok": False, "msg": "read timeout"})
                return
            except OSError:
                return

            try:
                text = raw.decode("utf-8", errors="strict")
                payload = json.loads(text)
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
                self._send(400, {"ok": False, "msg": "invalid json"})
                return

            ok, err = validate_payload(payload)
            if not ok:
                self._send(400, {"ok": False, "msg": err})
                return

            try:
                service.on_event(payload)
            except Exception as e:  # noqa: BLE001
                LOG.exception("处理回调异常: %s", e)
                self._send(500, {"ok": False, "msg": "internal error"})
                return
            self._send(200, {"ok": True})

        def log_message(self, fmt, *args):
            LOG.debug("HTTP %s - %s", self.address_string(), fmt % args)

    return Handler


def validate_payload(payload):
    """校验回调 JSON 外形。返回 (ok, err)。"""
    def check_event(ev):
        if not isinstance(ev, dict):
            return False, "event must be object"
        if "type" not in ev:
            return False, "missing type"
        try:
            int(ev.get("type"))
        except (TypeError, ValueError):
            return False, "bad type"
        data = ev.get("data")
        if data is not None and not isinstance(data, dict):
            return False, "data must be object"
        if int(ev.get("type")) == 20001:
            if not isinstance(data, dict):
                return False, "missing data"
            for key in ("from", "msgid"):
                v = data.get(key)
                if v is None or str(v).strip() == "" or len(str(v)) > MAX_FIELD:
                    return False, f"bad field {key}"
            c = data.get("content")
            if c is not None and len(str(c)) > MAX_CONTENT:
                return False, "content too large"
        return True, ""

    if isinstance(payload, list):
        if len(payload) > MAX_BATCH:
            return False, f"too many events (max {MAX_BATCH})"
        for item in payload:
            ok, err = check_event(item)
            if not ok:
                return False, err
        return True, ""
    if isinstance(payload, dict):
        return check_event(payload)
    return False, "payload must be object or array"


# --------------------------------------------------------------------------
# 自检
# --------------------------------------------------------------------------
REDPACKET_XML = """<msg>
  <appmsg appid="" sdkver="0">
    <title>恭喜发财，大吉大利</title>
    <type>2001</type>
    <wcpayinfo>
      <sendusername>wxid_sender001</sendusername>
      <sendnickname>张三</sendnickname>
      <recommand>恭喜发财，大吉大利</recommand>
      <nativeurl>wxpay://c2cbizmessagehandler/hongbao/receivehongbao?msgtype=1</nativeurl>
    </wcpayinfo>
  </appmsg>
</msg>"""


def selftest():
    rp = parse_redpacket(REDPACKET_XML, 49)
    assert rp is not None, "红包 XML 应被识别"
    assert rp["title"] == "恭喜发财，大吉大利", rp
    assert rp["sendusername"] == "wxid_sender001", rp
    assert parse_redpacket("<msg><appmsg><type>5</type></appmsg></msg>", 49) is None
    assert parse_redpacket(REDPACKET_XML, 1) is None
    p = build_claim_payload("123@chatroom", 456)
    assert p == {"type": 80003, "data": {"wxid": "123@chatroom", "msgid": "456"}}, p
    ok, err = validate_payload({
        "type": 20001,
        "data": {"from": "a@chatroom", "msgid": "1", "msgtype": 49, "content": REDPACKET_XML},
    })
    assert ok, err
    print("selftest OK")


def main():
    ap = argparse.ArgumentParser(description="微信自动抢红包服务 (vxhook 后端)")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--dry-run", action="store_true", help="只识别不领取")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if args.selftest:
        selftest()
        return

    try:
        with open(args.config, "r", encoding="utf-8") as f:
            user_cfg = json.load(f)
    except FileNotFoundError:
        LOG.error("配置文件不存在: %s（可复制 config.example.json）", args.config)
        sys.exit(2)
    except json.JSONDecodeError as e:
        LOG.error("配置文件 JSON 解析失败: %s", e)
        sys.exit(2)

    cfg = dict(DEFAULT_CONFIG)
    cfg.update(user_cfg or {})

    host = str(cfg.get("listen_host", "127.0.0.1"))
    token = str(cfg.get("callback_token") or "")
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        LOG.error("listen_host=%s 不是回环地址，必须配置 callback_token 后才能启动", host)
        sys.exit(2)
    if not token:
        LOG.warning("未配置 callback_token：仅本机回环访问（建议设置 token 并在回调地址带 ?token=）")

    service = RedPacketService(cfg, dry_run=args.dry_run)
    service.start_polling()

    port = int(cfg.get("listen_port", 19099))
    callback_path = cfg.get("callback_path", "/wx/callback")
    try:
        server = ThreadingHTTPServer((host, port), make_handler(service, callback_path))
    except OSError as e:
        LOG.error("无法监听 %s:%d: %s", host, port, e)
        service.close()
        sys.exit(2)

    LOG.info("回调服务已启动: http://%s:%d%s", host, port, callback_path)
    if token:
        LOG.info("回调鉴权: X-Callback-Token 头 或 ?token= 查询参数")
    LOG.info("vxhook API: %s", cfg.get("vxhook_api"))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOG.info("收到中断，退出")
    finally:
        server.server_close()
        service.close()


if __name__ == "__main__":
    main()
