# 第三方组件与许可证说明

本项目自有代码（`qq-litelloader/`、`qq-napcat/`、`wechat-vxhook/`、`android-autojs/`、`tools/` 中的自有脚本）采用 MIT 许可证，见根目录 `LICENSE`。

以下第三方组件**不在本仓库内分发**，但运行或构建时可能会用到：

| 组件 | 来源 | 许可证 | 说明 |
| --- | --- | --- | --- |
| 微信 4.2.2.8 HTTP hook（weixin_api） | [aouyyy/xiaoxiong-wechat-4.2.2.8hook](https://github.com/aouyyy/xiaoxiong-wechat-4.2.2.8hook) | **AGPL-3.0** | 源码与二进制不随本仓库分发。`tools/build-wechat-hook.ps1` 仅从上游下载并本地编译；使用、修改、再分发须遵守 AGPL-3.0（含网络交互开源义务）。 |
| LiteLoaderQQNT | [LiteLoaderQQNT/LiteLoaderQQNT](https://github.com/LiteLoaderQQNT/LiteLoaderQQNT) | MIT | QQNT 插件加载器，需单独安装。 |
| QQNT 文件校验修补思路 | [LiteLoaderQQNT/QQNTFileVerifyPatch](https://github.com/LiteLoaderQQNT/QQNTFileVerifyPatch) | 以原仓库为准 | `tools/patch_qqnt.py` 参考其公开的 x64 特征与 `mov eax,1` 补丁思路实现。 |
| QQ 插件协议细节参考 | [WJZ-P/LiteLoaderQQNT-Grab-RedBag](https://github.com/WJZ-P/LiteLoaderQQNT-Grab-RedBag) | EPL-2.0 | 仅参考 `nodeIKernelMsgService/grabRedBag` 调用形态与事件订阅方式，未拷贝其代码。 |
| NapCat 插件接口参考 | [lengxi-root/napcat-plugin-lengxi](https://github.com/lengxi-root/napcat-plugin-lengxi) | 以原仓库为准 | 仅参考 `getMsgService().grabRedBag` 平铺参数形态。 |
| vxhook HTTP API 文档 | [vxhook 文档（彩虹）](https://vxhook.apifox.cn/) | — | 仅参考 `type=20001 / 80003 / 61004` 协议，未分发其程序。 |
| 微信版本安装包 | 微信官方 / 版本存档 | 腾讯软件许可 | 仅用于升级本机微信客户端，不随仓库分发。 |
