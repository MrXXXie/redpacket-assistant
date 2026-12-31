"use strict";
// NapCat 自动抢红包插件 Pro
// 依赖 NapCat 暴露的 msgService.grabRedBag（NTQQ 原生能力）。
// 关键点：grabRedBag 参数必须平铺（不要用 grabRedBagReq 包裹），
// pcBody 与 stringIndex 直接传原始类数组对象，不能转普通数组。
Object.defineProperty(exports, "__esModule", { value: true });
exports.plugin_cleanup = exports.plugin_onmessage = exports.plugin_set_config = exports.plugin_get_config = exports.plugin_init = void 0;
const fs = require("fs");
const path = require("path");
const DEFAULT_CONFIG = {
    enabled: true,
    notifyOnly: false,
    includePrivate: false,
    skipSelf: true,
    useRandomDelay: true,
    delayMin: 30,
    delayMax: 200,
    antiDetect: false,
    antiDetectPauseMin: 5,
    thanksMsgs: [],
    notifyTarget: "",
    notifyTargetType: "private",
    blockType: "none",
    whitelistGroups: [],
    whitelistUsers: [],
    whitelistKeywords: [],
    blacklistGroups: [],
    blacklistUsers: [],
    blacklistKeywords: [],
    stopByTime: false,
    stopStartTime: "00:00",
    stopEndTime: "06:00",
    totalGrabbed: 0,
    totalAmount: 0,
    masterQQ: ""
};
// ==================== 运行时状态 ====================
let config = { ...DEFAULT_CONFIG };
let configPath = "";
let logger = console;
let selfUin = "";
const grabbedBillNos = new Set();
const pausedGroups = new Map();
let configWatcher = null;
// ==================== 工具 ====================
function log(...args) {
    logger?.info?.("[抢红包]", ...args) ?? console.log("[抢红包]", ...args);
}
function logErr(...args) {
    logger?.error?.("[抢红包]", ...args) ?? console.error("[抢红包]", ...args);
}
function sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
}
function randomInt(min, max) {
    const lo = Math.max(0, Number(min) || 0);
    const hi = Math.max(lo, Number(max) || lo);
    return Math.floor(Math.random() * (hi - lo + 1)) + lo;
}
function isInTimeRange(start, end) {
    const now = new Date();
    const cur = now.getHours() * 60 + now.getMinutes();
    const [sh, sm] = String(start || "00:00").split(":").map(Number);
    const [eh, em] = String(end || "00:00").split(":").map(Number);
    const s = (sh || 0) * 60 + (sm || 0);
    const e = (eh || 0) * 60 + (em || 0);
    return s < e ? cur >= s && cur < e : cur >= s || cur < e;
}
function asList(v) {
    if (Array.isArray(v))
        return v.map((x) => String(x).trim()).filter(Boolean);
    if (typeof v === "string")
        return v
            .split(/[\n,，]+/)
            .map((x) => x.trim())
            .filter(Boolean);
    return [];
}
function loadConfig() {
    try {
        if (configPath && fs.existsSync(configPath)) {
            Object.assign(config, JSON.parse(fs.readFileSync(configPath, "utf8")));
        }
    }
    catch (e) {
        logErr("加载配置失败", e);
    }
    for (const key of [
        "whitelistGroups",
        "whitelistUsers",
        "whitelistKeywords",
        "blacklistGroups",
        "blacklistUsers",
        "blacklistKeywords",
        "thanksMsgs"
    ]) {
        config[key] = asList(config[key]);
    }
}
function saveConfig() {
    try {
        if (!configPath)
            return;
        fs.mkdirSync(path.dirname(configPath), { recursive: true });
        fs.writeFileSync(configPath, JSON.stringify(config, null, 2), "utf8");
    }
    catch (e) {
        logErr("保存配置失败", e);
    }
}
function markHandled(billNo) {
    if (grabbedBillNos.has(billNo))
        return false;
    grabbedBillNos.add(billNo);
    if (grabbedBillNos.size > 4000) {
        const first = grabbedBillNos.values().next().value;
        grabbedBillNos.delete(first);
    }
    return true;
}
// ==================== 发消息 ====================
async function sendMsg(ctx, target, text) {
    try {
        const action = target.type === "group" ? "send_group_msg" : "send_private_msg";
        const idKey = target.type === "group" ? "group_id" : "user_id";
        await ctx?.actions?.call?.(action, { [idKey]: target.id, message: [{ type: "text", data: { text } }] }, ctx?.adapterName, ctx?.pluginManager?.config);
    }
    catch (e) {
        logErr("发送消息失败", e);
    }
}
async function sendGroupText(ctx, groupId, text) {
    await sendMsg(ctx, { type: "group", id: groupId }, text);
}
async function sendNotify(ctx, text) {
    if (config.masterQQ)
        await sendMsg(ctx, { type: "private", id: config.masterQQ }, text);
    else if (config.notifyTarget)
        await sendMsg(ctx, { type: config.notifyTargetType, id: config.notifyTarget }, text);
    else if (selfUin)
        await sendMsg(ctx, { type: "private", id: selfUin }, text);
}
function extractWalletFromEvent(event) {
    const evAny = event || {};
    const build = (container, walletElement) => ({
        walletElement,
        peerUid: String(container?.peerUid || ""),
        peerUin: String(container?.peerUin || event?.group_id || event?.user_id || ""),
        senderUin: String(event?.user_id || container?.senderUin || ""),
        senderName: container?.sendRemarkName ||
            container?.sendMemberName ||
            container?.sendNickName ||
            event?.sender?.nickname ||
            "",
        peerName: String(container?.peerName || event?.group_id || ""),
        chatType: Number(container?.chatType ?? (event?.message_type === "group" ? 2 : 1)),
        msgSeq: String(container?.msgSeq || "")
    });
    if (evAny.raw?.elements) {
        for (const el of evAny.raw.elements) {
            if (el?.elementType === 9 && el.walletElement)
                return build(evAny.raw, el.walletElement);
        }
    }
    for (const key of Object.keys(evAny)) {
        const val = evAny[key];
        if (val && typeof val === "object" && Array.isArray(val.elements)) {
            for (const el of val.elements) {
                if (el?.elementType === 9 && el.walletElement)
                    return build(val, el.walletElement);
            }
        }
    }
    return null;
}
// ==================== 过滤 ====================
function matchList(list, values) {
    if (!list || list.length === 0)
        return false;
    const vals = values
        .filter((v) => v !== undefined && v !== null && String(v).trim() !== "")
        .map((v) => String(v).trim());
    return list.some((item) => vals.includes(String(item).trim()));
}
function keywordHit(list, text) {
    if (!list || list.length === 0)
        return false;
    const lower = String(text || "").toLowerCase();
    return list.some((w) => w && lower.includes(String(w).toLowerCase()));
}
function shouldGrab(event, info) {
    const title = info.walletElement?.receiver?.title || info.walletElement?.redBag?.title || "";
    const groupValues = [info.peerUid, info.peerUin, info.peerName];
    const senderValues = [info.senderUin, info.senderName];
    if (matchList(config.blacklistGroups, groupValues))
        return false;
    if (matchList(config.blacklistUsers, senderValues))
        return false;
    if (keywordHit(config.blacklistKeywords, title))
        return false;
    if (config.blockType === "whitelist") {
        const groupOk = config.whitelistGroups.length === 0 || matchList(config.whitelistGroups, groupValues);
        const userOk = config.whitelistUsers.length === 0 || matchList(config.whitelistUsers, senderValues);
        const kwOk = config.whitelistKeywords.length === 0 || keywordHit(config.whitelistKeywords, title);
        return groupOk && userOk && kwOk;
    }
    if (config.blockType === "none") {
        // 未启用白名单模式时，空列表不限制，非空还是按“额外过滤”处理
        const groupOk = config.whitelistGroups.length === 0 || matchList(config.whitelistGroups, groupValues);
        const userOk = config.whitelistUsers.length === 0 || matchList(config.whitelistUsers, senderValues);
        return groupOk && userOk;
    }
    return true;
}
// ==================== 抢红包核心 ====================
async function handleRedBag(ctx, info) {
    const startTime = Date.now();
    const wallet = info.walletElement;
    const billNo = String(wallet?.billNo || wallet?.grabedMsg?.billNo || wallet?.redBag?.billNo || "");
    if (!billNo) {
        log("无法获取 billNo，跳过");
        return;
    }
    if (!markHandled(billNo))
        return;
    const groupId = info.peerUin || info.peerUid;
    const groupKey = String(groupId || "");
    if (groupKey && pausedGroups.has(groupKey)) {
        const until = pausedGroups.get(groupKey);
        if (Date.now() < until) {
            log(`群 ${groupKey} 防检测暂停中，跳过`);
            return;
        }
        pausedGroups.delete(groupKey);
    }
    if (config.stopByTime && isInTimeRange(config.stopStartTime, config.stopEndTime)) {
        log("当前处于禁用时间段，跳过");
        return;
    }
    const selfInfo = ctx?.core?.selfInfo || {};
    const self = String(selfInfo?.uin || selfUin || "");
    const selfNick = selfInfo?.nick || self;
    if (config.skipSelf && self && String(info.senderUin) === self) {
        log("自己发的红包，跳过");
        return;
    }
    const title = wallet?.receiver?.title || wallet?.redBag?.title || "";
    if (config.notifyOnly) {
        await sendNotify(ctx, `🧧 检测到红包\n群: ${info.peerName}(${groupId})\n发送者: ${info.senderName}(${info.senderUin})`);
        return;
    }
    const delay = config.useRandomDelay
        ? randomInt(config.delayMin, config.delayMax)
        : Math.max(0, Number(config.delayMin) || 0);
    if (delay > 0)
        await sleep(delay);
    // 口令红包
    if (Number(wallet?.redChannel) === 32 && title && groupId) {
        log("口令红包，发送口令:", title);
        await sendGroupText(ctx, String(groupId), title);
        await sleep(400);
    }
    try {
        const msgService = ctx?.core?.context?.session?.getMsgService?.();
        if (!msgService || typeof msgService.grabRedBag !== "function") {
            log("grabRedBag API 不可用（NapCat 版本不支持或未登录）");
            return;
        }
        // 已验证格式：平铺 + 原始 pcBody/stringIndex（类数组对象），不要转换
        const params = {
            recvUin: info.chatType === 1 ? self : groupId,
            recvType: info.chatType,
            peerUid: info.peerUid,
            name: selfNick,
            pcBody: wallet?.pcBody,
            wishing: title,
            msgSeq: info.msgSeq,
            index: wallet?.stringIndex
        };
        const grabPromise = msgService.grabRedBag(params);
        const result = await Promise.race([
            grabPromise,
            sleep(3000).then(() => "timeout")
        ]);
        let amountCents = 0;
        if (result !== "timeout" && result) {
            const rsp = result?.grabRedBagRsp || result;
            amountCents = parseInt(rsp?.recvdOrder?.amount, 10) || 0;
        }
        else if (result === "timeout") {
            log("grabRedBag 3 秒内未返回，结果可能通过 listener 回调");
        }
        const elapsed = Date.now() - startTime;
        if (amountCents > 0) {
            const amount = amountCents / 100;
            log(`✅ 抢到 ${amount.toFixed(2)} 元 | 群 ${info.peerName}(${groupId}) | 发送者 ${info.senderName}(${info.senderUin}) | 耗时 ${elapsed}ms`);
            config.totalGrabbed++;
            config.totalAmount = Math.round((config.totalAmount + amount) * 100) / 100;
            saveConfig();
            await sendNotify(ctx, `🧧 抢到 ${amount.toFixed(2)} 元\n群: ${info.peerName}(${groupId})\n发送者: ${info.senderName}(${info.senderUin})\n累计: ${config.totalGrabbed} 次 / ${config.totalAmount.toFixed(2)} 元`);
            if (!config.skipSelf ||
                !self ||
                String(info.senderUin) !== self) {
                if (config.thanksMsgs.length > 0 && info.chatType === 2 && groupId) {
                    const phrase = config.thanksMsgs[randomInt(0, config.thanksMsgs.length - 1)];
                    await sleep(randomInt(2500, 5000));
                    await sendGroupText(ctx, String(groupId), phrase);
                }
            }
            if (config.antiDetect && amountCents === 1 && groupKey) {
                const pauseMs = Math.max(1, Number(config.antiDetectPauseMin) || 5) * 60 * 1000;
                pausedGroups.set(groupKey, Date.now() + pauseMs);
                log(`抢到一分钱，暂停群 ${groupKey} ${pauseMs / 60000} 分钟`);
            }
        }
        else {
            log(`未抢到 | 群 ${info.peerName}(${groupId}) | 发送者 ${info.senderName}(${info.senderUin}) | 返回: ${JSON.stringify(result)?.slice(0, 300)}`);
        }
    }
    catch (e) {
        logErr("抢红包失败", e);
    }
}
// ==================== 指令 ====================
function isMaster(userId) {
    const uid = String(userId);
    return config.masterQQ ? uid === config.masterQQ : uid === selfUin;
}
async function reply(ctx, event, text) {
    if (event?.message_type === "group" && event?.group_id) {
        await sendGroupText(ctx, String(event.group_id), text);
    }
    else {
        await sendMsg(ctx, { type: "private", id: String(event.user_id || "") }, text);
    }
}
async function handleCommand(ctx, event, raw) {
    if (!raw.startsWith("#抢红包") && !raw.startsWith("#红包"))
        return;
    if (!isMaster(event?.user_id))
        return;
    const cmd = raw.replace(/^#(抢红包|红包)\s*/, "").trim();
    if (!cmd || cmd === "状态" || cmd === "帮助") {
        const lines = [
            `🧧 自动抢红包 ${config.enabled ? "✅ 已启用" : "❌ 已禁用"}`,
            `📊 累计: ${config.totalGrabbed} 次 / ${config.totalAmount.toFixed(2)} 元`,
            `🔔 仅通知: ${config.notifyOnly ? "是" : "否"}`,
            `⏱ 延迟: ${config.useRandomDelay ? `${config.delayMin}-${config.delayMax}ms` : `${config.delayMin}ms`}`,
            `🛡 防检测: ${config.antiDetect ? `开启(暂停${config.antiDetectPauseMin}分钟)` : "关闭"}`,
            `🚫 过滤: ${config.blockType}`,
            `⏰ 时间禁用: ${config.stopByTime ? `${config.stopStartTime}-${config.stopEndTime}` : "关闭"}`,
            "",
            "指令：",
            "#红包 开启 / 关闭",
            "#红包 仅通知 开启 / 关闭",
            "#红包 延迟 <最小> <最大>",
            "#红包 延迟 关闭",
            "#红包 防检测 开启 [分钟] / 防检测 关闭",
            "#红包 过滤 none|whitelist|blacklist",
            "#红包 白名单|黑名单 群|用户 添加|删除 <ID>",
            "#红包 关键词 白名单|黑名单 添加|删除 <词>",
            "#红包 时间 开启|关闭 [开始] [结束]",
            "#红包 感谢 添加|删除|列表 [消息]",
            "#红包 主人 <QQ>",
            "#红包 重置统计"
        ];
        await reply(ctx, event, lines.join("\n"));
        return;
    }
    if (cmd === "开启") {
        config.enabled = true;
        saveConfig();
        await reply(ctx, event, "✅ 已开启自动抢红包");
        return;
    }
    if (cmd === "关闭") {
        config.enabled = false;
        saveConfig();
        await reply(ctx, event, "❌ 已关闭自动抢红包");
        return;
    }
    if (cmd === "仅通知 开启" || cmd === "仅通知开启") {
        config.notifyOnly = true;
        saveConfig();
        await reply(ctx, event, "✅ 已开启仅通知模式");
        return;
    }
    if (cmd === "仅通知 关闭" || cmd === "仅通知关闭") {
        config.notifyOnly = false;
        saveConfig();
        await reply(ctx, event, "✅ 已关闭仅通知模式");
        return;
    }
    const delayMatch = cmd.match(/^延迟\s+(\d+)\s+(\d+)$/);
    if (delayMatch) {
        config.useRandomDelay = true;
        config.delayMin = parseInt(delayMatch[1], 10);
        config.delayMax = parseInt(delayMatch[2], 10);
        saveConfig();
        await reply(ctx, event, `✅ 延迟已设置: ${config.delayMin}-${config.delayMax}ms`);
        return;
    }
    if (cmd === "延迟 关闭" || cmd === "延迟关闭") {
        config.useRandomDelay = false;
        saveConfig();
        await reply(ctx, event, "✅ 已关闭随机延迟");
        return;
    }
    const antiMatch = cmd.match(/^防检测\s+(开启|关闭)\s*(\d+)?$/);
    if (antiMatch) {
        config.antiDetect = antiMatch[1] === "开启";
        if (antiMatch[2])
            config.antiDetectPauseMin = parseInt(antiMatch[2], 10);
        saveConfig();
        await reply(ctx, event, config.antiDetect
            ? `✅ 防检测已开启，暂停 ${config.antiDetectPauseMin} 分钟`
            : "✅ 防检测已关闭");
        return;
    }
    const filterMatch = cmd.match(/^过滤\s+(none|whitelist|blacklist|无|白名单|黑名单)$/);
    if (filterMatch) {
        const v = filterMatch[1];
        config.blockType =
            v === "白名单" ? "whitelist" : v === "黑名单" ? "blacklist" : v;
        saveConfig();
        await reply(ctx, event, `✅ 过滤模式: ${config.blockType}`);
        return;
    }
    const blockMatch = cmd.match(/^(黑名单|白名单)\s+(群|用户)\s+(添加|删除)\s+(\S+)$/);
    if (blockMatch) {
        const [, listType, targetType, action, id] = blockMatch;
        const key = `${listType === "黑名单" ? "blacklist" : "whitelist"}${targetType === "群" ? "Groups" : "Users"}`;
        const list = config[key] || [];
        if (action === "添加") {
            if (!list.includes(id))
                list.push(id);
        }
        else {
            const idx = list.indexOf(id);
            if (idx >= 0)
                list.splice(idx, 1);
        }
        config[key] = list;
        saveConfig();
        await reply(ctx, event, `✅ 已更新 ${listType}${targetType}: ${id}`);
        return;
    }
    const kwMatch = cmd.match(/^关键词\s+(白名单|黑名单)\s+(添加|删除|列表)\s*(.*)$/);
    if (kwMatch) {
        const [, listType, action, word] = kwMatch;
        const key = (listType === "白名单" ? "whitelistKeywords" : "blacklistKeywords");
        const list = config[key] || [];
        if (action === "列表") {
            await reply(ctx, event, list.length ? list.join("\n") : "（空）");
            return;
        }
        if (action === "添加" && word) {
            if (!list.includes(word))
                list.push(word);
        }
        else if (action === "删除" && word) {
            const idx = list.indexOf(word);
            if (idx >= 0)
                list.splice(idx, 1);
        }
        config[key] = list;
        saveConfig();
        await reply(ctx, event, `✅ 已更新关键词${listType}`);
        return;
    }
    const timeMatch = cmd.match(/^时间\s+(开启|关闭)\s*(\d{1,2}:\d{2})?\s*(\d{1,2}:\d{2})?$/);
    if (timeMatch) {
        config.stopByTime = timeMatch[1] === "开启";
        if (timeMatch[2])
            config.stopStartTime = timeMatch[2];
        if (timeMatch[3])
            config.stopEndTime = timeMatch[3];
        saveConfig();
        await reply(ctx, event, config.stopByTime
            ? `✅ 时间禁用: ${config.stopStartTime}-${config.stopEndTime}`
            : "✅ 已关闭时间禁用");
        return;
    }
    const thanksMatch = cmd.match(/^感谢\s+(添加|删除|列表)\s*(.*)$/);
    if (thanksMatch) {
        const [, action, msg] = thanksMatch;
        if (action === "列表") {
            await reply(ctx, event, config.thanksMsgs.length
                ? config.thanksMsgs.map((m, i) => `${i + 1}. ${m}`).join("\n")
                : "（空）");
            return;
        }
        if (action === "添加" && msg) {
            config.thanksMsgs.push(msg);
            saveConfig();
            await reply(ctx, event, "✅ 已添加感谢消息");
            return;
        }
        if (action === "删除" && msg) {
            const idx = parseInt(msg, 10) - 1;
            if (idx >= 0 && idx < config.thanksMsgs.length) {
                config.thanksMsgs.splice(idx, 1);
                saveConfig();
                await reply(ctx, event, "✅ 已删除");
                return;
            }
            await reply(ctx, event, "❌ 序号无效");
            return;
        }
    }
    const masterMatch = cmd.match(/^主人\s+(\d+)$/);
    if (masterMatch) {
        config.masterQQ = masterMatch[1];
        saveConfig();
        await reply(ctx, event, `✅ 主人 QQ: ${config.masterQQ}`);
        return;
    }
    if (cmd === "重置统计") {
        config.totalGrabbed = 0;
        config.totalAmount = 0;
        saveConfig();
        await reply(ctx, event, "✅ 统计已重置");
        return;
    }
    await reply(ctx, event, "❌ 未知指令，发送 #红包 查看帮助");
}
// ==================== 插件生命周期 ====================
const plugin_init = async (ctx) => {
    logger = ctx?.logger || console;
    configPath = ctx?.configPath || "";
    selfUin = String(ctx?.selfUin || ctx?.bot?.uin || ctx?.core?.selfInfo?.uin || "");
    // 首次运行写入默认配置
    if (configPath && !fs.existsSync(configPath)) {
        fs.mkdirSync(path.dirname(configPath), { recursive: true });
        fs.writeFileSync(configPath, JSON.stringify(DEFAULT_CONFIG, null, 2), "utf8");
    }
    loadConfig();
    log(`初始化完成 | enabled=${config.enabled} | masterQQ=${config.masterQQ || selfUin || "未设置"}`);
    try {
        if (configPath && fs.existsSync(configPath)) {
            configWatcher = fs.watch(configPath, () => {
                try {
                    loadConfig();
                    log("配置已热重载");
                }
                catch {
                    /* ignore */
                }
            });
        }
    }
    catch {
        /* ignore */
    }
};
exports.plugin_init = plugin_init;
const plugin_get_config = async () => ({ ...config });
exports.plugin_get_config = plugin_get_config;
const plugin_set_config = async (ctx, newConfig) => {
    if (!configPath && ctx?.configPath)
        configPath = ctx.configPath;
    Object.assign(config, newConfig || {});
    for (const key of [
        "whitelistGroups",
        "whitelistUsers",
        "whitelistKeywords",
        "blacklistGroups",
        "blacklistUsers",
        "blacklistKeywords",
        "thanksMsgs"
    ]) {
        config[key] = asList(config[key]);
    }
    saveConfig();
};
exports.plugin_set_config = plugin_set_config;
const plugin_onmessage = async (ctx, event) => {
    if (!event || event.post_type !== "message")
        return;
    const raw = String(event.raw_message || "").trim();
    if (raw.startsWith("#抢红包") || raw.startsWith("#红包")) {
        await handleCommand(ctx, event, raw);
        return;
    }
    if (!config.enabled)
        return;
    const info = extractWalletFromEvent(event);
    if (!info)
        return;
    if (info.chatType !== 2 && !config.includePrivate)
        return;
    if (!shouldGrab(event, info)) {
        log(`过滤: 群 ${info.peerUin} 用户 ${info.senderUin}`);
        return;
    }
    await handleRedBag(ctx, info);
};
exports.plugin_onmessage = plugin_onmessage;
const plugin_cleanup = async () => {
    if (configWatcher) {
        configWatcher.close();
        configWatcher = null;
    }
    grabbedBillNos.clear();
    pausedGroups.clear();
    log("插件已清理");
};
exports.plugin_cleanup = plugin_cleanup;
