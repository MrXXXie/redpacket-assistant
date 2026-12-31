// 运行在 QQNT 渲染进程：监听红包消息并调用原生 grabRedBag 领取
const SLUG = "grab_redbag_pro";
const API = window.grab_redbag_pro;

let currentConfig = null;
let lastCfgFetch = 0;
let subscribed = false;
const handledBills = new Map(); // billNo -> ts
const pausedGroups = new Map();
const activatedGroups = new Set();
let cachedAuthData = null;
let authCachedAt = 0;

function log(...args) {
  console.log("[GrabRedBag]", ...args);
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function randomInt(min, max) {
  const lo = Math.max(0, Number(min) || 0);
  const hi = Math.max(lo, Number(max) || lo);
  return Math.floor(Math.random() * (hi - lo + 1)) + lo;
}

async function loadConfig(force = false) {
  if (!force && currentConfig && Date.now() - lastCfgFetch < 3000) {
    return currentConfig;
  }
  try {
    currentConfig = await API.getConfig();
    lastCfgFetch = Date.now();
  } catch (e) {
    console.error("[GrabRedBag] getConfig failed:", e);
  }
  return currentConfig || {};
}

function isChatWindow() {
  const hash = location.hash || "";
  return hash.includes("#/main/message") || hash.includes("#/chat");
}

/* ============================ 认证信息 / 自己 UIN ============================ */

function bfsFindAuthData(rootObject) {
  if (!rootObject || typeof rootObject !== "object") return null;
  const ignoreProps = new Set([
    "dep", "__v_raw", "__v_skip", "_value", "__ob__",
    "prevDep", "nextDep", "prevSub", "nextSub", "deps", "subs",
    "__vueParentComponent", "parent", "provides"
  ]);
  const queue = [rootObject];
  const visited = new Set([rootObject]);
  let steps = 0;
  while (queue.length > 0 && steps++ < 5000) {
    const obj = queue.shift();
    if (obj && typeof obj === "object" && Object.prototype.hasOwnProperty.call(obj, "authData")) {
      const value = obj.authData;
      if (value && value.uin) return value;
    }
    for (const prop in obj) {
      if (!Object.prototype.hasOwnProperty.call(obj, prop)) continue;
      if (ignoreProps.has(prop)) continue;
      try {
        const child = obj[prop];
        if (child && typeof child === "object" && !visited.has(child)) {
          visited.add(child);
          queue.push(child);
        }
      } catch (e) {
        /* 忽略不可访问属性 */
      }
    }
  }
  return null;
}

function getAuthData() {
  if (cachedAuthData && Date.now() - authCachedAt < 60000) return cachedAuthData;
  try {
    const auth =
      typeof app !== "undefined" &&
      app?.__vue_app__?.config?.globalProperties?.$store?.state?.common_Auth?.authData;
    if (auth && auth.uin) {
      cachedAuthData = auth;
      authCachedAt = Date.now();
      return auth;
    }
  } catch (e) {
    /* 旧路径不可用 */
  }
  try {
    const root = (typeof app !== "undefined" && app) || window.app;
    const found = bfsFindAuthData(root);
    if (found) {
      cachedAuthData = found;
      authCachedAt = Date.now();
      return found;
    }
  } catch (e) {
    /* 搜索失败 */
  }
  return null;
}

/* ============================ 原生调用封装 ============================ */

async function sendText(chatType, peerUid, content) {
  return API.invokeNative(
    "ntApi",
    "nodeIKernelMsgService/sendMsg",
    false,
    {
      msgId: "0",
      peer: { chatType, peerUid: String(peerUid), guildId: "" },
      msgElements: [
        {
          elementType: 1,
          elementId: "",
          textElement: {
            content,
            atType: 0,
            atUid: "",
            atTinyId: "",
            atNtUid: ""
          }
        }
      ],
      msgAttributeInfos: new Map()
    },
    null
  );
}

async function notifySelf(authData, text) {
  if (!authData || !authData.uid) return;
  try {
    await sendText(1, authData.uid, text);
  } catch (e) {
    log("通知发送失败:", e);
  }
}

async function grabRedBag(msg, wallet, cfg) {
  const authData = getAuthData();
  const selfUin = String(authData?.uin || "");
  const nickname = authData?.nickName || "";
  const chatType = Number(msg.chatType || 0);
  const peerUid = String(msg.peerUid || "");
  const title =
    wallet?.receiver?.title || wallet?.redBag?.title || wallet?.wishing || "";

  // 口令红包：先把口令发出去，发送失败或返回结果不明确则放弃领取
  if (Number(wallet?.redChannel) === 32) {
    if (!title || String(title).length > 500) {
      log("口令红包标题为空或过长，放弃领取");
      return { ok: false, reason: "口令无效" };
    }
    log("口令红包，发送口令:", title);
    const sendResult = await sendText(chatType, peerUid, title);
    if (
      !sendResult ||
      sendResult.result !== 0 ||
      (sendResult.errMsg && sendResult.errMsg !== "")
    ) {
      log("口令发送失败，放弃领取:", sendResult);
      return { ok: false, reason: "口令发送失败" };
    }
    await sleep(400);
  }

  const recvUin = chatType === 1 ? selfUin : peerUid;
  // 说明：第 4 个参数 { timeout: 5000 } 按已跑通的调用形态原样透传；
  // 实际 IPC 超时由 preload 的 IPC_TIMEOUT 控制。
  const grabResult = await API.invokeNative(
    "ntApi",
    "nodeIKernelMsgService/grabRedBag",
    false,
    {
      grabRedBagReq: {
        recvUin,
        recvType: chatType,
        peerUid,
        name: nickname,
        pcBody: wallet?.pcBody,
        wishing: title,
        msgSeq: msg.msgSeq,
        index: wallet?.stringIndex
      }
    },
    { timeout: 5000 }
  );

  const rsp = grabResult?.grabRedBagRsp;
  if (!rsp) {
    log("grabRedBag 返回异常:", grabResult);
    return { ok: false, reason: grabResult?.errMsg || "grabRedBagRsp 为空" };
  }

  const amountCents = parseInt(rsp?.recvdOrder?.amount, 10) || 0;
  return {
    ok: amountCents > 0,
    amountCents,
    reason: amountCents > 0 ? "" : "红包已被领完或无法领取"
  };
}

/* ============================ 消息处理 ============================ */

function matchList(list, values) {
  if (!Array.isArray(list) || list.length === 0) return false;
  const strValues = values
    .filter((v) => v !== undefined && v !== null && String(v).trim() !== "")
    .map((v) => String(v).trim());
  return list.some((item) => {
    const s = String(item ?? "").trim();
    return s !== "" && strValues.includes(s);
  });
}

function keywordHit(list, text) {
  if (!Array.isArray(list) || list.length === 0) return false;
  const lower = String(text || "").toLowerCase();
  return list.some((w) => {
    const s = String(w ?? "").trim().toLowerCase();
    return s !== "" && lower.includes(s);
  });
}

const BILL_TTL_MS = 10 * 60 * 1000;
let billOpCount = 0;

function pruneHandledBills(force = false) {
  const now = Date.now();
  if (!force && billOpCount++ % 200 !== 0 && handledBills.size <= 4000) return;
  for (const [k, t] of handledBills) {
    if (now - t > BILL_TTL_MS) handledBills.delete(k);
  }
  while (handledBills.size > 4000) {
    const first = handledBills.keys().next().value;
    handledBills.delete(first);
  }
}

function markHandled(billNo) {
  pruneHandledBills();
  const now = Date.now();
  const prev = handledBills.get(billNo);
  if (prev !== undefined && now - prev < BILL_TTL_MS) return false;
  handledBills.set(billNo, now);
  return true;
}

function isFreshMsgTime(msgTime, windowMs = 30000) {
  const n = Number(msgTime || 0);
  if (!n) return false;
  const ms = n > 1e12 ? n : n * 1000; // 兼容秒/毫秒
  return Date.now() - ms <= windowMs;
}

async function handleWallet(msg, wallet) {
  const cfg = await loadConfig();
  if (!cfg.enabled) return;

  const chatType = Number(msg.chatType || 0);
  if (chatType !== 2 && !cfg.includePrivate) return;

  const title =
    wallet?.receiver?.title || wallet?.redBag?.title || wallet?.wishing || "";
  const authData = getAuthData();
  const selfUin = String(authData?.uin || "");
  const senderUin = String(msg.senderUin || "");
  const senderName =
    msg.sendRemarkName || msg.sendMemberName || msg.sendNickName || senderUin || "未知";
  const groupName = msg.peerName || String(msg.peerUid || "");
  const groupKey = String(msg.peerUid || msg.peerUin || "");

  const groupValues = [msg.peerUid, msg.peerUin, msg.peerName];
  const senderValues = [msg.senderUin, msg.sendRemarkName, msg.sendMemberName, msg.sendNickName];

  // 黑名单
  if (matchList(cfg.blacklistGroups, groupValues)) return;
  if (matchList(cfg.blacklistUsers, senderValues)) return;
  if (keywordHit(cfg.blacklistKeywords, title)) return;

  // 白名单（为空表示不限）
  if (
    Array.isArray(cfg.whitelistGroups) &&
    cfg.whitelistGroups.length > 0 &&
    !matchList(cfg.whitelistGroups, groupValues)
  ) {
    return;
  }
  if (
    Array.isArray(cfg.whitelistUsers) &&
    cfg.whitelistUsers.length > 0 &&
    !matchList(cfg.whitelistUsers, senderValues)
  ) {
    return;
  }
  if (
    Array.isArray(cfg.whitelistKeywords) &&
    cfg.whitelistKeywords.length > 0 &&
    !keywordHit(cfg.whitelistKeywords, title)
  ) {
    return;
  }

  // 不抢自己的红包
  if (cfg.skipSelf && selfUin && senderUin === selfUin) return;

  // 防检测暂停
  if (groupKey && pausedGroups.has(groupKey)) {
    const until = pausedGroups.get(groupKey);
    if (Date.now() < until) return;
    pausedGroups.delete(groupKey);
  }

  // 过滤全部通过后才占坑；兜底键含群/发送者信息避免跨群碰撞
  const billNo = String(
    wallet?.billNo ||
      wallet?.grabedMsg?.billNo ||
      wallet?.redBag?.billNo ||
      `${msg.peerUid || msg.peerUin || msg.chatType}:${msg.senderUin || ""}:${
        msg.msgSeq ?? ""
      }:${wallet?.stringIndex ?? ""}:${msg.msgTime ?? ""}`
  );
  if (!markHandled(billNo)) return;

  // 仅通知模式
  if (cfg.notifyOnly) {
    void notifySelf(
      authData,
      `[红包监听] 群"${groupName}" 成员"${senderName}" 发送了红包：${title}`
    );
    return;
  }

  // 延迟
  let delay = 0;
  if (cfg.randomDelay) {
    delay = randomInt(cfg.delayMinMs, cfg.delayMaxMs);
  } else {
    delay = Math.max(0, Number(cfg.delayMinMs) || 0);
  }
  if (delay > 0) await sleep(delay);

  const t0 = Date.now();
  const result = await grabRedBag(msg, wallet, cfg);
  const elapsed = Date.now() - t0;

  if (!result.ok) {
    log(`领取失败: ${result.reason || "未知"} | 群 ${groupName} | 耗时 ${elapsed}ms`);
    void notifySelf(
      authData,
      `[红包助手] 群"${groupName}" 成员"${senderName}" 的红包未领到：${result.reason || "未知"}`
    );
    return;
  }

  const amount = result.amountCents / 100;
  log(
    `领取成功 ${amount.toFixed(2)} 元 | 群 ${groupName} | 发送者 ${senderName} | 耗时 ${elapsed}ms`
  );

  try {
    await API.addStat(1, amount);
  } catch (e) {
    /* 统计失败不影响领取 */
  }

  // 一分钱防检测：暂停该群
  if (cfg.pauseOnCent && result.amountCents === 1 && groupKey) {
    const pauseMs = Math.max(1, Number(cfg.pauseMinutes) || 5) * 60 * 1000;
    pausedGroups.set(groupKey, Date.now() + pauseMs);
    log(`抢到一分钱，暂停群 ${groupName} ${(pauseMs / 60000).toFixed(0)} 分钟`);
  }

  // 通知 + 感谢语脱离主路径，不阻塞同批后续红包
  void runPostClaim(cfg, msg, authData, {
    amount,
    senderName,
    groupName,
    senderUin,
    selfUin
  }).catch((e) => log("通知/感谢异常:", e));
}

async function runPostClaim(cfg, msg, authData, info) {
  const { amount, senderName, groupName, senderUin, selfUin } = info;
  if (cfg.notifySelf && authData?.uid) {
    await notifySelf(
      authData,
      `[红包助手] 在群"${groupName}"抢到 ${amount.toFixed(2)} 元（发送者：${senderName}）`
    );
  }
  if (
    Array.isArray(cfg.thanks) &&
    cfg.thanks.length > 0 &&
    senderUin !== selfUin &&
    Number(msg.chatType) === 2 &&
    isFreshMsgTime(msg.msgTime)
  ) {
    const phrase = cfg.thanks[Math.floor(Math.random() * cfg.thanks.length)];
    await sleep(randomInt(cfg.thanksDelayMinMs, cfg.thanksDelayMaxMs));
    try {
      await sendText(2, msg.peerUid, phrase);
    } catch (e) {
      log("感谢语发送失败:", e);
    }
  }
}

/* ============================ 并发调度 ============================ */

const MAX_CONCURRENT_WALLETS = 8;
let activeWallets = 0;
const walletQueue = [];

function pumpWallets() {
  while (activeWallets < MAX_CONCURRENT_WALLETS && walletQueue.length > 0) {
    const [msg, wallet] = walletQueue.shift();
    activeWallets++;
    handleWallet(msg, wallet)
      .catch((e) => console.error("[GrabRedBag] handle message error:", e))
      .finally(() => {
        activeWallets--;
        pumpWallets();
      });
  }
}

function scheduleWallet(msg, wallet) {
  walletQueue.push([msg, wallet]);
  pumpWallets();
}

async function onRecvMsg(payload) {
  if (!payload || !Array.isArray(payload.msgList)) return;
  for (const msg of payload.msgList) {
    try {
      let wallet = null;
      for (const el of msg.elements || []) {
        if (el && el.elementType === 9 && el.walletElement) {
          wallet = el.walletElement;
          break;
        }
      }
      if (!wallet) continue;
      scheduleWallet(msg, wallet);
    } catch (e) {
      console.error("[GrabRedBag] handle message error:", e);
    }
  }
}

/* ============================ 订阅 / 激活群聊 ============================ */

async function activateGroups(groups) {
  if (!Array.isArray(groups)) return;
  for (const g of groups) {
    const peer = g?.groupCode || g?.groupUin || g?.peerUid;
    if (!peer) continue;
    const key = String(peer);
    if (activatedGroups.has(key)) continue;
    activatedGroups.add(key);
    try {
      await API.invokeNative(
        "ns-ntApi",
        "nodeIKernelMsgService/getAioFirstViewLatestMsgsAndAddActiveChat",
        false,
        { peer: { chatType: 2, peerUid: key, guildId: "" }, cnt: 0 },
        null
      );
    } catch (e) {
      /* 部分版本没有该接口 */
    }
  }
}

async function activateAllGroups() {
  try {
    const res = await API.invokeNative("ns-NodeStoreApi", "getGroupList", false);
    const groups =
      res?.groupList ||
      res?.groups ||
      res?.data?.groupList ||
      (Array.isArray(res) ? res : []);
    if (Array.isArray(groups) && groups.length > 0) await activateGroups(groups);
  } catch (e) {
    /* ignore */
  }
}

function ensureSubscribed() {
  if (!API || subscribed || !isChatWindow()) return;
  subscribed = true;
  API.subscribeEvent("nodeIKernelMsgListener/onRecvMsg", (payload) => {
    onRecvMsg(payload).catch((e) => console.error("[GrabRedBag] onRecvMsg error:", e));
  });
  log("已订阅红包消息事件");

  for (const evName of [
    "nodeIKernelGroupListener/onGroupListUpdate",
    "onGroupListUpdate"
  ]) {
    try {
      API.subscribeEvent(evName, (payload) => {
        if (payload && payload.groupList) activateGroups(payload.groupList);
      });
    } catch (e) {
      /* ignore */
    }
  }

  activateAllGroups();
}

function tryAttach() {
  if (isChatWindow()) ensureSubscribed();
}

window.addEventListener("hashchange", tryAttach);
try {
  if (typeof navigation !== "undefined") {
    navigation.addEventListener("navigatesuccess", tryAttach);
  }
} catch (e) {
  /* ignore */
}
tryAttach();

/* ============================ 设置界面 ============================ */

async function buildSettings(view) {
  const cfg = await loadConfig(true);
  const wrap = document.createElement("div");
  wrap.style.cssText =
    "padding:16px;font:14px/1.6 system-ui,-apple-system,'Microsoft YaHei',sans-serif;color:inherit;max-width:820px;";

  wrap.innerHTML = `
    <h2 style="margin:0 0 4px;font-size:20px;">🧧 自动抢红包助手 Pro</h2>
    <div id="grp-stat-line" style="opacity:.75;margin-bottom:12px;"></div>

    <fieldset style="border:1px solid rgba(128,128,128,.35);border-radius:8px;padding:10px 14px;margin:0 0 12px;">
      <legend style="padding:0 6px;">基础</legend>
      <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:6px 18px;">
        <label><input type="checkbox" id="grp-enabled"> 启用自动抢红包</label>
        <label><input type="checkbox" id="grp-notifyOnly"> 仅通知不领取</label>
        <label><input type="checkbox" id="grp-skipSelf"> 不抢自己发的红包</label>
        <label><input type="checkbox" id="grp-notifySelf"> 结果通知给自己</label>
        <label><input type="checkbox" id="grp-pauseOnCent"> 抢到 0.01 元暂停该群</label>
        <label><input type="checkbox" id="grp-includePrivate"> 也抢私聊红包</label>
      </div>
    </fieldset>

    <fieldset style="border:1px solid rgba(128,128,128,.35);border-radius:8px;padding:10px 14px;margin:0 0 12px;">
      <legend style="padding:0 6px;">延迟（毫秒）</legend>
      <div style="display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center;">
        <label><input type="checkbox" id="grp-randomDelay"> 随机延迟</label>
        <label>最小 <input type="number" id="grp-delayMinMs" min="0" step="10" style="width:90px;"> ms</label>
        <label>最大 <input type="number" id="grp-delayMaxMs" min="0" step="10" style="width:90px;"> ms</label>
        <label>一分钱暂停 <input type="number" id="grp-pauseMinutes" min="1" step="1" style="width:70px;"> 分钟</label>
      </div>
      <div style="opacity:.7;margin-top:6px;">追求最快：取消“随机延迟”，最小延迟填 0。</div>
    </fieldset>

    <fieldset style="border:1px solid rgba(128,128,128,.35);border-radius:8px;padding:10px 14px;margin:0 0 12px;">
      <legend style="padding:0 6px;">过滤（每行一个，精确匹配群号/peerUid/群名/QQ号/昵称）</legend>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
        <label>白名单群<br><textarea id="grp-whitelistGroups" rows="3" style="width:100%;box-sizing:border-box;"></textarea></label>
        <label>黑名单群<br><textarea id="grp-blacklistGroups" rows="3" style="width:100%;box-sizing:border-box;"></textarea></label>
        <label>白名单发送者<br><textarea id="grp-whitelistUsers" rows="3" style="width:100%;box-sizing:border-box;"></textarea></label>
        <label>黑名单发送者<br><textarea id="grp-blacklistUsers" rows="3" style="width:100%;box-sizing:border-box;"></textarea></label>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:8px;">
        <label>关键词白名单（红包标题包含才抢）<br><textarea id="grp-whitelistKeywords" rows="2" style="width:100%;box-sizing:border-box;"></textarea></label>
        <label>关键词黑名单（红包标题包含则不抢）<br><textarea id="grp-blacklistKeywords" rows="2" style="width:100%;box-sizing:border-box;"></textarea></label>
      </div>
    </fieldset>

    <fieldset style="border:1px solid rgba(128,128,128,.35);border-radius:8px;padding:10px 14px;margin:0 0 12px;">
      <legend style="padding:0 6px;">感谢语（每行一句，留空关闭）</legend>
      <textarea id="grp-thanks" rows="3" style="width:100%;box-sizing:border-box;"></textarea>
      <div style="display:flex;gap:18px;margin-top:6px;flex-wrap:wrap;">
        <label>最小延迟 <input type="number" id="grp-thanksDelayMinMs" min="0" step="100" style="width:90px;"> ms</label>
        <label>最大延迟 <input type="number" id="grp-thanksDelayMaxMs" min="0" step="100" style="width:90px;"> ms</label>
      </div>
    </fieldset>

    <div style="display:flex;gap:12px;align-items:center;">
      <button id="grp-save" style="padding:6px 18px;border-radius:6px;border:1px solid rgba(128,128,128,.5);cursor:pointer;">保存设置</button>
      <span id="grp-save-status" style="opacity:.8;"></span>
    </div>
  `;

  view.appendChild(wrap);

  const $ = (id) => wrap.querySelector("#" + id);
  const statLine = $("grp-stat-line");
  statLine.textContent = `累计领取 ${Number(cfg.statsCount) || 0} 个，共 ${(
    Number(cfg.statsAmount) || 0
  ).toFixed(2)} 元`;

  const boolIds = [
    "enabled",
    "notifyOnly",
    "skipSelf",
    "notifySelf",
    "pauseOnCent",
    "includePrivate",
    "randomDelay"
  ];
  for (const key of boolIds) $("#grp-" + key).checked = !!cfg[key];

  const numIds = [
    "delayMinMs",
    "delayMaxMs",
    "pauseMinutes",
    "thanksDelayMinMs",
    "thanksDelayMaxMs"
  ];
  for (const key of numIds) $("#grp-" + key).value = Number(cfg[key]) || 0;

  const listIds = [
    "whitelistGroups",
    "blacklistGroups",
    "whitelistUsers",
    "blacklistUsers",
    "whitelistKeywords",
    "blacklistKeywords",
    "thanks"
  ];
  for (const key of listIds) $("#grp-" + key).value = (cfg[key] || []).join("\n");

  const parseList = (text) =>
    String(text || "")
      .split(/[\n,，]+/)
      .map((s) => s.trim())
      .filter(Boolean);

  const status = $("grp-save-status");
  let saving = false;
  $("grp-save").addEventListener("click", async () => {
    if (saving) return;
    saving = true;
    status.textContent = "保存中…";
    try {
      const patch = {};
      for (const key of boolIds) patch[key] = !!$("#grp-" + key).checked;
      for (const key of numIds) patch[key] = Number($("#grp-" + key).value) || 0;
      for (const key of listIds) patch[key] = parseList($("#grp-" + key).value);
      const updated = await API.setConfig(patch);
      currentConfig = updated;
      lastCfgFetch = Date.now();
      status.textContent = "已保存 ✓";
      const sl = $("grp-stat-line");
      if (sl && updated) {
        sl.textContent = `累计领取 ${Number(updated.statsCount) || 0} 个，共 ${(
          Number(updated.statsAmount) || 0
        ).toFixed(2)} 元`;
      }
      setTimeout(() => (status.textContent = ""), 2500);
    } catch (e) {
      status.textContent = "保存失败：" + e;
    } finally {
      saving = false;
    }
  });
}

export const onSettingWindowCreated = async (view) => {
  try {
    if (!API) return;
    await buildSettings(view);
  } catch (e) {
    console.error("[GrabRedBag] settings error:", e);
  }
};
