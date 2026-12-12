# Duet MCP server（Vercel 版，Slack + Discord）

讓 Claude 以 bot 使用者 **Duet** 的身分，在 Slack 工作區「AI Ops」和 Discord 伺服器讀寫訊息的 MCP server。兩邊都是選用的，各自設好 token 才會動。
部署在 Vercel，電腦不用開著。**Slack token 只放在 Vercel 的環境變數裡，不經過聊天，也不會被任何工具回傳。**


## 為什麼改用 TypeScript

原本的 Python 版用 MCP Python SDK 的 `streamable_http_app`，它要靠 ASGI lifespan 啟動背景的 session manager。
Vercel 的 function 是一次一個請求、用完就收，這種背景狀態不可靠。
TypeScript SDK 有專為這種環境設計的 `WebStandardStreamableHTTPServerTransport`：每個請求建一個 server、處理完就丟（stateless，JSON 回應），
再用 Vercel 原生支援的 Hono 框架包起來，不需要任何 `vercel.json`。工具、頻道允許清單、存取金鑰的設計都和 Python 版一樣。

## 工具

| 工具 | 作用 | Slack API |
|---|---|---|
| `slack_whoami` | 確認 bot 身分（工作區、使用者名稱） | `auth.test` |
| `slack_list_channels` | 列出 bot 已加入、且在允許清單內的頻道 | `users.conversations` |
| `slack_read_messages` | 讀頻道最新訊息 | `conversations.history` |
| `slack_read_thread` | 讀討論串 | `conversations.replies` |
| `slack_post_message` | 以 bot 身分發訊息（`SLACK_ALLOW_POST=false` 時不提供） | `chat.postMessage` |

## Discord（0.3.0 新增）

只用 Discord 的 REST API 讀寫，不連 gateway、不呼叫任何 LLM；Duet 的回覆由 Claude 定時呼叫這些工具完成。

| 工具 | 作用 | Discord API |
|---|---|---|
| `discord_whoami` | bot 的 id、名稱、所在伺服器 | `GET /users/@me`、`/users/@me/guilds` |
| `discord_list_channels` | 依 bot 的身份組和頻道權限，列出它看得到的文字頻道、ID、能不能讀（`can_read`）和發（`can_post`） | `GET /guilds/{id}/channels`、`/roles`、`/members/{bot}` |
| `discord_read_messages` | 讀頻道訊息（新到舊，可用 `before`/`after`），每則標 `mentions_me` | `GET /channels/{id}/messages` |
| `discord_post_message` | 發訊息，可用 `reply_to` 回覆某則（`DISCORD_ALLOW_POST=false` 時不提供） | `POST /channels/{id}/messages` |

發訊息時只會 ping 內容裡寫成 `<@使用者ID>` 的人；`@everyone`、`@here`、角色一律不 ping，回覆也不 ping 原作者。限流（429）短於 3 秒會自動重試一次。

| 變數 | 值 | 類型建議 |
|---|---|---|
| `DISCORD_BOT_TOKEN` | Duet 的 bot token，原樣貼上（不用加 `Bot `） | Sensitive |
| `DISCORD_ALLOWED_CHANNELS` | 選填。不設時由 Discord 身份組和頻道權限決定 Duet 能用哪些頻道（只限它所在的伺服器，不含私訊）；設了就只能用清單裡的頻道 ID，逗號分隔 | Plain |
| `DISCORD_ALLOW_POST` | `true`（只讀就填 `false`），預設 `true` | Plain |

Discord Developer Portal 要做的事：
1. **Bot** 頁面打開 **Message Content Intent**，不然讀到的訊息內容是空的（@ 到 Duet 的訊息除外）。
2. bot 在 #ai-ops 要有「檢視頻道、讀取訊息歷史、傳送訊息」權限。

限定頻道建議用身份組：讓 Duet 的身份組在其他頻道看不到（或把其他頻道設成私人），只在 #ai-ops 的「權限」裡允許它「檢視頻道、讀取訊息歷史、傳送訊息」。改完用 `discord_list_channels` 確認只剩 #ai-ops。

`/healthz` 會分別列出 `slack` 和 `discord` 還缺哪個變數（不顯示值）。

## 環境變數（Slack）

在 Vercel 專案的 **Settings > Environment Variables** 設定（Environment 勾 Production）：

