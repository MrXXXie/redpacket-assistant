// ============================================================
// Auto.js 6 自动抢红包脚本（微信 + QQ，无障碍点击方案）
// 需要：Android 手机安装 Auto.js 6（或同类支持无障碍的 JS 自动化）
//       并在系统设置里为 Auto.js 开启「无障碍服务」。
// 原理：
//   1. 监听通知，发现包含“红包”的通知后拉起对应 App；
//   2. 在聊天列表找到最新一条带「[微信红包] / [QQ红包]」的会话并点进去；
//   3. 在聊天里找到红包气泡并点击；
//   4. 在弹窗里点「开 / 開 / 拆红包」领取；
//   5. 返回聊天列表，等待下一次。
// 说明：脚本监听通知只在收到通知时触发；群消息被用户手动免打扰时不会弹通知，
//       这时需要保持 App 在前台才会被轮询扫描到。
// ============================================================

"auto";

var CONFIG = {
    wechatPkg: "com.tencent.mm",
    qqPkg: "com.tencent.mobileqq",
    enableWechat: true,
    enableQQ: true,
    scanIntervalMs: 200,       // 前台轮询间隔
    afterClickDelayMs: 500,    // 点击后的等待
    excludeKeywords: [],       // 标题命中这些词的红包不抢（如 ["测试", "勿领"]）
    minDelayMs: 0,             // 领取前随机延迟（毫秒）
    maxDelayMs: 120
};

var candidates = ["微信红包", "[微信红包]", "QQ红包", "[QQ红包]", "领取红包", "红包"];

function log(msg) {
    console.log("[红包助手] " + msg);
}

function rand(min, max) {
    min = Math.max(0, parseInt(min, 10) || 0);
    max = Math.max(min, parseInt(max, 10) || min);
    return Math.floor(Math.random() * (max - min + 1)) + min;
}

function sleepRand() {
    var ms = rand(CONFIG.minDelayMs, CONFIG.maxDelayMs);
    if (ms > 0) sleep(ms);
}

function isExcluded(text) {
    text = String(text || "");
    for (var i = 0; i < CONFIG.excludeKeywords.length; i++) {
        var kw = String(CONFIG.excludeKeywords[i] || "");
        if (kw && text.indexOf(kw) >= 0) return true;
    }
    return false;
}

// 按 text 找可见元素
function findText(patterns, timeout) {
    for (var i = 0; i < patterns.length; i++) {
        var node = text(patterns[i]).findOne(timeout || 200);
        if (node) return node;
    }
    return null;
}

function findTextContains(patterns, timeout) {
    for (var i = 0; i < patterns.length; i++) {
        var node = textContains(patterns[i]).findOne(timeout || 200);
        if (node) return node;
    }
    return null;
}

function findDescContains(patterns, timeout) {
    for (var i = 0; i < patterns.length; i++) {
        var node = descContains(patterns[i]).findOne(timeout || 200);
        if (node) return node;
    }
    return null;
}

function clickNode(node) {
    if (!node) return false;
    try {
        if (node.clickable && node.click()) return true;
    } catch (e) {}
    try {
        var b = node.bounds();
        if (b && b.width() > 0 && b.height() > 0) {
            return click(b.centerX(), b.centerY());
        }
    } catch (e) {}
    try {
        return node.click();
    } catch (e) {}
    return false;
}

// 打开弹窗里的红包按钮
function clickOpenButton() {
    var btn = findText(["開", "开", "拆红包", "拆", "立即领取", "领取红包"], 1200);
    if (!btn) {
        btn = findDescContains(["開", "开", "拆红包"], 300);
    }
    if (!btn) return false;
    var txt = "";
    try { txt = btn.text() || btn.desc() || ""; } catch (e) {}
    if (isExcluded(txt)) return false;
    sleepRand();
    return clickNode(btn);
}

// 处理当前所在 App（聊天窗口或列表）
function handleChatRedPacket(pkg) {
    if (currentPackage() !== pkg) return false;

    // 1) 聊天列表：找到包含红包摘要的会话行并点进去
    var patterns = (pkg === CONFIG.wechatPkg)
        ? ["[微信红包]", "微信红包"]
        : ["[QQ红包]", "QQ红包"];
    var entry = null;
    for (var i = 0; i < patterns.length && !entry; i++) {
        var list = textContains(patterns[i]).find();
        for (var j = 0; j < list.length; j++) {
            var txt = "";
            try { txt = list[j].text() || ""; } catch (e) {}
            if (txt && isExcluded(txt)) continue;
            // 排除顶部标题、输入框提示等：只取高度适中的列表项
            try {
                var b = list[j].bounds();
                if (b && b.width() > 0) { entry = list[j]; break; }
            } catch (e) {}
        }
    }
    if (entry) {
        var entryText = "";
        try { entryText = entry.text() || ""; } catch (e) {}
        log("聊天列表发现红包摘要: " + entryText);
        clickNode(entry);
        sleep(CONFIG.afterClickDelayMs);

        // 进入聊天后找红包气泡
        var bubble = findDescContains(["微信红包", "QQ红包", "红包"], 800) ||
            findTextContains(["[微信红包]", "[QQ红包]"], 800) ||
            findText(["微信红包", "QQ红包"], 400);
        if (bubble) {
            var bubbleText = "";
            try { bubbleText = (bubble.text() || "") + " " + (bubble.desc() || ""); } catch (e) {}
            if (!isExcluded(bubbleText)) {
                log("点击红包气泡: " + bubbleText);
                clickNode(bubble);
                sleep(CONFIG.afterClickDelayMs);
                if (clickOpenButton()) {
                    log("已点击开红包");
                    sleep(600);
                }
            }
        }
        // 返回聊天列表
        for (var k = 0; k < 2; k++) {
            sleep(250);
            try { back(); } catch (e) {}
        }
        sleep(150);
        return true;
    }
    return false;
}

// 通知监听：有红包通知就记住需要拉起的包名
var pendingPackage = null;
try {
    events.observeNotification();
    events.onNotification(function (n) {
        try {
            var text = (n.getTitle() || "") + " " + (n.getText() || "");
            if (text.indexOf("红包") >= 0 && !isExcluded(text)) {
                pendingPackage = n.getPackageName();
            }
        } catch (e) {}
    });
} catch (e) {
    log("通知监听不可用: " + e);
}

log("脚本启动，等待红包…");
while (true) {
    try {
        // 有红包通知时拉起对应 App
        if (pendingPackage) {
            var pp = pendingPackage;
            pendingPackage = null;
            if ((pp === CONFIG.wechatPkg && CONFIG.enableWechat) ||
                (pp === CONFIG.qqPkg && CONFIG.enableQQ)) {
                log("收到红包通知，拉起 " + pp);
                app.launchPackage(pp);
                sleep(900);
            }
        }

        var pkg = currentPackage();
        if (pkg === CONFIG.wechatPkg && CONFIG.enableWechat) {
            handleChatRedPacket(CONFIG.wechatPkg);
        } else if (pkg === CONFIG.qqPkg && CONFIG.enableQQ) {
            handleChatRedPacket(CONFIG.qqPkg);
        }
    } catch (e) {
        log("异常: " + e);
    }
    sleep(CONFIG.scanIntervalMs);
}
