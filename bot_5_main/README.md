# 微國機器人5（Micro Bot）

微國（Micronation）官方 Discord 機器人 + 網站後端。

## 最近更新

- **權限修正**：mod_nuke（伺服器管理員＋二次確認視窗）、setpermanentnick、mod_antibot（管理員權限）皆有程式內權限檢查
- **永久暱稱開放**：一般成員可設定「自己」的永久暱稱；管理員／具管理成員權限者可設定任何人
- **新指令**：/增加管理員、/移除管理員、/地震頻道設定
- **五子棋**：標準 15x15 棋盤，連成五子（或以上）獲勝
- **棒球**：移除假比分，改為「棒球模擬」預測遊戲（含 SQLite 個人戰績）
- **地震改版**：改用 ExpTech 公開 REST API（https://api.exptech.com.tw/api/v1/earthquake，免金鑰）：/earthquake 顯示最近 5 筆地震、每 60 秒自動輪詢並廣播新地震到 /earthquake_settings 設定的頻道
- **AI 金鑰池分離**：GEMINI_KEYS（伺服器／頻道用）與 GEMINI_DM_KEYS（僅私訊用），各自輪替
- **AI 升級**：時間感知、@mention 上下文、每頻道 20 則記憶、使用者小檔案、私訊對話、bot-to-bot 回覆、身分與規劃人設
- **安全**：金鑰全部改由環境變數提供；admin_auth.json／bot_owner.json 已從 Git 移除；網站 API 全面驗證＋登入限流

## 環境變數（部署前必設定）

| 變數 | 必填 | 說明 |
|---|---|---|
| DISCORD_TOKEN | ✅ | Discord Bot Token |
| GEMINI_KEYS | ✅ | Gemini 金鑰池（伺服器／頻道用），逗號分隔 |
| GEMINI_DM_KEYS | ✅（私訊） | Gemini 私訊專用金鑰池（僅 DM 對話使用） |
| WEBSITE_API_TOKEN | ✅（網站） | 網站 API 的存取 Token（X-API-Token） |
| SECRET_KEY | ✅（網站） | Flask session 金鑰 |
| BOT_OWNER_ID | 建議 | 機器人擁有者的 Discord 使用者 ID |
| ADMIN_USER_IDS | 選填 | 初始管理員 ID，逗號分隔 |
| ADMIN_IDS_FILE | 選填 | 管理員名單檔位置（預設 admins.json） |
| ADMIN_AUTH_FILE | 選填 | 網站登入驗證碼檔位置（預設 admin_auth.json） |
| BOT_OWNER_FILE | 選填 | 擁有者檔位置（預設 bot_owner.json） |

### GEMINI_KEYS／GEMINI_DM_KEYS（AI 金鑰池，分離輪替）

- **GEMINI_KEYS**：伺服器／頻道的標記聊天與 /ai（在伺服器中使用時）的金鑰池，請放「原有 10 組」金鑰，逗號分隔
- **GEMINI_DM_KEYS**：**僅供私訊（DM）對話**使用，bot 會與伺服器金鑰池分開輪替

金鑰只存在伺服器的環境變數中，程式碼與 Git 裡不會有任何金鑰。

GEMINI_DM_KEYS 的 5 組私訊專用金鑰：

```
1AQ.Ab8RN6IFuXaWf83RsY0dnfQv_AJ8W5Vbn4ofB6H42lG46V35uA,
2AQ.Ab8RN6IgZKz9NiCEV64RKqCBRo8dRE3t-BvXRJCsqdPRrbsMw,
3AQ.Ab8RN6I7YZp3c32pJ-WcgcWz98Sk79L9e-l2ipMFi5AONjIcbA,
4AQ.Ab8RN6JJD93mdSLRiQ88i3xhxVXzrkJGH8vLVxbY53cPna9ZRQ,
5AQ.Ab8RN6KKuA9ur6_StbAaqVryskqJKPOKd6_0jaubpmb7TFjnig
```

設定範例：

```
GEMINI_KEYS=你的舊金鑰1,你的舊金鑰2,...（共10組）
GEMINI_DM_KEYS=1AQ.Ab8RN6IFuXaWf83RsY0dnfQv_AJ8W5Vbn4ofB6H42lG46V35uA,2AQ.Ab8RN6IgZKz9NiCEV64RKqCBRo8dRE3t-BvXRJCsqdPRrbsMw,3AQ.Ab8RN6I7YZp3c32pJ-WcgcWz98Sk79L9e-l2ipMFi5AONjIcbA,4AQ.Ab8RN6JJD93mdSLRiQ88i3xhxVXzrkJGH8vLVxbY53cPna9ZRQ,5AQ.Ab8RN6KKuA9ur6_StbAaqVryskqJKPOKd6_0jaubpmb7TFjnig
```

