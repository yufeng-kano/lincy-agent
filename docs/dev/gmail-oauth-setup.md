# Gmail OAuth2 設定

讓 Gmail adapter（`src/lincy/agent/adapters/gmail.py`）存取 agent 自己的 Gmail 信箱。`GMAIL_CLIENT_ID`、`GMAIL_CLIENT_SECRET`、`GMAIL_REFRESH_TOKEN` 三個值缺任何一個，`build.py` 就不建立 adapter，也不報錯。

## 1. 啟用 Gmail API

沒啟用會一直回 403。

1. [Google Cloud Console](https://console.cloud.google.com/) 建立或選擇專案
2. **APIs & Services → Library**，搜尋 `Gmail API`，按 **Enable**
3. 頁面變成 **Manage** 代表已啟用

## 2. 設定 OAuth 同意畫面

1. **APIs & Services → OAuth consent screen**（或 **Google Auth Platform**），選 **External**
2. 填 App name 與聯絡 email
3. **資料存取權**（Scopes）：新增 `https://mail.google.com/`（會出現在「受限制範圍」的 Gmail 範圍下），儲存
4. **目標對象**（Test users）：加入 agent 用的 Gmail 帳號
5. 授權網域欄位留空，Desktop app 不需要

## 3. 建立 OAuth client

1. **用戶端**（Credentials）→ **Create Credentials → OAuth client ID**
2. Application type 選 **電腦版應用程式（Desktop app）**，不要選 Web application
3. 記下 Client ID 與 Client Secret

## 4. 取得 refresh token

```bash
uv run python scripts/gmail_auth.py
```

貼上 Client ID 與 Client Secret 後，腳本在 `http://localhost:8091` 等 OAuth callback（port 要空著，120 秒逾時）並開瀏覽器。用 **agent 的 Gmail 帳號** 登入並同意，腳本會印出三行 `GMAIL_*`。

## 5. 填入 `.env` 並啟動

把三行貼到 repo 根目錄的 `.env`（`CHAT_AGENT_USER` 也要設），然後 `uv run lincy start`。adapter 註冊訊息是 `logger.debug` 等級，預設看不到；log 裡沒有 Gmail 錯誤就是正常。log 在 stderr，launchd 下是 `logs/lincy.log`。

## 設定

`cfgs/agent.yaml` 的 `channels.gmail`（schema：`GmailChannelConfig`，`src/lincy/core/schema.py`）：

| 鍵 | 預設 | 說明 |
|----|------|------|
| `enabled` | `true` | `false` 停用 adapter，不必刪 `.env` |
| `poll_interval` | `45` | 幾秒 poll 一次 inbox（`cfgs/agent.yaml` 目前設 5） |
| `max_age_minutes` | `null` | 比這更舊的信不處理；`null` 不限 |
| `thread_max_age_days` | `7` | 信件串最後活動超過幾天，主動續聊時就不再沿用 |
| `ignore_senders` | `[]` | 寄件者子字串比對，命中就自動封存不處理 |

## 長期使用

OAuth app 在 **Testing** 狀態時，refresh token 7 天過期，過期要重跑第 4 步。要解除就到 Google Auth Platform → **目標對象** → 發布應用程式；個人用途不需要 Google 審核，驗證警告可忽略。

## 故障排除

| 錯誤 | 原因 | 解法 |
|------|------|------|
| `403 Forbidden` | Gmail API 沒啟用 | 回第 1 步 |
| `403 Forbidden`（API 已啟用） | 沒加 scope | 回第 2 步加 `https://mail.google.com/`，再重跑第 4 步 |
| `invalid_grant` | refresh token 過期 | 重跑第 4 步，或發布 app |
| `access_denied` | agent 帳號不在 Test users | 回第 2 步 |
| `invalid_client` | Client ID / Secret 錯誤 | 對照第 3 步 |
| `網域無效：須為頂層私人網域` | 同意畫面填了授權網域 | 欄位留空 |
| adapter 沒啟動 | `.env` 缺 `GMAIL_*` | 三個值都要有 |
