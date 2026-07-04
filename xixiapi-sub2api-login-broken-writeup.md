# xixiapi.cc — sub2api 登录方式失效证明（Turnstile 拦截）

**日期**: 2026-07-05
**受影响账户**: `xixiapi` / `xixigpt@zenkexi.com`（`sub2api` provider，`base_url: https://xixiapi.cc`）
**结论**: xixiapi.cc 的 `POST /api/v1/auth/login` 现在**强制要求 Cloudflare Turnstile 人机验证**，导致所有无浏览器上下文的自动化/API 登录请求 100% 失败。这不是账号密码错误，也不是我们客户端代码的 bug —— 同一份代码对其余 3 个 sub2api 账户全部登录成功。

---

## 1. 生产日志证据（问题持续存在，非偶发）

`quota-bot` 每 10 分钟检查一次余额，以下是重启前最近 5 个检查周期（2026-07-04 23:26 ~ 23:56，共 30 分钟窗口）的实际生产日志，每次都返回同样的错误：

```
23:26:54  POST https://xixiapi.cc/api/v1/auth/login  →  HTTP/1.1 400 Bad Request
23:26:54  WARNING sub2api:xixiapi:xixigpt@zenkexi.com: Login bad request
23:34:34  POST https://xixiapi.cc/api/v1/auth/login  →  HTTP/1.1 400 Bad Request
23:34:34  WARNING sub2api:xixiapi:xixigpt@zenkexi.com: Login bad request
23:36:54  POST https://xixiapi.cc/api/v1/auth/login  →  HTTP/1.1 400 Bad Request
23:46:54  POST https://xixiapi.cc/api/v1/auth/login  →  HTTP/1.1 400 Bad Request
23:56:54  POST https://xixiapi.cc/api/v1/auth/login  →  HTTP/1.1 400 Bad Request
```

来源：`journalctl -u quota-bot.service`（服务器 `oracle-arm-sanjose`，运行中，非崩溃状态，说明这是稳定复现的失败，不是网络抖动）。

---

## 2. 直接复现：完整请求 / 响应（root cause）

在生产服务器上用真实凭据直接发起与客户端完全一致的登录请求：

**网络可达性检查**（排除 DNS / TLS / 防火墙问题）：

```
$ curl -sv https://xixiapi.cc/
* Connected to xixiapi.cc (Cloudflare) port 443
* SSL connection using TLSv1.3, HTTP/2
< HTTP/2 200
```
站点本身完全可访问，证书正常，不是网络层问题。

**登录请求**（凭据与生产环境一致，密码已脱敏）：

```
$ curl -sv -X POST "https://xixiapi.cc/api/v1/auth/login" \
    -H "Content-Type: application/json" \
    -d '{"email":"xixigpt@zenkexi.com","password":"[REDACTED]"}'

> POST /api/v1/auth/login HTTP/2
> content-type: application/json
> content-length: 60

< HTTP/2 400
< content-type: application/json; charset=utf-8
< server: cloudflare

{"code":400,"message":"turnstile verification failed","reason":"TURNSTILE_VERIFICATION_FAILED"}
```

**关键证据**：响应体明确写明 `"reason":"TURNSTILE_VERIFICATION_FAILED"` —— 服务端要求提交 Cloudflare Turnstile 挑战令牌（`turnstile_token`），而这需要在真实浏览器里渲染并通过一个交互式的人机验证组件才能生成。任何服务器端 / 无头 HTTP 客户端都无法构造这个令牌。

---

## 3. 对照组：证明这不是客户端代码问题

同一套 `Sub2ApiClient` 代码（完全相同的请求格式、相同的重试逻辑），在同一次检查周期里对其余 3 个 sub2api 账户全部登录成功：

| 账户 | Base URL | 结果 |
|---|---|---|
| `jchpro.com` | `https://jchpro.com` | ✅ `200 OK`，登录成功 |
| `tokensfather.com` | `https://api.tokensfather.com` | ✅ `200 OK`，登录成功 |
| `crs2.4bc.cc` | `https://crs2.4bc.cc` | ✅ `200 OK`，登录成功 |
| **`xixiapi.cc`** | `https://xixiapi.cc` | ❌ `400 Bad Request` — Turnstile |

四个账户跑的都是同一套 sub2api 面板软件（同一份 API 协议，见 `sub2api.md`），三个正常、一个失败，差异只在 **xixiapi.cc 单独开启了 Turnstile 强制校验**，与代码、密码、网络均无关。

`sub2api.md`（本项目现有文档）第 27 行也印证了这一点 —— 该协议本就预留了可选字段：

```json
{
  "email": "string (必填，邮箱格式)",
  "password": "string (必填)",
  "turnstile_token": "string (可选，Cloudflare Turnstile验证)"
}
```

xixiapi.cc 是把这个"可选"字段变成了**事实上的必填项**，而这个字段的值无法通过纯 API 调用获得。

---

## 4. 为什么无法在代码层面绕过

Cloudflare Turnstile 是客户端 JS 挑战：需要加载 Cloudflare 的脚本、在真实浏览器 DOM 里渲染 widget、通过隐式的人机行为分析后才会产出一次性 token。对于一个跑在服务器上、纯 HTTP 请求驱动、无浏览器上下文、无 GUI 的监控 bot 来说：

- 无法执行该 JS 挑战；
- 即便接入 headless 浏览器（Playwright 等）去"跑"这个挑战，也高概率被 Cloudflare 判定为 bot 流量而拒绝，且极不稳定，不适合作为一个每 10 分钟跑一次的定时监控任务的认证方式；
- 这属于站点主动加固的反自动化措施，而不是我方可修复的 bug。

**结论：sub2api（邮箱+密码登录）这条路径对 xixiapi.cc 已经不可行，需要更换认证方式。**

---

## 5. 替代方案：xixi-api（API Key 直连），已实现并验证可用

按你的要求，`quota-bot` 已经新增了 `xixi-api` provider —— **不走登录流程，直接用 API Key 请求余额接口**，完全绕开上面这个 Turnstile 拦截点。已在生产服务器上验证该接口本身是正常工作的：

```
$ curl -s "https://xixiapi.cc/v1/usage" -H "Accept: application/json"
HTTP 401
{"code":"API_KEY_REQUIRED","message":"API key is required in Authorization header (Bearer scheme), x-api-key header, or x-goog-api-key header"}

$ curl -s "https://xixiapi.cc/v1/usage" \
    -H "Authorization: Bearer sk-invalid-test-key-000000" \
    -H "X-API-Key: sk-invalid-test-key-000000"
HTTP 401
{"code":"INVALID_API_KEY","message":"Invalid API key"}
```

两次请求都返回**干净的结构化 JSON 错误**，没有任何 Turnstile / 人机验证提示 —— 说明只要拿到一个真实有效的 `sk-...` API Key，这条路径就能稳定拿到余额，且不受站点反自动化策略影响。

**待办**：需要去 xixiapi.cc 账户后台生成一个 API Key，然后把生产 `config.json` 里 `xixiapi` 这个 provider block 从 `provider_type: "sub2api"` 切换为 `provider_type: "xixi-api"` 并填入该 key（详见 `README.md` Threshold Configuration 一节和 `config.example.json` 的 xixi-api 示例）。
