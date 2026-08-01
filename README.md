# AI Monitor

一個 [Rainmeter](https://www.rainmeter.net/) skin，在桌面上顯示 Claude / Codex (ChatGPT) / OpenCode 這幾個 AI coding 工具的訂閱狀態與剩餘額度（5 小時 / 週 / 月），並附帶偵測 VS Code AI 擴充套件登入狀態的功能。

## 運作方式

1. `ai_quota.1m.py`（Python）定期執行，向各服務查詢用量，並把結果寫成 `ai_quota_status.inc`。
2. `AIMonitor.ini` 透過 `@include` 讀入 `ai_quota_status.inc` 取得初始值；`AIMonitor.lua` 每 30 秒重新讀一次同一個檔案，把數值寫回 Rainmeter 的 measure/meter 讓進度條即時更新。
3. Python 腳本本身不由 Rainmeter 觸發，需要另外用排程器（例如 Windows工作排程器）每分鐘執行一次。

## 檔案結構

| 檔案 | 說明 |
| --- | --- |
| `AIMonitor.ini` | Rainmeter skin 主體（外觀、measure、meter 定義） |
| `AIMonitor.lua` | 讀取狀態檔並更新 skin 上的數值/進度條 |
| `ai_quota.1m.py` | 抓取各服務用量的 Python 收集腳本 |
| `ai_quota_status.inc` | 執行時由 Python 腳本產生的狀態檔（未納入版控） |
| `opencode-go.json.example` | OpenCode Go dashboard 認證設定範本 |
| `@Resources/Background.png` | skin 背景圖 |
| `test.ini` | 最簡單的 Rainmeter 測試 skin |

## 需求

- Windows + [Rainmeter](https://www.rainmeter.net/)
- Python 3

## 安裝

1. 將本專案放到 Rainmeter 的 `Skins` 目錄下（或依需求調整 `AIMonitor.ini`、`ai_quota.1m.py` 內寫死的 `D:\AI_Monitor\...` 路徑）。
2. 在 Rainmeter 中載入並啟用 `AIMonitor.ini`。
3. 用工作排程器（或任何排程工具）設定每分鐘執行一次：
   ```
   python ai_quota.1m.py
   ```
   這會產生/更新 `ai_quota_status.inc`，skin 才會有數值可顯示。

## 資料來源

- **Claude**：讀取 `~/.claude.json`，並呼叫 Anthropic API 的 rate limit 端點。
- **Codex (ChatGPT)**：讀取 `~/.codex/auth.json`，或退而求其次讀取 VS Code 的 `state.vscdb`（`openai.chatgpt` / GitHub Copilot Chat 擴充套件狀態）。
- **OpenCode**：以 [opencode-bar](https://github.com/opgginc/opencode-bar) 相同的方式，用瀏覽器 `auth` cookie 抓取 opencode.ai workspace dashboard 頁面內嵌的用量資料；若未設定憑證，會退回讀取本機的 `opencode-quota` CLI 或 OpenUsage Dashboard 輸出（如果有安裝的話）作為備援來源。

## 設定 OpenCode 認證

OpenCode Go dashboard 需要 workspace ID 與登入用的 session cookie，二選一設定方式：

**互動式設定（推薦）**

```
python ai_quota.1m.py --init
```

會引導輸入 workspace ID 與 auth cookie，寫入 `opencode-go.json` 並立即驗證是否可用。

**手動設定**

複製 `opencode-go.json.example` 為 `opencode-go.json`，填入：

- `workspaceId`：從 `https://opencode.ai/workspace/<wrk_ID>/go` 網址取得
- `authCookie`：在瀏覽器 DevTools → Application → Cookies → `opencode.ai` 底下，`auth` cookie 的值

也可以改用環境變數 `OPENCODE_GO_WORKSPACE_ID` / `OPENCODE_GO_AUTH_COOKIE`，優先權高於設定檔。

> `opencode-go.json` 內含有效的 session cookie，等同於帳號登入憑證，已加入 `.gitignore`，請勿提交或公開分享。cookie 過期後重新執行 `--init` 即可。

## 授權

MIT
