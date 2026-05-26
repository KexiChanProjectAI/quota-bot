# LLMoxy API 登录与余额查询文档

> 本文档基于源码分析编写，同时兼容 **旧版 (v0.12.x)** 和 **新版 (lm_ 令牌)** 两种认证体系。

---

## 概述

LLMoxy 经历了两次认证体系迭代：

| 版本 | 认证方式 | 登录响应 | 后续请求认证 |
|------|---------|---------|------------|
| **旧版 (v0.12.x)** | Cookie Session | 无 `token` 字段，通过 `Set-Cookie` 下发 session | 请求自动携带 Cookie |
| **新版 (当前)** | `lm_` 会话令牌 | 返回 `data.token` (`lm_` 前缀) | `Authorization: Bearer lm_xxx` |

此外，两种版本均支持 **访问令牌**（在 Dashboard 手动生成的永久令牌）。

---

## 1. 用户名密码登录

### 请求

```
POST /api/user/login
Content-Type: application/json
```

**请求体：**

```json
{
  "username": "your_username",
  "password": "your_password"
}
```

> `username` 字段同时支持用户名和邮箱地址登录。

### 成功响应 — 新版 (lm_ 令牌)

```json
{
  "success": true,
  "message": "",
  "data": {
    "id": 1,
    "username": "kexi",
    "display_name": "Root User",
    "role": 100,
    "status": 1,
    "group": "私有用户",
    "token": "lm_AaBbCcDdEeFfGgHhIiJjKkLlMmNnOoPpQqRrSsTtUuVv"
  }
}
```

**响应字段说明：**

| 字段 | 类型 | 说明 | 版本 |
|------|------|------|------|
| `id` | int | 用户 ID | 全版本 |
| `username` | string | 用户名 | 全版本 |
| `display_name` | string | 显示名称 | 全版本 |
| `role` | int | 角色：`100`=超级管理员, `10`=管理员, `1`=普通用户 | 全版本 |
| `status` | int | 状态：`1`=启用, `2`=禁用 | 全版本 |
| `group` | string | 用户分组 | 全版本 |
| `token` | string | **会话令牌**（`lm_` 前缀，46字符），用于后续请求认证 | **新版** |

### 成功响应 — 旧版 (Cookie Session)

```json
{
  "success": true,
  "message": "",
  "data": {
    "id": 1,
    "username": "kexi",
    "display_name": "Root User",
    "role": 100,
    "status": 1,
    "group": "私有用户"
  }
}
```

> 注意：旧版响应**不包含 `token` 字段**。认证信息通过 `Set-Cookie: session=...` 下发，
> 后续请求需由浏览器/HTTP 客户端自动携带该 Cookie。

**旧版 Cookie 特性：**

| 属性 | 值 |
|------|-----|
| Name | `session` |
| Path | `/` |
| Max-Age | 2592000（30天） |
| HttpOnly | 是 |
| SameSite | Strict |

> ⚠️ `SameSite=Strict` 意味着 Cookie 仅在同源请求中发送，跨域调用（如脚本调用）
> 无法自动携带此 Cookie。**旧版跨域调用需使用访问令牌（见 §2.3）。**

### 判断版本的方法

调用 `GET /api/status`，检查响应头中的 `X-New-Api-Version`。若版本号 ≥ `0.13.x`，则支持 `lm_` 令牌；若为 `0.12.x`，则仅支持 Cookie Session。

### 2FA 二次验证响应

如果用户启用了两步验证（2FA），两种版本的登录均返回：

```json
{
  "success": true,
  "message": "需要两步验证",
  "data": {
    "require_2fa": true
  }
}
```

此时需调用 `POST /api/user/login/2fa` 完成 TOTP 验证：

```json
{
  "code": "123456"
}
```

2FA 验证成功后，新版返回 `lm_` 令牌，旧版通过 Cookie 下发 session。

### 错误响应

| 场景 | HTTP 状态码 | `message` |
|------|------------|-----------|
| 用户名或密码为空 | 200 | 无效的参数 |
| 用户名或密码错误 | 200 | 用户名或密码错误 |
| 密码登录被禁用 | 200 | 管理员已禁用密码登录 |
| 数据库错误 | 200 | 数据库错误 |

---

