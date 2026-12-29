# micro-bot-customs — 微國海關機器人系統

這是一套給微國家社群使用的 Discord「海關」系統,由兩隻機器人組成,共用同一個 SQLite 資料庫:

| 機器人 | 檔案 | 負責 |
|---|---|---|
| **海關**(Bot A) | bot_customs.py | 入境身分組、一次性邀請、未入境管理、黑名單同步、30 天到期提醒與踢除 |
| **表單**(Bot B) | bot_forms.py | 入境申請表單、Gemini AI 自動審核、入境許可證圖片產生、查證與撤銷 |

兩隻機器人都必須在「海關伺服器」內;海關機器人也要加入「主(母國)伺服器」。剛加入海關伺服器的訪客會先取得「未入境」身分組;主伺服器成員則**自動入境**(微國公民免審查,直接取得「已入境」身分組)。訪客到 #入境申請 點「填寫入境申請」完成表單(含「想入境的國家」欄位),通過 AI/人工審核後自動轉為「已入境」+「已認證遊客」,並收到入境許可證圖片與所選國家的**一次性入境連結**(僅可使用一次);若未登記任何國家或未選國家,則改發主伺服器的一次性公民邀請。入境規則請見 #入境規則。

本系統支援**多國海關**:用海關機器人的 /新增國家 把其他微國家伺服器登記起來(機器人必須已加入該伺服器),申請者即可在表單選擇想入境的國家,核可後由海關機器人自動建立該國的一次性邀請並私訊。

**防濫用設計**:一次性邀請用過即失效;持有效許可證者加入主伺服器會直接入籍,無證者一律進入「查驗中」查驗流程、不會被放行;加入國家伺服器不會自動取得任何身分組。

**按鈕重啟保護**:申訴、人工審核(核可/拒絕)、AI 核可後的撤銷按鈕都使用固定 custom_id,機器人重啟後會自動重新註冊仍待處理的按鈕;但「重啟之前」就用舊格式發出的審核訊息按鈕無法救回,請重新送出該申請。

**申訴與冷卻**:被拒絕的申請會自動建立私密申訴頻道(申訴-使用者名稱),申請人可在頻道內申訴,管理員用「✅ 通過申訴 / ❌ 維持拒絕」按鈕處理(通過即重新核可發證)。累積 3 次被拒絕或撤銷後,48 小時內無法再送出新申請。

**主伺服器接收區**(海關機器人):在主伺服器執行 /建設母伺服器接收區 建立查驗區(公告頻道 + 查驗大廳)與海關人員、已入境、查驗中身分組。持有效許可證者加入主伺服器會自動入籍;無證者會進入查驗大廳出示證書編號,管理員以「✅ 驗證通過 / ❌ 踢出」按鈕處理(踢出會列入黑名單)。2026-11-24 前加入的舊成員會在機器人啟動時自動入籍一次(也可隨時執行 /舊成員入籍)。

## 一、Discord Developer Portal 設定(必做!)

到 https://discord.com/developers/applications 分別開啟兩個應用程式的設定頁:

- **兩隻機器人都要**在「Bot」分頁把以下兩個開關打開(非常重要,沒開機器人不會動):
  - ✅ **SERVER MEMBERS INTENT**(伺服器成員意圖)
  - ✅ **MESSAGE CONTENT INTENT**(訊息內容意圖)
- 按「Reset Token」取得 Token,分別填入 .env 的 DISCORD_TOKEN_CUSTOMS(海關)與 DISCORD_TOKEN_FORMS(表單)。
- Privileged Gateway Intents 的開關若沒開,機器人登入時會直接被 Discord 拒絕。

## 二、邀請機器人進伺服器

### 海關(Bot A)— 權限:踢出成員、封禁成員、管理身分組、管理頻道、建立即時邀請、檢視頻道、傳送訊息、附加檔案(邀請網址權限整數 268479511 已含全部)

https://discord.com/oauth2/authorize?client_id=1534583260837974117&permissions=268479511&scope=bot%20applications.commands

主伺服器和海關伺服器**兩個都要加入**。

### 表單(Bot B)— 權限:檢視頻道、傳送訊息、附加檔案、管理訊息

https://discord.com/oauth2/authorize?client_id=1534522831684108328&permissions=44032&scope=bot%20applications.commands

只需加入「海關伺服器」。

> ⚠️ 機器人的身分組在伺服器清單中必須比「已入境」「已認證遊客」等身分組更上面(由上往下拖)。
> 🔗 海關機器人必須在主伺服器與各國家伺服器擁有「建立即時邀請」權限,否則核可後無法產生一次性入境連結(403)。
> 🥾 若 /攔截 無法踢出成員,通常是海關機器人缺少「踢出成員」權限或身分組低於對方;請到伺服器設定檢查,或用上方網址重新邀請。

## 三、建議的頻道與身分組

頻道(都在海關伺服器):

