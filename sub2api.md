# Sub2Api — 用户名密码登录与余额查询 API 文档

**基础 URL**: `https://<host>/api/v1`

所有响应遵循统一格式：

```json
{
  "code": 0,          // 0 = 成功，非0 = 错误HTTP状态码
  "message": "success",
  "data": { ... }     // 成功时包含数据，错误时为空
}
```

---

## 1. 登录获取 Token

**`POST /api/v1/auth/login`**

**请求体**：

```json
{
  "email": "string (必填，邮箱格式)",
  "password": "string (必填)",
  "turnstile_token": "string (可选，Cloudflare Turnstile验证)"
}
```

**成功响应** (`code: 0`)：

```json
{
  "code": 0,
  "message": "success",
  "data": {
    "access_token": "eyJhbGciOiJIUzI1NiIs...",
    "refresh_token": "rt_757113c9e8c85cbe...",
    "expires_in": 86400,
    "token_type": "Bearer",
    "user": {
      "id": 1,
      "email": "kentertan12138@Outlook.com",
      "username": "",
      "role": "admin",
      "balance": 99942732.66425724,
      "concurrency": 1000,
      "status": "active"
    }
  }
}
```

**2FA 场景**：若用户启用了 TOTP 双因素认证，登录返回：

```json
{
  "code": 0,
  "data": {
    "requires_2fa": true,
    "temp_token": "string",
    "user_email_masked": "k***8@outlook.com"
  }
}
```

需调用 `POST /api/v1/auth/login/2fa` 完成二次验证。

**错误响应** (`code ≠ 0`)：

| HTTP状态码 | 含义 |
|---|---|
| 400 | 请求格式错误（邮箱格式不符等） |
| 401 | 邮箱或密码错误 |
| 403 | 后台模式仅允许管理员登录 |

**速率限制**：每分钟 20 次。

---

## 2. 查询余额（两种方式）

登录响应中 `data.user.balance` **已包含余额**，无需额外请求。若需刷新或获取完整用户信息，可调用以下任一接口：

### 方式 A — 获取当前用户信息（含余额）

**`GET /api/v1/auth/me`**

**请求头**：

```
Authorization: Bearer <access_token>
```

**响应**：

```json
{
  "code": 0,
  "data": {
    "id": 1,
    "balance": 99942732.66425724,
    "email": "kentertan12138@Outlook.com",
    "role": "admin",
    "status": "active",
    "concurrency": 1000,
    "identities": {},
    "run_mode": "standard"
  }
}
```

### 方式 B — 获取用户详情（含余额）

**`GET /api/v1/user/profile`**

**请求头**：

```
Authorization: Bearer <access_token>
```

**响应**：与 `/auth/me` 类似，额外包含 `auth_bindings`、`identity_bindings`、`email_bound` 等身份绑定详情，不含 `run_mode`。

---

## 3. Token 刷新

Access Token 默认有效期 `86400` 秒（24小时）。过期后用 Refresh Token 刷新：

**`POST /api/v1/auth/refresh`**

```json
{
  "refresh_token": "rt_..."
}
```

响应返回新的 `access_token` + `refresh_token` + `expires_in`。

---

## 4. 完整 cURL 示例

```bash
# 步骤1: 登录
LOGIN_RESP=$(curl -s -X POST 'https://crs.jackllm4sci.online/api/v1/auth/login' \
  -H 'Content-Type: application/json' \
  -d '{"email":"user@example.com","password":"your_password"}')

# 提取 access_token 和 balance
ACCESS_TOKEN=$(echo $LOGIN_RESP | python3 -c "import sys,json; d=json.load(sys.stdin); print(d['data']['access_token'])")
BALANCE=$(echo $LOGIN_RESP | python3 -c "import sys,json; d=json.load(sys.stdin); print(d['data']['user']['balance'])")

echo "余额: $BALANCE"

# 步骤2: 如需刷新余额信息
curl -s 'https://crs.jackllm4sci.online/api/v1/auth/me' \
  -H "Authorization: Bearer $ACCESS_TOKEN" | python3 -m json.tool
```

---

## 5. 关键字段说明

| 字段 | 类型 | 说明 |
|---|---|---|
| `balance` | float64 | 账户余额（USD） |
| `concurrency` | int | 最大并发数 |
| `role` | string | 用户角色：`admin` / `user` |
| `status` | string | 账户状态：`active` / `inactive` / `banned` |
| `access_token` | string | JWT，用于 API 认证 |
| `refresh_token` | string | 用于刷新 access_token |
| `expires_in` | int | access_token 有效期（秒） |

---

## 6. 错误处理要点

- 登录失败返回 `code: 401`，**不会区分"邮箱不存在"和"密码错误"**（防枚举攻击）
- 后台维护模式 (`BACKEND_MODE_ADMIN_ONLY`) 下非管理员登录返回 `code: 403`
- Token 过期后调用认证接口返回 `code: 401`，需用 refresh_token 刷新或重新登录
