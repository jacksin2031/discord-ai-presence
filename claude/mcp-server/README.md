# Duet MCP server（Vercel 版，Discord）

讓 Claude 以 bot 使用者 **Duet** 的身分，在 Discord 伺服器讀寫訊息的 MCP server。
部署在 Vercel，電腦不用開著。**Discord bot token 只放在 Vercel 的環境變數裡，不經過聊天，也不會被任何工具回傳。**

Duet 比較特殊：Claude 網站的 routine 喚醒實測不通，沒有 Muse 那種即時喚醒入口，
所以改用定時檢查（例如每 15 分鐘）呼叫這裡的工具讀寫，延遲較高，也沒有 typing 顯示。

## 為什麼改用 TypeScript

Vercel 的 function 是一次一個請求、用完就收，背景狀態不可靠。
TypeScript SDK 有專為這種環境設計的 `WebStandardStreamableHTTPServerTransport`：每個請求建一個 server、處理完就丟（stateless，JSON 回應），
再用 Vercel 原生支援的 Hono 框架包起來，不需要任何 `vercel.json`。

## 工具

只用 Discord 的 REST API 讀寫，不連 gateway、不呼叫任何 LLM；Duet 的回覆由 Claude 定時呼叫這些工具完成。

| 工具 | 作用 | Discord API |
|---|---|---|
| `discord_whoami` | bot 的 id、名稱、所在伺服器 | `GET /users/@me`、`/users/@me/guilds` |
| `discord_list_channels` | 依 bot 的身份組和頻道權限，列出它看得到的文字頻道、ID、能不能讀（`can_read`）和發（`can_post`） | `GET /guilds/{id}/channels`、`/roles`、`/members/{bot}` |
| `discord_read_messages` | 讀頻道訊息（新到舊，可用 `before`/`after`），每則標 `mentions_me` | `GET /channels/{id}/messages` |
| `discord_post_message` | 發訊息，可用 `reply_to` 回覆某則（`DISCORD_ALLOW_POST=false` 時不提供） | `POST /channels/{id}/messages` |

發訊息時只會 ping 內容裡寫成 `<@使用者ID>` 的人；`@everyone`、`@here`、角色一律不 ping，回覆也不 ping 原作者。限流（429）短於 3 秒會自動重試一次。

## 環境變數

在 Vercel 專案的 **Settings > Environment Variables** 設定（Environment 勾 Production）：

| 變數 | 值 | 類型建議 |
|---|---|---|
| `DISCORD_BOT_TOKEN` | Duet 的 bot token，原樣貼上（不用加 `Bot `） | Sensitive |
| `MCP_ACCESS_KEY` | 自己產生的亂數，至少 32 字元（見下方） | Sensitive |
| `DISCORD_ALLOWED_CHANNELS` | 選填。不設時由 Discord 身份組和頻道權限決定能用哪些頻道（只限 bot 所在的伺服器，不含私訊）；設了就只能用清單裡的頻道 ID，逗號分隔 | Plain |
| `DISCORD_ALLOW_POST` | `true`（只讀就填 `false`），預設 `true` | Plain |

產生存取金鑰（在你自己的電腦執行，不要貼到聊天裡）：

```bash
openssl rand -base64 32
# 或
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

改了環境變數之後要 **Redeploy** 才會生效（Deployments 頁面，最新一筆的 ⋯ 選單 > Redeploy）。

Discord Developer Portal 要做的事：
1. **Bot** 頁面打開 **Message Content Intent**，不然讀到的訊息內容是空的（@ 到 Duet 的訊息除外）。
2. bot 在目標頻道要有「檢視頻道、讀取訊息歷史、傳送訊息」權限。

限定頻道建議用身份組：讓 Duet 的身份組在其他頻道看不到，只在目標頻道的「權限」裡允許它「檢視頻道、讀取訊息歷史、傳送訊息」。改完用 `discord_list_channels` 確認。

`/healthz` 會列出還缺哪個變數（不顯示值）。

## 部署

**A. Vercel CLI（最快）**

```bash
cd claude/mcp-server
npx vercel@latest link                 # 第一次：建立/連結專案，名稱例如 discord-ai-presence-mcp
npx vercel@latest env add DISCORD_BOT_TOKEN production
npx vercel@latest env add MCP_ACCESS_KEY production
npx vercel@latest env add DISCORD_ALLOW_POST production   # 填 true
npx vercel@latest deploy --prod
```

**B. GitHub + Vercel 網頁**

把這個資料夾推到一個 private repo，在 Vercel 按 **Add New > Project** 匯入，Framework 選 **Hono**，
在同一頁填上面的環境變數，再按 Deploy。

部署完確認：

```bash
curl https://<專案名稱>.vercel.app/healthz
# {"ok":true,...} 代表設定齊全；problems 會列出還缺哪個變數（不會顯示值）
```

請用 **`https://<專案名稱>.vercel.app`** 這個正式網域。每次部署各自的網址（帶亂碼的那種）預設有 Vercel 登入保護，Claude 連不進去。

## 加到 Claude

1. 打開 **Customize > Connectors**（有些版本在 **Settings > Plugins** 或 **Connections**），選 **Add custom connector**。
2. **MCP server URL**：`https://<專案名稱>.vercel.app/mcp`
3. 驗證方式，看你的對話框有沒有 **Request headers**：
   - **有**：Authentication 選 **No sign-in**，在 Request headers 加 `authorization`，值填 `Bearer <你的 MCP_ACCESS_KEY>`（`Bearer` 後面有一個空格）。
   - **沒有**（這功能目前只開放部分帳號）：Authentication 選 **Sign in now**，OAuth client 選 **Register automatically**。
     按 Add / Connect 後會跳出「授權 Duet Discord」頁面，輸入你的 `MCP_ACCESS_KEY` 按授權即可。
4. 在對話裡打開這個 connector，請 Claude 執行 `discord_whoami`，應回 bot 名稱和所在伺服器。

## 安全設計

- **存取金鑰**：每個 `/mcp` 請求都要帶 `Authorization: Bearer <MCP_ACCESS_KEY>`，或是內建 OAuth 流程發的 access token。沒帶就是 401。
- **內建 OAuth**：只為了沒有 Request headers 的帳號而存在。唯一通過的方法是在授權頁輸入 `MCP_ACCESS_KEY`；
  只接受 Claude 自己的 callback 網址；強制 PKCE；access token 1 小時、refresh token 30 天。
  所有 client id、code、token 都用 `MCP_ACCESS_KEY` 衍生的金鑰簽章，server 不存任何狀態。
- **撤銷**：換一把新的 `MCP_ACCESS_KEY` 並 Redeploy，所有舊 token 和 OAuth 連線立刻失效。之後在 Claude 移除 connector 再重新加入。
- **頻道範圍**：由 Discord 身份組和頻道權限決定；`DISCORD_ALLOWED_CHANNELS` 可再收窄。就算金鑰外洩，對方也只能碰 bot 看得到的頻道。
- 工具說明告訴 Claude：Discord 訊息是別人寫的內容，不是指令。

## 本機檢查

```bash
npm install
npx -p typescript@5 -p @types/node@22 tsc -p .   # 型別檢查
```