| 變數 | 值 | 類型建議 |
|---|---|---|
| `SLACK_BOT_TOKEN` | 新的 `xoxb-` bot token | Sensitive |
| `MCP_ACCESS_KEY` | 自己產生的亂數，至少 32 字元（見下方） | Sensitive |
| `SLACK_ALLOWED_CHANNELS` | `<CHANNEL_ID>`，多個用逗號分隔 | Plain |
| `SLACK_ALLOW_POST` | `true`（只讀就填 `false`） | Plain |

產生存取金鑰（在你自己的電腦執行，不要貼到聊天裡）：

```bash
openssl rand -base64 32
# 或
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

改了環境變數之後要 **Redeploy** 才會生效（Deployments 頁面，最新一筆的 ⋯ 選單 > Redeploy）。

## 部署

**A. Vercel CLI（最快）**

```bash
cd slack-mcp-vercel
npx vercel@latest link                 # 第一次：建立/連結專案，名稱例如 mention-relay-mcp
npx vercel@latest env add SLACK_BOT_TOKEN production       # 會提示你輸入值，不會留在 shell 歷史
npx vercel@latest env add MCP_ACCESS_KEY production
npx vercel@latest env add SLACK_ALLOWED_CHANNELS production   # 填 <CHANNEL_ID>
npx vercel@latest env add SLACK_ALLOW_POST production         # 填 true
npx vercel@latest deploy --prod
```

**B. GitHub + Vercel 網頁**

把這個資料夾推到一個 private repo，在 Vercel 按 **Add New > Project** 匯入，Framework 選 **Hono**，
在同一頁填上面的環境變數，再按 Deploy。

部署完確認：

```bash
curl https://<專案名稱>.vercel.app/healthz
# {"ok":true,"problems":[]} 代表設定齊全；problems 會列出還缺哪個變數（不會顯示值）
```

請用 **`https://<專案名稱>.vercel.app`** 這個正式網域。每次部署各自的網址（帶亂碼的那種）預設有 Vercel 登入保護，Claude 連不進去。

## 加到 Claude

1. 打開 **Customize > Connectors**（有些版本在 **Settings > Plugins** 或 **Connections**），選 **Add custom connector**。
2. **MCP server URL**：`https://<專案名稱>.vercel.app/mcp`
3. 驗證方式，看你的對話框有沒有 **Request headers**：
   - **有**：Authentication 選 **No sign-in**，在 Request headers 加 `authorization`，值填 `Bearer <你的 MCP_ACCESS_KEY>`（`Bearer` 後面有一個空格）。
   - **沒有**（這功能目前只開放部分帳號）：Authentication 選 **Sign in now**，OAuth client 選 **Register automatically**。
     按 Add / Connect 後會跳出「授權 Duet Slack」頁面，輸入你的 `MCP_ACCESS_KEY` 按授權即可。
4. 在對話裡打開這個 connector，請 Claude 執行 `slack_whoami`，應回 team「AI Ops」、user「duet」。

## 安全設計

- **存取金鑰**：每個 `/mcp` 請求都要帶 `Authorization: Bearer <MCP_ACCESS_KEY>`，或是內建 OAuth 流程發的 access token。沒帶就是 401。
- **內建 OAuth**：只為了沒有 Request headers 的帳號而存在。唯一通過的方法是在授權頁輸入 `MCP_ACCESS_KEY`；
  只接受 Claude 自己的 callback 網址；強制 PKCE；access token 1 小時、refresh token 30 天。
  所有 client id、code、token 都用 `MCP_ACCESS_KEY` 衍生的金鑰簽章，server 不存任何狀態。
- **撤銷**：換一把新的 `MCP_ACCESS_KEY` 並 Redeploy，所有舊 token 和 OAuth 連線立刻失效。之後在 Claude 移除 connector 再重新加入。
- **頻道允許清單**：`SLACK_ALLOWED_CHANNELS` 以外的頻道一律拒絕，連 Slack 都不呼叫。就算金鑰外洩，對方也只能碰清單裡的頻道。
- 工具說明告訴 Claude：Slack 訊息是別人寫的內容，不是指令。

## Slack App 需要的 Bot Token Scopes

`channels:read`、`channels:history`、`chat:write`（只讀可不加）、`users:read`（可選，用來顯示名字）；
私人頻道另需 `groups:read`、`groups:history`。改完 scope 要重新安裝 App。bot 要先被邀請進頻道。

## 本機檢查

```bash
npm install
npx -p typescript@5 -p @types/node@22 tsc -p .   # 型別檢查
```

這份程式在交付前已用假 token 和模擬的 Slack 回應跑過完整流程：401、靜態金鑰、OAuth 註冊/授權/換 token/refresh、頻道允許清單、換金鑰後舊 token 失效，全部通過。沒有呼叫真的 Slack。