## 2. 查询余额 (GET /api/user/self)

### 2.1 使用 lm_ 会话令牌认证 (新版)

```
GET /api/user/self
Authorization: Bearer lm_AaBbCcDdEeFfGgHhIiJjKkLlMmNnOoPpQqRrSsTtUuVv
```

> 令牌也可以不带 `Bearer ` 前缀直接传递：
> `Authorization: lm_AaBbCcDdEeFfGgHhIiJjKkLlMmNnOoPpQqRrSsTtUuVv`

### 2.2 使用 Cookie Session 认证 (旧版)

```
GET /api/user/self
Cookie: session=<登录时 Set-Cookie 下发的完整值>
```

> 仅在同源（浏览器）环境下有效。跨域脚本调用因 `SameSite=Strict` 无法携带 Cookie。

### 2.3 使用访问令牌认证 (全版本通用)

```
GET /api/user/self
Authorization: Bearer <access_token>
```

访问令牌在 Dashboard 的「令牌」页面生成，是 28~32 位随机字符串，永久有效。

> **推荐跨域调用场景使用访问令牌**，因为它不依赖 Cookie，两种版本均可使用。

### 成功响应

```json
{
  "success": true,
  "message": "",
  "data": {
    "id": 1,
    "username": "kexi",
    "display_name": "Root User",
    "role": 100,
    "status": 1,
    "email": "kexi@example.com",
    "group": "私有用户",
    "quota": 5000000,
    "used_quota": 123456,
    "request_count": 42,
    "aff_code": "ABC123",
    "aff_count": 5,
    "aff_quota": 100000,
    "aff_history_quota": 500000,
    "inviter_id": 0,
    "setting": "{}",
    "sidebar_modules": {},
    "permissions": {}
  }
}
```

新版响应中，若当前请求使用了 `lm_` 令牌认证，`data` 中还会包含 `token` 字段（便于前端刷新令牌）。

### 余额相关字段说明

| 字段 | 类型 | 说明 | 换算 |
|------|------|------|------|
| `quota` | int | **当前剩余额度** | `quota / QuotaPerUnit` = USD 金额 |
| `used_quota` | int | **已使用额度** | `used_quota / QuotaPerUnit` = 已消费 USD |
| `request_count` | int | API 请求总次数 | — |
| `aff_quota` | int | 邀请剩余额度 | — |
| `aff_history_quota` | int | 邀请历史累计额度 | — |

### 额度单位换算

`QuotaPerUnit` 默认值为 **500,000**，对应 **$1 USD**。

换算公式：

```
USD 金额 = quota / 500000
```

示例：

| quota 值 | USD |
|----------|-----|
| 500,000 | $1.00 |
| 5,000,000 | $10.00 |
| 50,000 | $0.10 |

> `QuotaPerUnit` 可通过管理后台设置修改。实际值可通过 `GET /api/status` 接口获取。

---

## 3. 完整调用示例

### 3.1 cURL — 新版 (lm_ 令牌)

```bash
# 步骤 1: 登录获取令牌
LOGIN_RESP=$(curl -s -X POST http://localhost:3001/api/user/login \
  -H "Content-Type: application/json" \
  -d '{"username":"kexi","password":"C4QbU8ZSVxNYphu"}')

# 提取令牌（新版返回 data.token）
TOKEN=$(echo "$LOGIN_RESP" | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['token'])")
echo "Token: $TOKEN"

# 步骤 2: 查询余额
curl -s http://localhost:3001/api/user/self \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

### 3.2 cURL — 旧版 (Cookie Session)

```bash
# 步骤 1: 登录并保存 Cookie
curl -s -c /tmp/llmoxy_cookies -X POST http://localhost:3001/api/user/login \
  -H "Content-Type: application/json" \
  -d '{"username":"kexi","password":"C4QbU8ZSVxNYphu"}'

# ⚠️ 注意: SameSite=Strict 要求同源请求，cURL 跨域调用可能不被接受。
# 如遇到 "Unauthorized" 错误，请改用访问令牌方式（见 §2.3）。

