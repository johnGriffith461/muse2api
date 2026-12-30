# 浏览器指纹评估

2026-12-30 · 所有数据为本机 CDP 实测

## 结论先行

1. `FP_SCRIPT` 确实生效，但只覆盖 3 个字段，未处理 12 个，覆盖率约 15%。
2. 存在一个致命自相矛盾：WebGL renderer 被改成 AMD RX 580，但扩展列表、MAX_TEXTURE_SIZE 等真实硬件参数没变，仍是 Intel UHD 730 的值。这比不伪装更容易被识别。
3. about:blank 阶段的注入不生效，因为 addScriptToEvaluateOnNewDocument 只对后续导航生效。
4. 时区/语言对齐（apply_geo）只在 login_one 里调用，走别的路径会裸奔。

---

## 一、实测：FP_SCRIPT 到底改了什么

同 seed、同浏览器、同参数，只差是否注入 FP_SCRIPT。页面为 https://muse.ai/

| 字段 | 真实值 | FP_SCRIPT 值 | 是否生效 |
|---|---|---|---|
| navigator.hardwareConcurrency | 12 | 4 | 生效 |
| navigator.deviceMemory | 32 | 8 | 生效 |
| WebGL UNMASKED_RENDERER | ANGLE (Intel, Intel(R) UHD Graphics 730 ...) | ANGLE (Intel, Intel(R) Iris(R) Xe Graphics ...) | 生效 |
| navigator.plugins.length | 5 | 5 | 未处理 |
| navigator.mimeTypes.length | 2 | 2 | 未处理 |
| navigator.languages | ["zh-CN","zh"] | 同 | 未处理 |
| Intl timeZone | Asia/Shanghai | 同 | 未处理 |
| Date.getTimezoneOffset() | -480 | 同 | 未处理 |
| screen | [1920,1080] | 同 | 未处理 |
| window | [945,1012,929,917] | 同 | 未处理 |
| devicePixelRatio | 1 | 1 | 未处理 |
| navigator.webdriver | False | 同 | 已由启动参数处理 |
| navigator.connection.rtt | 100 | 100 | 未处理 |
| WebGL getSupportedExtensions().length | 35 | 35 | 与 renderer 矛盾 |
| WebGL MAX_TEXTURE_SIZE | 16384 | 16384 | 与 renderer 矛盾 |

生效字段 3 个，未处理字段 12 个。

---

## 二、致命矛盾：WebGL 参数没跟着 renderer 变

FP_SCRIPT 只替换了两个 getParameter 的返回值：

```javascript
if (p === 37445) return gpu[0];   // UNMASKED_VENDOR_WEBGL
if (p === 37446) return gpu[1];   // UNMASKED_RENDERER_WEBGL
```

但真实显卡型号决定的不止这两个字符串。实测：

| 参数 | 真实（Intel UHD 730） | 伪装后 | 是否一致 |
|---|---|---|---|
| UNMASKED_RENDERER | Intel UHD 730 | AMD Radeon RX 580 | 已改 |
| getSupportedExtensions().length | 35 | 35 | 没改 |
| MAX_TEXTURE_SIZE | 16384 | 16384 | 没改 |
| MAX_RENDERBUFFER_SIZE | 16384 | 16384 | 没改 |
| MAX_VIEWPORT_DIMS | [32767, 32767] | 同 | 没改 |
| ALIASED_LINE_WIDTH_RANGE | [1, 1] | 同 | 没改 |
| ALIASED_POINT_SIZE_RANGE | [1, 1024] | 同 | 没改 |
| getShaderPrecisionFormat | [127,127,23] | 同 | 没改 |

AMD RX 580 和 Intel UHD 730 的扩展列表、MAX_TEXTURE_SIZE、精度格式并不相同。
现在的状态是「声称 AMD，但所有硬件参数都是 Intel 的」，这是指纹一致性检测最容易命中的特征。

同样问题：hardwareConcurrency 改成 4，deviceMemory 改成 8。4 核配 8GB 且声称有 AMD 独显，这个组合在真实机器上很少见。