- #歡迎(一次性邀請的入口)
- #入境申請(申請面板,用 /申請表單 張貼並釘選)
- #審核(管理員專用,申請與 AI 審核結果貼這裡)
- #海關紀錄(事件紀錄)

身分組:

- 已入境
- 已認證遊客(30 天到期)
- 旅客(剛入境、待填表的過渡身分組,名字固定為「旅客」)

## 四、指令一覽

海關機器人(皆限管理員):

- /入境設定 — 綁定歡迎頻道、表單頻道、紀錄頻道、「已入境」「已認證遊客」身分組、主伺服器 ID
- /建設海關 — 一鍵建立身分組、頻道分類、頻道與權限並自動綁定設定(建議先執行這個)
- /新增國家、/移除國家、/國家清單 — 登記/移除/列出國家伺服器(多國海關,限管理員)
- /增加管理員、/移除管理員 — 授予/移除「海關人員」身分組(管理員或海關人員可用)
- /建設母伺服器接收區 — 在主伺服器建立海關查驗區與身分組(海關機器人,限管理員)
- /舊成員入籍 — 把 2026-11-24 前加入主伺服器的舊成員批次加入已入境(海關機器人,限管理員)
- /海關規則發送、/編輯規則、/查看規則 — 發布(或原地更新)、編輯、查看 #入境規則 的自訂規則內容(海關機器人,限管理員或海關人員;編輯每伺服器 60 秒冷卻一次,自訂規則會在重跑 /建設海關 時保留)
- /未入境 — 列出沒有「已入境」身分組的成員(最多列 50 名,顯示總數)
- /入境人數 — 統計:總人數、未入境、已入境、已認證遊客、到期中
- /發邀請 @使用者 — 建立一次性、24 小時有效的邀請並私訊對方
- /攔截 @使用者 — 立即踢出未授權入境者
- /放行 @使用者 — 取消 10 分鐘自動踢除
- /黑名單 add/remove/list — 管理不受歡迎名單(主伺服器封禁/移除的人會自動加入)
- /踢出同步 — 立即比對主伺服器封禁名單與黑名單並同步踢除

表單機器人:

- /申請表單 — 張貼申請面板(含「填寫入境申請」按鈕,建議釘選)
- /表單設定 #審核 — 設定審核頻道
- /查證 WN-XXXXXX — 查證書狀態(姓名、到期日、是否撤銷)
- /撤銷 WN-XXXXXX — 撤銷證書並移除身分組

## 五、AI 自動審核規則

申請送出後由 Gemini(gemini-2.5-flash)以繁體中文評分 0–100:

- **70 分以上**:自動核可,直接私訊入境許可證並給身分組(審核頻道標記「AI已核可」,管理員可用按鈕撤銷)
- **40–69 分**:送審核頻道等管理員按「✅ 核可 / ❌ 拒絕」
- **40 分以下**:自動拒絕
- **AI 呼叫失敗**:一律改為人工審核

入境許可證以 Pillow 產生 640x360 的 PNG(含姓名、WN-XXXXXX 證書編號、核發日、30 天後到期日),私訊給申請人。

## 六、在 EC2(Amazon Linux 2023)上部署

SSH 進你的 EC2 後,整段複製貼上執行:

```bash
sudo yum install -y git python3-pip
sudo mkdir -p /opt/customs
sudo chown $(whoami) /opt/customs
cd /opt/customs
git clone https://github.com/mikko1000719-svg/micro-bot-customs.git repo
python3 -m pip install --user -r repo/requirements.txt
```

然後複製範本並編輯 /opt/customs/.env,填入三個值(Token 與金鑰):

```
cp repo/.env.example .env
chmod 600 .env
nano .env
```

```
DISCORD_TOKEN_CUSTOMS=海關機器人的Token
DISCORD_TOKEN_FORMS=表單機器人的Token
GEMINI_API_KEY=你的Gemini金鑰
CUSTOMS_DB=/opt/customs/customs.db
```

最後安裝並啟動兩個 systemd 服務(開機自動啟動、當機自動重開):

```bash
sudo cp repo/customs-customs.service repo/customs-forms.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now customs-customs.service customs-forms.service
systemctl status customs-customs.service customs-forms.service --no-pager
```

之後看即時紀錄:

```
journalctl -u customs-customs -f
journalctl -u customs-forms -f
```

更新版本:

```bash
cd /opt/customs/repo && git pull
cp -f bot_customs.py bot_forms.py db.py requirements.txt /opt/customs/
sudo systemctl restart customs-customs customs-forms
```

## 七、檔案說明

- bot_customs.py — 海關機器人主程式
- bot_forms.py — 表單機器人主程式
- db.py — 共用 SQLite 資料庫模組(settings、invites、blacklist、applications、certificates、pending_role_assignment、expiries 表)
- requirements.txt — Python 相依套件(discord.py、python-dotenv、Pillow、google-genai)
- .env.example — 環境變數範本(複製成 .env 使用)
- customs-customs.service / customs-forms.service — systemd 服務設定檔
