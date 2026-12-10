
# Authentication Feature APIs

## Malformed requests

Every route that takes a payload answers `400` with a JSON `message` when it
cannot read it:

- the body is empty, is not UTF-8, is not JSON, or is JSON but not an object;
- a required field is missing or `null`;
- a field holds something other than a string (a TOTP code may be a number).

Nothing is checked and nothing is changed by such a request.  `/token/refresh`
and `/logout` are the exception: their body is optional, so one that cannot be
read is treated as absent, and the answer is the `401` of a request without a
refresh token.

A missing `password` on `/mfa/app/disable` (`403`) and on
`/users/me/tokens/others` (`401`) is answered like a wrong one.

## 🔑 Auth Routes

### **Login**

#### `POST /login`
_Authenticate and return tokens. Also, handle MFA challenge if enabled._

<details>
<summary><strong>MFA Disabled</strong></summary>

- **Permissions:** None

### Request:
```json
{
  "user_identity": "<user email>",
  "password": "<password>"
}
```
### Return

**200 Response:**
```json
{
  "success": true,
  "access_token": "<access_token>",
  "refresh_token": "<refresh_token>"
}
```
_The refresh token is returned both in the body (for non-cookie clients) and as
the `Set-Cookie` header below._

**Headers:**
```
Set-Cookie: refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires="datetime"; secure; HttpOnly; SameSite=Strict
```

**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```
</details>

<details>
<summary><strong>MFA Enabled</strong></summary>

#### First Request _(checking credentials)_

- **Permissions:** None

### Request:
```json
{
  "user_identity": "<user email>",
  "password": "<password>"
}
```

### Return:
**200 Response:**
```json
{
  "success": true,
  "mfa_required": true
}
```
**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```

---

#### Second Request _(MFA challenge)_

- **Permissions:** None

### Request:
```json
{
  "user_identity": "<user email>",
  "password": "<user password>",
  "token": "<totp token>"
}
```

### Return:
**200 Response:**
```json
{
  "success": true,
  "access_token": "<access_token>",
  "refresh_token": "<refresh_token>"
}
```
**Headers:**
```
Set-Cookie: refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires="datetime"; secure; HttpOnly; SameSite=Strict
```

**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```
</details>

---

### **Token Refresh**

#### `POST /token/refresh`
_Retrieve new access token using refresh token._

- **Permissions:** None

### Request:
**Headers:**
```
Cookie:refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires=”datetime”; secure; HttpOnly; SameSite=Strict
```
### Return:
**200 Response:**
```json
{
  "success": true,
  "access_token": "<access_token>"
}
```
**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```
A `401` for a refresh cookie that is not a valid token also deletes the cookie:
```
Set-Cookie: refresh-token=; Max-Age=0; Path=/api/auth/; expires="datetime"
```

---

### **Logout**

#### `POST /logout`
_Invalidate session or refresh tokens._

- **Permissions:** The refresh token of the session to end, in the cookie or,
  for clients without cookies, as `refresh_token` in the JSON body. The access
  token is not needed: logging out works after it has expired.
- Without a valid refresh token: `401`, or `403` if the request carries a valid
  access token. A refresh cookie that is not a valid token is deleted.

### Request:
**Headers:**
```
Cookie:refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires=”datetime”; secure; HttpOnly; SameSite=Strict
```
### Return:
**200 Response:**

**Headers:**
```
Set-Cookie: refresh-token=; Max-Age=0; Path=/api/auth/; expires="datetime"
```
**Payload:**
```json
{
  "success": true
}
```
**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```

---

### **Change Password**

#### `POST /users/me/password`
_Change password for authenticated user, and end the user's other sessions._

- **Permissions:** Authenticated user
- The user's other refresh tokens are deleted with the change. The session of
  the refresh-token cookie is spared; without a valid cookie every refresh
  token of the user is deleted.
- An error response means nothing changed: neither the password nor any token.

### Request:

**Headers:**
```
Authorization: Bearer <access_token>

Cookie:refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires=”datetime”; secure; HttpOnly; SameSite=Strict
```
**Payload:**
```json
{
  "currentPassword": "<current user password>",
  "newPassword": "<new password>"
}
```
### Return:
**200 Response:**
```json
{
  "success": true
}
```
**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```

---

### **Revoke Other Tokens**

#### `DELETE /users/me/tokens/others`
_Revoke all refresh tokens except the current session’s._

- **Permissions:** Authenticated user
- The current session is the one of the refresh-token cookie. Without a valid
  cookie every refresh token of the user is deleted.

### Request:
**Headers:**
```
Authorization: Bearer <access_token>

Cookie:refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires=”datetime”; secure; HttpOnly; SameSite=Strict
```
**Payload:**
```json
{
  "password": "<user password>"
}
```
### Return:
**200 Response:**
```json
{
  "success": true
}
```
**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```

---

## 🔐 Multifactor Authentication (MFA) Routes

### **Setup TOTP**

#### `POST /mfa/app/setup`
_Retrieve QR code and secret for TOTP setup._

- **Permissions:** Authenticated user
- Answers `409 Conflict` while the user has an active TOTP method: disable it
  first. Repeating the call before the method is verified replaces the pending
  secret.

### Request:
**Headers:**
```
Authorization: Bearer <access_token>

Cookie:refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires=”datetime”; secure; HttpOnly; SameSite=Strict
```
**Payload:**
```json
{
  "method_type": "totp"
}
```

### Return:
**200 Response:**
```json
{
  "secret": "<mfa_secret>",
  "qr_code": "data:image/svg+xml;base64,<Base64-encoded SVG>"
}
```
**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```

---

### **Verify TOTP**

#### `POST /mfa/app/verify`
_Verify TOTP code during MFA setup._

- **Permissions:** Authenticated user

### Request:
**Headers:**
```
Authorization: Bearer <access_token>

Cookie:refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires=”datetime”; secure; HttpOnly; SameSite=Strict
```

**Payload:**
```json
{
  "token": "<6-digit TOTP code>"
}
```
### Return:
**200 Response:**
```json
{
  "success": true
}
```
**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```

---

### **List MFA Methods**

#### `GET /mfa/methods`
_List all active MFA methods._

- **Permissions:** Authenticated user

### Request:
**Headers:**
```
Authorization: Bearer <access_token>

Cookie:refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires=”datetime”; secure; HttpOnly; SameSite=Strict
```
### Return:
**200 Response:**
```json
{
  "method_types": ["totp"]
}
```
**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```

---

### **Disable MFA**

#### `POST /mfa/app/disable`
_Disable the current MFA method._

- **Permissions:** Authenticated user, and the user's password in the payload.
  A missing or wrong password is answered with `403`.

### Request:
**Headers:**
```
Authorization: Bearer <access_token>

Cookie:refresh-token={project_prefix}{hex-encoded token}; Max-Age={seconds}; Path=/api/auth/;
expires=”datetime”; secure; HttpOnly; SameSite=Strict
```

**Payload:**
```json
{
  "method_type": "totp",
  "password": "<user password>"
}
```
### Return:
**200 Response:**
```json
{
  "success": true
}
```
**Error Response (400, 401, 403, 500):**
```json
{
  "message": "<i18n translationKey for generic error message>"
}
```

---

## 📖 Glossary

- `< >`: required param
- `[ ]`: optional param (can be null)
- `{project_prefix}`: the configured project prefix (e.g. `MYAPP_`)
- `{hex-encoded token}`: the refresh token payload — an opaque hex string
  encoding the token id and a random 32-byte secret. It is **not** a machine or
  device identifier.
