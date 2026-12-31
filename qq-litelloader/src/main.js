// 运行在 Electron 主进程：配置读写（带校验与原子写）+ 与渲染进程通信
const { ipcMain } = require("electron");
const fs = require("fs");
const path = require("path");

const SLUG = "grab_redbag_pro";

const DEFAULT_CONFIG = {
  enabled: true,              // 总开关
  notifyOnly: false,          // 仅通知不领取
  includePrivate: false,      // false = 只抢群红包
  skipSelf: true,             // 不抢自己发的红包
  randomDelay: true,          // 领取前随机延迟
  delayMinMs: 30,
  delayMaxMs: 200,
  thanks: [],                 // 抢到后自动发送的感谢语，空数组=关闭
  thanksDelayMinMs: 2500,
  thanksDelayMaxMs: 5000,
  whitelistGroups: [],        // 群号 / peerUid / 群名
  blacklistGroups: [],
  whitelistUsers: [],         // 发送者 QQ 号 / 昵称 / uid
  blacklistUsers: [],
  whitelistKeywords: [],      // 命中标题关键词才抢
  blacklistKeywords: [],      // 命中标题关键词不抢
  pauseOnCent: false,         // 抢到 0.01 元后暂停该群
  pauseMinutes: 5,
  notifySelf: true,           // 给主人（自己）发提示
  statsCount: 0,
  statsAmount: 0
};

const BOOL_KEYS = [
  "enabled",
  "notifyOnly",
  "includePrivate",
  "skipSelf",
  "randomDelay",
  "notifySelf",
  "pauseOnCent"
];
const INT_RANGES = {
  delayMinMs: [0, 600000],
  delayMaxMs: [0, 600000],
  pauseMinutes: [1, 1440],
  thanksDelayMinMs: [0, 600000],
  thanksDelayMaxMs: [0, 600000]
};
const LIST_LIMITS = {
  thanks: 50,
  whitelistGroups: 2000,
  blacklistGroups: 2000,
  whitelistUsers: 2000,
  blacklistUsers: 2000,
  whitelistKeywords: 500,
  blacklistKeywords: 500
};

let pluginPath = "";
let dataPath = "";
let configPath = "";
let config = { ...DEFAULT_CONFIG };