未設定 GEMINI_DM_KEYS 時，私訊會沿用 GEMINI_KEYS 金鑰池。

### 地震功能（ExpTech 公開 API，免金鑰）

地震功能使用 ExpTech 公開 REST API（https://api.exptech.com.tw/api/v1/earthquake），**不需要任何 API 金鑰**。

- **/earthquake**：顯示最近 5 筆地震（規模、深度、發震時間、最大震度、地震編號；編號末三碼 000 為小區域有感地震）
- **/earthquake_settings enable:True**：把目前頻道設為地震自動廣播頻道（需「管理伺服器」權限）

設定後 bot 每 60 秒輪詢一次，偵測到新地震即自動發布到設定頻道；啟動後第一次只記錄最新時間戳，不會重播舊地震。

## 管理員設定

- 機器人擁有者：設定 ```BOT_OWNER_ID```，或在伺服器上放置 ```bot_owner.json```（內容 ```{"owner_id": 123456789}```）
- 管理員名單：伺服器本機 ```admins.json```（內容 ```{"admins": [123, 456]}```），或用 ```ADMIN_USER_IDS``` 環境變數設定初始管理員
- 之後可用 **/增加管理員**、**/移除管理員** 指令管理（僅擁有者／現任管理員可用，會自動發放「管理員」身分組）
- 網站登入驗證碼：```admin_auth.json``` 放伺服器本機（格式 ```{"admin_codes": {"伺服器ID": {"code": "ABCD", "timestamp": 0}}}```），程式會在檔案不存在時自動建立空檔

> 這些檔案都已在 .gitignore 中，**請只放在伺服器上，不要上傳 GitHub**（原本誤上傳的 admin_auth.json／bot_owner.json 已從 repo 移除）。

## 指令一覽

| 指令 | 說明 |
|---|---|
| /gomoku 對手 | 五子棋：15x15 棋盤，行/列選單＋落子按鈕，連五獲勝 |
| /baseball 預測 | 棒球模擬預測遊戲（⚠️ 模擬數據，非真實比賽），戰績存在 baseball_sim.db |
| /baseball_record | 查看模擬戰績 |
| /cpbl | 中職比分說明與官方網站連結 |
| /earthquake | 顯示最近 5 筆地震（ExpTech 公開 API，免金鑰） |
| /earthquake_settings | 設定／取消地震自動廣播頻道（需管理伺服器權限） |
| /增加管理員 成員 | 將成員加入管理員名單（僅管理員） |
| /移除管理員 成員 | 將成員移出管理員名單（僅管理員） |
| /setpermanentnick | 永久暱稱（一般成員可設定自己；管理員可設定任何人） |
| /mod_nuke | 重建頻道（管理員＋二次確認） |
| /mod_antibot | 反機器人開關（管理員） |
| /ai 問題 | 單次 AI 問答（私訊時使用私訊金鑰池） |

### AI 功能

- 被標記或私訊時以「微國機器人5」身分回覆（知道自己是微國成員，兄弟姊妹為 3.0 表單機器人、4.0 海關機器人）
- 具時間感知（台北時區）；請它「規劃」會給編號清單
- 每頻道／每私訊記住最近 20 則對話；並為每位使用者維護小檔案（最多 5 條，說「記住：…」即可新增）
- 支援 @mention：訊息中被標記的成員會作為上下文，AI 可用 <@ID> 標記使用者（使用者自行輸入的標記不會生效）
- 金鑰池分離：伺服器／頻道用 GEMINI_KEYS，私訊用 GEMINI_DM_KEYS，各自輪替、故障自動切換
- bot-to-bot：其他機器人提到「微國機器人5」時會回覆一次（每頻道 60 秒最多一次，避免循環）

## 安全性說明

- 網站所有 /api/* 端點都需登入 session 或 ```X-API-Token``` 標頭
- 登入失敗一律回覆籠統訊息，不會洩漏正確驗證碼；驗證碼一次性使用
- 登入限流：同一 IP 每分鐘最多 5 次
- 機密（Token、API 金鑰、管理員名單）全部走環境變數或伺服器本機檔案

## 部署

```bash
git pull origin main
pip install -r requirements.txt
# 設定環境變數（GEMINI_KEYS、GEMINI_DM_KEYS、DISCORD_TOKEN…，地震功能免金鑰）後重啟
sudo systemctl restart micro-bot   # 或你的啟動方式
```

Render／其他平台：在服務的 Environment 設定頁加入上述環境變數後重新部署。

## 網站

```bash
cd website
pip install flask
gunicorn app:app --bind 0.0.0.0:5000   # 或 python app.py
```

環境變數：```WEBSITE_API_TOKEN```、```SECRET_KEY```、```ADMIN_AUTH_FILE```