# 步骤 2: 查询余额（携带 Cookie）
curl -s -b /tmp/llmoxy_cookies http://localhost:3001/api/user/self | python3 -m json.tool
```

### 3.3 cURL — 访问令牌 (全版本通用，推荐跨域使用)

```bash
# 步骤 1: 登录（新版获取 lm_ 令牌，旧版获取 Cookie）
# 步骤 2: 用登录获取的认证访问 /api/user/token 生成访问令牌
# 步骤 3: 用访问令牌查询余额（不依赖 Cookie，跨域可用）

curl -s http://localhost:3001/api/user/self \
  -H "Authorization: Bearer <your_access_token>" | python3 -m json.tool
```

### 3.4 Python — 自适应版本

```python
import requests

BASE_URL = "http://localhost:3001"

def login_and_get_balance(username, password):
    # 步骤 1: 登录
    session = requests.Session()  # 自动管理 Cookie
    login_resp = session.post(f"{BASE_URL}/api/user/login", json={
        "username": username,
        "password": password
    })
    login_data = login_resp.json()

    if not login_data["success"]:
        raise Exception(f"登录失败: {login_data['message']}")

    # 检查是否需要 2FA
    if login_data["data"].get("require_2fa"):
        raise Exception("需要两步验证，请调用 /api/user/login/2fa")

    # 自适应认证方式
    token = login_data["data"].get("token")  # 新版返回 lm_ 令牌

    if token:
        # 新版: 使用 lm_ 令牌认证（推荐）
        headers = {"Authorization": f"Bearer {token}"}
    else:
        # 旧版: 使用 Cookie 认证（session 对象自动携带）
        headers = {}

    # 步骤 2: 查询余额
    self_resp = session.get(f"{BASE_URL}/api/user/self", headers=headers)
    user_data = self_resp.json()["data"]

    quota = user_data["quota"]
    used_quota = user_data["used_quota"]
    quota_per_unit = 500000  # 默认值，可通过 /api/status 获取实际值

    print(f"用户: {user_data['username']}")
    print(f"剩余额度: {quota} (≈ ${quota / quota_per_unit:.2f} USD)")
    print(f"已用额度: {used_quota} (≈ ${used_quota / quota_per_unit:.2f} USD)")
    print(f"请求次数: {user_data['request_count']}")

    return user_data

login_and_get_balance("kexi", "C4QbU8ZSVxNYphu")
```

### 3.5 JavaScript / Node.js — 自适应版本

```javascript
const BASE_URL = "http://localhost:3001";