function isPlainObject(v) {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

function clampInt(v, min, max) {
  const n = Number(v);
  if (!Number.isFinite(n)) return undefined;
  return Math.min(max, Math.max(min, Math.trunc(n)));
}

function sanitizeList(v, maxItems) {
  let arr;
  if (Array.isArray(v)) arr = v;
  else if (typeof v === "string") arr = v.split(/[\n,，]+/);
  else return undefined;
  return arr
    .map((x) => String(x ?? "").trim())
    .filter(Boolean)
    .slice(0, maxItems)
    .map((s) => s.slice(0, 200));
}

function normalizeConfig(raw) {
  const out = { ...DEFAULT_CONFIG };
  if (!isPlainObject(raw)) return out;
  for (const k of BOOL_KEYS) {
    if (typeof raw[k] === "boolean") out[k] = raw[k];
  }
  for (const k of Object.keys(INT_RANGES)) {
    const n = clampInt(raw[k], INT_RANGES[k][0], INT_RANGES[k][1]);
    if (n !== undefined) out[k] = n;
  }
  for (const k of Object.keys(LIST_LIMITS)) {
    if (raw[k] !== undefined) {
      const l = sanitizeList(raw[k], LIST_LIMITS[k]);
      if (l !== undefined) out[k] = l;
    }
  }
  const sc = Number(raw.statsCount);
  if (Number.isFinite(sc) && sc >= 0) out.statsCount = Math.trunc(sc);
  const sa = Number(raw.statsAmount);
  if (Number.isFinite(sa) && sa >= 0) out.statsAmount = Math.round(sa * 100) / 100;
  return out;
}

/** 仅接受白名单键；stats* 与未知键被忽略 */
function sanitizePatch(patch) {
  const out = {};
  if (!isPlainObject(patch)) return out;
  for (const k of BOOL_KEYS) {
    if (typeof patch[k] === "boolean") out[k] = patch[k];
  }
  for (const k of Object.keys(INT_RANGES)) {
    if (patch[k] !== undefined) {
      const n = clampInt(patch[k], INT_RANGES[k][0], INT_RANGES[k][1]);
      if (n !== undefined) out[k] = n;
    }
  }
  for (const k of Object.keys(LIST_LIMITS)) {
    if (patch[k] !== undefined) {
      const l = sanitizeList(patch[k], LIST_LIMITS[k]);
      if (l !== undefined) out[k] = l;
    }
  }
  return out;
}

function resolvePaths() {
  try {
    const ll = (typeof LiteLoader !== "undefined" && LiteLoader) || globalThis.LiteLoader;
    const plugin = ll && ll.plugins && ll.plugins[SLUG];
    if (plugin && plugin.path) {
      pluginPath = plugin.path.plugin || "";
      dataPath = plugin.path.data || "";
      configPath = path.join(dataPath, "config.json");
      return true;
    }
  } catch (e) {
    console.error("[GrabRedBag] resolvePaths error:", e);
  }
  return false;
}

function saveConfig() {
  try {
    if (!configPath) return;
    fs.mkdirSync(dataPath, { recursive: true });
    const tmp = configPath + ".tmp";
    fs.writeFileSync(tmp, JSON.stringify(config, null, 2), "utf8");
    try {
      fs.renameSync(tmp, configPath);
    } catch (e) {
      // 少数 Windows/杀软场景 rename 覆盖失败，退回逐字节复制后删除临时文件
      fs.copyFileSync(tmp, configPath);
      fs.unlinkSync(tmp);
    }
  } catch (e) {
    console.error("[GrabRedBag] saveConfig error:", e);
  }
}

function loadConfig() {
  try {
    if (!configPath) {
      config = { ...DEFAULT_CONFIG };
      return;
    }
    fs.mkdirSync(dataPath, { recursive: true });
    if (!fs.existsSync(configPath)) {
      config = { ...DEFAULT_CONFIG };
      saveConfig();
      return;
    }
    const text = fs.readFileSync(configPath, "utf8");
    let raw = null;
    try {
      raw = JSON.parse(text);
    } catch (e) {
      raw = null;
    }
    if (!isPlainObject(raw)) {
      const backup = path.join(dataPath, `config.corrupt-${Date.now()}.json`);
      try {
        fs.renameSync(configPath, backup);
      } catch (e) {
        /* ignore */
      }
      console.error(`[GrabRedBag] 配置文件损坏，已备份到 ${backup}，使用默认配置`);
      config = { ...DEFAULT_CONFIG };
      saveConfig();
      return;
    }
    config = normalizeConfig(raw);
  } catch (e) {
    console.error("[GrabRedBag] loadConfig error:", e);
    config = { ...DEFAULT_CONFIG };
  }
}

function register() {
  ipcMain.handle(`LiteLoader.${SLUG}.getWebContentsId`, (event) => event.sender.id.toString());

  ipcMain.handle(`LiteLoader.${SLUG}.getConfig`, () => ({ ...config }));

  ipcMain.handle(`LiteLoader.${SLUG}.setConfig`, (_event, patch) => {
    const clean = sanitizePatch(patch);
    if (Object.keys(clean).length > 0) {
      config = { ...config, ...clean };
      saveConfig();
    }
    return { ...config };
  });

  ipcMain.handle(`LiteLoader.${SLUG}.addStat`, (_event, countDelta, amountDelta) => {
    const cd = clampInt(countDelta, 0, 1000) || 0;
    const adNum = Number(amountDelta);
    const ad = Number.isFinite(adNum) && adNum > 0 ? Math.round(adNum * 100) / 100 : 0;
    config.statsCount = (Number(config.statsCount) || 0) + cd;
    config.statsAmount = Math.round(((Number(config.statsAmount) || 0) + ad) * 100) / 100;
    saveConfig();
    return { ...config };
  });
}

resolvePaths();
loadConfig();
register();

// 保留生命周期钩子（当前无需跟踪窗口）
module.exports.onBrowserWindowCreated = function (_window) {
  // no-op
};