---

## 三、注入时序漏洞

### 实测

```
addScript identifier: {'identifier': '1'}
首次 about:blank 内标记: NOT-SET
navigate 到 muse.ai 后标记: injected
navigate 后 cores: 99 (期望 99)
```

Page.addScriptToEvaluateOnNewDocument 只对后续导航生效，当前已加载的 about:blank 不受影响。

### 影响

new_isolated_page（926-945 行）的顺序是：

| 行号 | 动作 |
|---|---|
| 934 | Target.createTarget 建 about:blank |
| 937 | Page 包装 |
| 938 | ensure_focus |
| 940 | Page.enable |
| 941 | addScriptToEvaluateOnNewDocument 注入 |

about:blank 在 934 行就创建了，941 行才注入。任何在 about:blank 上探测指纹的代码拿到的是裸值。

实际影响有限（login_one 第 688 行会导航到 muse.ai），但 classify() 和 logged_in() 在某些中断路径下可能读 about:blank。

---

## 四、apply_geo 的调用范围

apply_geo（211-237 行）在 login_one 第 691-694 行调用，作用是：

- Emulation.setTimezoneOverride 改 JS 侧时区
- Network.setUserAgentOverride 的 acceptLanguage 改语言

但它只在 login_one 里调。任何绕过 login_one 的路径（探活、保活、复查）都不会对齐。

实测印证：用 new_isolated_page 直接导航到 muse.ai，得到 tz = Asia/Shanghai、langs = ["zh-CN","zh"]，完全没对齐。

而当前代理出口是日本东京。信号对照：

| 信号 | 实际值 | 应该值 |
|---|---|---|
| 出口 IP | 日本东京 | — |
| 浏览器时区 | Asia/Shanghai | Asia/Tokyo |
| 浏览器语言 | zh-CN | ja-JP |
| navigator.connection.rtt | 100 | 日本到本地应更低 |

「IP 在日本、时区在中国」是典型的代理使用特征。

好在 login_one 里确实调了 apply_geo，所以正式登录路径是对齐的。但这说明对齐是补丁式而非默认状态，任何新路径都会漏。

---

## 五、实测：muse.ai 确实在跑 Meta Pixel

这是本次最有价值的发现，直接验证了「Meta 会采集指纹」不是猜测。

### 抓到的第三方请求域名

打开 `https://muse.ai/` 首页，`performance.getEntriesByType('resource')` 实测：

| 次数 | 域名 | 性质 |
|---:|---|---|
| 153 | `muse.ai` | 本站 |
| 24 | `x-marketing.fbthirdpartypixel.com` | **Meta 第三方像素代理** |
| 6 | `connect.facebook.net` | **Meta Pixel 官方 CDN** |
| 4 | `api.muse.ai` | 本站 API |
| 2 | `www.facebook.com` | **Meta 主站** |
| 1 | `scontent.xx.fbcdn.net` | Meta CDN |
| 1 | `ov-...ecs.us-west-2.on.aws` | AWS |
| 1 | `xd-...ecs.us-east-1.on.aws` | AWS |

### 已加载的追踪组件

```
fbq_type     = function
fbq_loaded   = True
fbq_version  = 2.9.451
_fbq         = function
fbevents     = ["https://connect.facebook.net/en_US/fbevents.js"]
```

**Meta Pixel v2.9.451 已加载并初始化。**

### 已写入的追踪 cookie

```
cookieNames = ["wd", "dpr", "_fbp"]
_fbp        = fb.1.1798573128516.445940257203613351
```

`_fbp` 是 Meta 的**浏览器级唯一标识**，格式 `fb.<版本>.<时间戳>.<随机数>`。它跨站点共享，用于把同一个浏览器上的行为串起来。

`wd` / `dpr` 是 muse.ai 自己记的窗口尺寸和 DPR（用于 `screen` 一致性校验）。

`localStorage` 里还有：

```
lastExternalReferrer
lastExternalReferrerTime
```

记录用户从哪来的。

### 这意味着什么

