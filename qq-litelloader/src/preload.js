// 运行在 Electron preload：向渲染页面暴露受限的插件 API
const { contextBridge, ipcRenderer } = require("electron");

const SLUG = "grab_redbag_pro";
const IPC_TIMEOUT = 10000;

// 只允许插件真正用到的原生命令，避免主世界脚本借通用入口调用任意 ntApi
const ALLOWED_NATIVE = {
  ntApi: new Set(["nodeIKernelMsgService/sendMsg", "nodeIKernelMsgService/grabRedBag"]),
  "ns-ntApi": new Set(["nodeIKernelMsgService/getAioFirstViewLatestMsgsAndAddActiveChat"]),
  "ns-NodeStoreApi": new Set(["getGroupList"])
};

const subscriptions = new Map(); // id -> { listener, channels }
let nextSubId = 1;
let bridgePromise;

function withTimeout(promise, operation) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      clearTimeout(timer);
      reject(new Error(`[GrabRedBag] ${operation} timed out`));
    }, IPC_TIMEOUT);
    promise.then(
      (v) => {
        clearTimeout(timer);
        resolve(v);
      },
      (e) => {
        clearTimeout(timer);
        reject(e);
      }
    );
  });
}

function getNativeBridge() {
  if (!bridgePromise) {
    bridgePromise = withTimeout(
      Promise.resolve().then(() => ipcRenderer.invoke(`LiteLoader.${SLUG}.getWebContentsId`)),
      "webContentsId lookup"
    )
      .then((id) => {
        const numericId = Number(id);
        if (!Number.isSafeInteger(numericId) || numericId <= 0) {
          throw new Error("Invalid grab_redbag_pro webContentsId");
        }
        const webContentsId = String(numericId);
        return {
          webContentsId,
          requestChannel: `RM_IPCFROM_RENDERER${webContentsId}`,
          responseChannels: [
            ...new Set([`RM_IPCFROM_MAIN${webContentsId}`, "RM_IPCFROM_MAIN2"])
          ]
        };
      })
      .catch((error) => {
        bridgePromise = undefined;
        throw error;
      });
  }
  return bridgePromise;
}

/**
 * 调用 QQNT 原生 ntApi（仅白名单命令）。
 */
async function invokeNative(eventName, cmdName, registered, ...args) {
  const allowed = ALLOWED_NATIVE[eventName];
  if (!allowed || !allowed.has(String(cmdName))) {
    throw new Error(`[GrabRedBag] native call not allowed: ${eventName}/${cmdName}`);
  }
  if (args.length > 3) {
    throw new Error("[GrabRedBag] too many native args");
  }
  for (const a of args) {
    const t = typeof a;
    if (a !== null && a !== undefined && t !== "object" && t !== "string" && t !== "number" && t !== "boolean") {
      throw new Error("[GrabRedBag] bad native arg type");
    }
  }

  const bridge = await getNativeBridge();
  return new Promise((resolve, reject) => {
    const callbackId =
      (globalThis.crypto && globalThis.crypto.randomUUID && globalThis.crypto.randomUUID()) ||
      `${Date.now()}_${Math.random().toString(16).slice(2)}`;
    let timer = null;
    let settled = false;
    const cleanup = () => {
      if (timer) clearTimeout(timer);
      for (const channel of bridge.responseChannels) ipcRenderer.off(channel, callback);
    };
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      cleanup();
      fn(value);
    };
    const callback = (_event, ...resultArgs) => {
      if (resultArgs && resultArgs[0] && resultArgs[0].callbackId === callbackId) {
        finish(resolve, resultArgs[1]);
      }
    };
    try {
      for (const channel of bridge.responseChannels) ipcRenderer.on(channel, callback);
      timer = setTimeout(() => {
        finish(reject, new Error(`[GrabRedBag] ${cmdName} timed out`));
      }, IPC_TIMEOUT);
      ipcRenderer.send(
        bridge.requestChannel,
        {
          type: "request",
          callbackId,
          eventName,
          peerId: bridge.webContentsId
        },
        {
          cmdName,
          cmdType: "invoke",
          payload: args
        }
      );
    } catch (error) {
      finish(reject, error);
    }
  });
}

/**
 * 订阅 QQNT 原生事件（如 nodeIKernelMsgListener/onRecvMsg）。
 * 返回数字订阅 id（可安全跨 contextBridge 传回主世界），不再返回函数代理。
 */
function subscribeEvent(cmdName, handler) {
  const id = nextSubId++;
  const subscription = { listener: null, channels: [] };
  const reportError = (error) =>
    console.error(`[GrabRedBag] event handler failed: ${cmdName}`, error);
  const dispatch = (payload) => {
    try {
      Promise.resolve(handler(payload)).catch(reportError);
    } catch (error) {
      reportError(error);
    }
  };
  const listener = (_event, ...args) => {
    if (args && args[1] && args[1].cmdName === cmdName) {
      dispatch(args[1].payload);
      return;
    }
    if (args && args[3] && args[3][1] && args[3][1].cmdName === cmdName) {
      dispatch(args[3][1].payload);
    }
  };
  subscription.listener = listener;
  subscriptions.set(id, subscription);
  getNativeBridge()
    .then((bridge) => {
      if (!subscriptions.has(id)) return;
      subscription.channels = bridge.responseChannels;
      for (const channel of subscription.channels) ipcRenderer.on(channel, listener);
    })
    .catch((error) => {
      unsubscribeEvent(id);
      console.error("[GrabRedBag] subscribeEvent failed:", error);
    });
  return id;
}

function unsubscribeEvent(id) {
  const subscription = subscriptions.get(id);
  if (!subscription) return;
  subscriptions.delete(id);
  if (subscription.listener) {
    for (const channel of subscription.channels) {
      ipcRenderer.off(channel, subscription.listener);
    }
  }
}

contextBridge.exposeInMainWorld(SLUG, {
  getConfig: () => ipcRenderer.invoke(`LiteLoader.${SLUG}.getConfig`),
  setConfig: (newConfig) => ipcRenderer.invoke(`LiteLoader.${SLUG}.setConfig`, newConfig),
  addStat: (countDelta, amountDelta) =>
    ipcRenderer.invoke(`LiteLoader.${SLUG}.addStat`, countDelta, amountDelta),
  invokeNative: (eventName, cmdName, registered, ...args) =>
    invokeNative(eventName, cmdName, registered, ...args),
  subscribeEvent: (cmdName, handler) => subscribeEvent(cmdName, handler),
  unsubscribeEvent: (id) => unsubscribeEvent(id)
});