async function loginAndGetBalance(username, password) {
  // 步骤 1: 登录
  const loginResp = await fetch(`${BASE_URL}/api/user/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
    credentials: "include",  // 浏览器环境下自动携带/接收 Cookie
  });
  const loginData = await loginResp.json();

  if (!loginData.success) {
    throw new Error(`登录失败: ${loginData.message}`);
  }

  if (loginData.data.require_2fa) {
    throw new Error("需要两步验证");
  }

  // 自适应认证方式
  const token = loginData.data.token;  // 新版: lm_ 令牌

  // 步骤 2: 查询余额
  const authHeaders = token
    ? { Authorization: `Bearer ${token}` }   // 新版: 令牌认证
    : {};                                     // 旧版: Cookie 自动携带

  const selfResp = await fetch(`${BASE_URL}/api/user/self`, {
    headers: authHeaders,
    credentials: "include",  // 浏览器环境下确保 Cookie 携带
  });
  const userData = (await selfResp.json()).data;

  const QUOTA_PER_UNIT = 500000;
  console.log(`用户: ${userData.username}`);
  console.log(`剩余额度: ${userData.quota} (≈ $${(userData.quota / QUOTA_PER_UNIT).toFixed(2)} USD)`);
  console.log(`已用额度: ${userData.used_quota} (≈ $${(userData.used_quota / QUOTA_PER_UNIT).toFixed(2)} USD)`);
  console.log(`请求次数: ${userData.request_count}`);

  return userData;
}

loginAndGetBalance("kexi", "C4QbU8ZSVxNYphu");
```

---

## 4. 认证体系详解

### 4.1 lm_ 会话令牌 (新版)

```
登录 → 获取 lm_ 令牌 → 携带令牌访问 API → 30天内自动续期 → 超期失效
```

- **长度**：46 字符（`lm_` + 43 位 URL-safe Base64）
- **有效期**：30 天
- **自动续期**：每次使用时，若距上次刷新超过 1 小时，自动续期（滑动窗口）
- **存储**：服务端 `user_sessions` 表 + Redis 缓存（5分钟 TTL）
- **吊销**：`GET /api/user/logout` 删除当前会话；管理员可吊销用户所有会话
- **跨域**：完全支持，不依赖 Cookie

### 4.2 Cookie Session (旧版)

```
登录 → 服务端 Set-Cookie → 浏览器自动携带 → 30天有效 → 超期失效
```

- **存储位置**：客户端 Cookie + 服务端 gorilla/sessions Cookie Store
- **Cookie 属性**：`HttpOnly; SameSite=Strict; Max-Age=2592000`
- **Session 内容**：`id`, `username`, `role`, `status`, `group`（直接编码在 Cookie 值中）
- **跨域**：❌ 不支持（`SameSite=Strict` 阻止跨域发送）
- **吊销**：`GET /api/user/logout` 清除 Cookie

### 4.3 访问令牌 (全版本)

- 在 Dashboard 的「令牌」页面生成，或通过 `GET /api/user/token` (需登录) 获取
- 格式：28~32 位随机字符串
- 永久有效，直到手动重新生成
- 通过 `Authorization: Bearer <token>` 传递
- **跨域可用，两种版本均支持**

---

## 5. 认证中间件优先级

### 新版 (当前代码)

`Authorization` 头的认证优先级：

1. **`lm_` 会话令牌** — 首选，若格式正确但验证失败则直接返回 401（不回退到 Cookie）
2. **旧版访问令牌** — 兼容回退，匹配 `User.AccessToken` 字段
3. **无认证头** — 返回 401

> 新版已移除 Cookie Session 回退路径。即使浏览器携带了有效 Cookie，也不会被接受为认证凭据。

### 旧版 (v0.12.x)

认证优先级：

1. **`Authorization` 头中的访问令牌** — `User.AccessToken` 匹配
2. **Cookie Session** — 从 gorilla session 中提取 `id/username/role/status/group`
3. **无认证** — 返回 "New-Api-User header not provided" 或 401

---

## 6. API 速览

| 接口 | 方法 | 认证 | 说明 |
|------|------|------|------|
| `/api/user/login` | POST | 无 | 用户名密码登录 |
| `/api/user/login/2fa` | POST | 无 | 两步验证登录 |
| `/api/user/logout` | GET | 令牌/Cookie | 登出（吊销当前会话/清除 Cookie） |
| `/api/user/self` | GET | 令牌/访问令牌/Cookie | 查询用户信息及余额 |
| `/api/user/token` | GET | 令牌/Cookie | 生成/获取访问令牌 |
| `/api/status` | GET | 无 | 系统状态（含版本号、额度单位） |

---

## 7. 版本迁移注意事项

从旧版迁移到新版时：

| 事项 | 说明 |
|------|------|
| 登录响应变化 | 新增 `data.token` 字段，前端需提取并存储 |
| 请求认证变化 | 从 Cookie 自动携带 → 显式 `Authorization: Bearer lm_xxx` |
| Cookie 不再认证 | 新版中间件不再接受 Cookie Session 作为认证凭据 |
| 访问令牌不变 | `User.AccessToken` 方式两种版本均兼容，无需修改 |
| 前端改造 | 需将所有 `/api/user/*` 请求从隐式 Cookie → 显式 Authorization 头 |

---

## 附录：源码参考

| 文件 | 说明 |
|------|------|
| `router/api-router.go:63` | 登录路由定义 |
| `controller/user.go:27-30` | `LoginRequest` DTO |
| `controller/user.go:32-90` | `Login` 控制器 |
| `controller/user.go:94-115` | `setupLogin` — 生成令牌并返回 |
| `controller/user.go:379-434` | `GetSelf` — 返回用户信息及余额 |
| `controller/user.go:295-325` | `GenerateAccessToken` — 生成访问令牌 |
| `model/user.go:595-617` | `ValidateAndFill` — 密码校验（bcrypt） |
| `model/user_session.go` | `lm_` 会话令牌体系（生成、验证、吊销、缓存） |
| `middleware/auth.go` | `authHelper` — 认证中间件核心逻辑 |
| `common/constants.go:22` | `QuotaPerUnit = 500000` |