1. **Meta 的完整追踪栈在 muse.ai 上运行。** 不是只有登录接口，而是整个 Pixel 生态。
2. **`_fbp` 会把同一个浏览器上的所有 muse.ai 账号关联起来。** 当前脚本每个号用独立 `BrowserContext`，`_fbp` 也会隔离——这是正确的。但如果哪天改成共享 context，所有号会被 `_fbp` 串成一串。
3. **`wd` / `dpr` cookie 说明 muse.ai 主动记录窗口尺寸**，这与「`screen` 一致性」直接相关。窗口异常小的环境会更可疑。
4. `x-marketing.fbthirdpartypixel.com` 出现 24 次，说明还有**服务端侧**的 Pixel 代理，不只是浏览器端。

---

## 六、未覆盖的指纹面（按优先级）

### 高优先级

| 信号 | 当前状态 | 风险 |
|---|---|---|
| WebGL 硬件参数一致性 | 矛盾 | 最高 |
| navigator.plugins / mimeTypes | 未处理 | headless 下插件列表与 headed 不同 |
| screen 与 window.outer 组合 | 未处理 | headless 下 outer 常为 0 |
| RTCPeerConnection | 泄漏真实 IP | 最高，见 02-ip.md |
| 时区/语言跨路径一致性 | 只在 login_one 对齐 | 高 |

### 中优先级

| 信号 | 当前状态 |
|---|---|
| navigator.connection | 未处理 |
| 字体列表 | 未处理，实测有 Arial/Times New Roman/Microsoft YaHei/Calibri/Segoe UI，缺 SimSun/宋体/Noto CJK |
| performance.now() 精度 | 未处理，实测 13 位小数，正常 |
| Intl locale / calendar | 未处理 |
| AudioContext | 已处理 |
| canvas | 已处理，但 measureText 未处理 |

### 低优先级

| 信号 | 说明 |
|---|---|
| navigator.mediaDevices | 实测 API 不可用，反而一致 |
| speechSynthesis.getVoices() | 实测 0 个，headless 特征，影响小 |
| Error.stack 路径 | 实测 at anonymous，无泄漏 |

---

## 七、修复建议（按性价比排序）

| 序号 | 修复项 | 做法 | 收益 | 风险 |
|---|---|---|---|---|
| 1 | 关掉 WebRTC 泄漏 | 启动参数加 --webrtc-ip-handling-policy=disable_non_proxied_udp | 消除最大矛盾信号 | 无 |
| 2 | WebGL 参数成套伪装 | 同时改 getSupportedExtensions、MAX_TEXTURE_SIZE、MAX_RENDERBUFFER_SIZE、MAX_VIEWPORT_DIMS、ALIASED_*、getShaderPrecisionFormat，并与所选 GPU 的真实参数对齐 | 消除自相矛盾 | 中 |
| 3 | apply_geo 提升为默认 | 移到 new_isolated_page，建 context 后立即设置 | 消除跨路径漏配 | 低 |
| 4 | about:blank 也注入 | 改用 createTarget 直接带目标 URL（顺带省 6 秒，见 01 号文档 C1） | 消除裸奔窗口 | 低 |
| 5 | 核数与内存组合合理化 | 按真实机型组合（8核+16GB、12核+32GB），不要 4核+8GB 配独显 | 提高一致性 | 低 |
| 6 | 补 plugins / mimeTypes | 按 headed Chrome 的 PDF Viewer 三件套伪造 | 中 | 中 |
| 7 | 补字体列表 | 补齐 SimSun/宋体等缺失中文字体 | 中 | 低 |

---

## 八、需要真号才能验证的项（未知）

1. Meta 是否真的检测 WebGL 参数一致性 —— 未知，但这是公开的指纹检测手法
2. 当前「时区中国 + IP 日本」是否已被 `_fbp` 记录但未触发封禁 —— 未知
3. 同一 `_fbp` 下多个账号是否会被 Meta 关联 —— 理论上会，但需要真号才能验证

**已确认不再是未知的**：muse.ai 确实加载 Meta Pixel（第 5 节实测）。这一项不再需要真号验证。
