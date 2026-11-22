# macOS 原生個人資料工具

這批工具直接操作 macOS 原生 app 的真實資料，程式在 `src/lincy/tools/builtin/macos_apps/`：

- `calendar_tool`
- `reminders_tool`
- `notes_tool`
- `photos_tool`
- `mail_tool`

目標是足夠強的搜尋、分類探索、讀寫能力，讓 agent 先理解使用者目前的分類結構，再決定資料放哪裡。

## 原則

1. 設定放在 `tools.apple_apps`，不是 `features.*`
2. 預設啟用，但只在 `sys.platform == "darwin"` 註冊（`agent/tool_setup.py`）
3. 每個 app 一個工具、多個 action，不拆成大量零碎 tool；參數定義以各工具的 `*_TOOL_DEFINITION` 為準
4. 寫入前若目標分類不明確，先跑 `catalog` 或 `search`
5. `notes_tool` 建立新筆記時必須指定 `folder_id` 或 `folder_path`，避免丟進預設資料夾
6. `photos_tool` 只負責搜尋、分範圍、匯出；OCR、摘要、整理交給其他工具
7. `notes_tool` 對 LLM 回傳可讀文字，不暴露巨大的 `body_html`
8. 只在 LLM 明確判斷需要時才呼叫，不自動同步到 `agent_note`，不自動建立排程或背景摘要

## 設定

`cfgs/agent.yaml` 的 `tools.apple_apps`（`AppleAppsToolConfig`）：

- `timeout_seconds`：仍走 JXA / AppleScript 的呼叫（Reminders `flagged` 寫入、Notes `get` 與寫入、Mail `trash`）的 timeout；也是 Reminders fetch 與 Photos 每個匯出檔案等待 completion handler 的上限
- `max_search_results`：`search` 結果上限
- `photos_export_dir` / `mail_export_dir`：`photos_tool(action="export")` 與 `mail_tool(action="export_attachment")` 未指定 `destination_dir` 時的預設匯出根目錄，相對 `agent_os_dir`

## 權限

| 權限 | 用途 |
|------|------|
| 行事曆：完整取用 | `calendar_tool`（EventKit） |
| 提醒事項：完整取用 | `reminders_tool`（EventKit） |
| 照片：完整取用 | `photos_tool`（PhotoKit） |
| 完整磁碟取用權限 | 唯讀讀取 Reminders、Notes、Photos、Mail 的資料庫（提醒事項的 `flagged` 與 EventKit 沒有的欄位、筆記、照片文字 metadata、信件） |
| 自動化：Reminders / Notes / Mail | Reminders `flagged` 寫入、Notes `get` 與寫入、Mail `trash` |

`tools.apple_apps.enabled` 時，validate 階段（`host/check.py`）呼叫各工具的 `*_permission_problems()`，任一項缺少就 `EnvironmentCheckFailed`，不啟動。理由同 GUI 權限：少了權限每次呼叫都會失敗，寧可啟動時就停。

- **ReminderKit**：同一步檢查 Reminders 用到的私有 ReminderKit class 與 selector 是否都還在（`reminderkit_problems()`），以及 Reminders 資料庫是否有讀取端需要的欄位。macOS 升級改掉任何一個，啟動時就停。
- **自動化授權**：`apple_events.py` 用 `AEDeterminePermissionToAutomateTarget` 查 Reminders、Notes、Mail，固定不跳授權視窗。被拒（-1743）、從未詢問（-1744）或其他非零結果都擋下啟動。
- **目標 app 沒在執行**：macOS 回 -600，無法判斷授權狀態。這種情況直接略過，不在啟動時開 app；缺少的授權會在第一次 JXA 呼叫時才出現。
- **授權對象**：TCC 以負責程序計。從 Terminal 啟動要給 Terminal；以 launchd 服務啟動要給 `.venv/bin/python` 解析後的真正 binary（見 [gui-computer-use.md](gui-computer-use.md)「權限與部署」）。

### 權限預熱

```bash
uv run permissions-warmup
```

對行事曆、提醒事項送出 EventKit 完整取用請求、對照片送出 PhotoKit 請求，再對 Reminders、Notes、Mail 跑一次唯讀 JXA 讓 macOS 跳出自動化授權，最後列出 validate 階段會擋的剩餘問題。完整磁碟取用權限沒有請求 API，只能手動到系統設定加入。它不建立、不更新、不刪除任何資料，也不寄信。

`uv run permissions-warmup --list` 只列出會觸發哪些 app。

授權是 macOS 對「執行此指令的 app」發放；從不同終端或其他 runner 啟動，macOS 可能會再次詢問。

### Runtime cache

- `cache/apple_notes`：Apple Notes 衍生快取，保存 `content_markdown` 與搜尋摘要
- `cache/vision`：vision 子代理共用的圖片快取；圖片內容、prompt、vision 模型指紋相同就直接回舊結果

## 各工具行為契約

### `calendar_tool`

actions：`catalog`、`search`、`conflicts`、`get`、`create`、`update`。

- `create` 必須指定 `calendar`；`update` 用 `event_uid`
- `start` / `end` 輸入本地時間 ISO 格式（例如 `2026-04-20T14:00`）；讀回以 app timezone 輸出並帶 offset（例如 `2026-04-20T14:00:00+08:00`）
- `conflicts` 檢查某個時段是否已有重疊事件，用嚴格重疊判斷，頭尾相接不算撞期；更新既有 event 時可帶 `exclude_event_uid`
- `catalog` 回傳 `writable`、`color`、`path`、`source`，讓 agent 知道哪個 calendar 可寫；`description` 一律為 null（EventKit 不提供）
- `calendar` / `calendars` 可用名稱或 `source/title` 路徑；同名 calendar（例如 iCloud 與 Google 都有「工作」）在 search 會一起比對，`create` 會報錯並列出可用路徑
- `uid` 是 EventKit `calendarItemIdentifier`
- search / conflicts 回傳週期事件的各個 occurrence（帶 `recurring`）；`get` 回 series master。`update` 改標題、備註、地點、URL 會套用到整個 series；改 start / end / all_day 會被拒絕，避免拿某一次 occurrence 的時間把整個 series 搬走
- EventKit 會把事件查詢靜默截斷在前 4 年。search 兩端都沒給時查以現在為中心的 4 年，只給一端時往另一邊補 4 年；明確給的區間超過 4 年時，切成不超過 4 年的連續視窗逐段查詢再合併（以 uid + 開始時間去重）
- Calendar.app 的虛擬日曆「已排程的提醒事項」與「Siri 建議」不在 EventKit 內，`catalog` 不會出現；提醒事項一律用 `reminders_tool`

### `reminders_tool`

actions：`catalog`、`search`、`get`、`create`、`update`、`complete`。

- 沒有 `list_id` 時可用 `list_name` 或 `list_path`（格式 `<帳號>/<清單>`，例如 `iCloud/提醒事項`）；不知道放哪個 list 時先 `catalog`
- `search` 可篩完成狀態、旗標、priority 範圍、到期區間；回傳 `limit`、`truncated`、`warning`；指定不存在的清單會報錯
- `due` / `due_start` / `due_end` 輸入本地時間 ISO 格式（例如 `2026-04-20T09:00`），帶 offset 的輸入（`+08:00`、`Z`）也會正確換算；讀回以 app timezone 帶 offset 輸出，與 Calendar 一致
- `id` / `reminder_id` 是 EventKit `calendarItemIdentifier`（裸 UUID）；輸入帶 `x-apple-reminder://` 前綴也接受
- 寫入 `due` 時同時寫一個時間等於 due 的絕對 alarm，Reminders 靠它發通知。改 `due` 只取代時間等於舊到期時間的那個絕對 alarm；相對 alarm、地點 alarm 與其他自訂時間的 alarm 都保留
- `due` 傳 `YYYY-MM-DD` 建成整天提醒：due 只有年月日、不加 alarm，讀回 `all_day: true`，`due` 以本地午夜的 ISO 字串表示
- EventKit 沒有 `flagged`：讀取與 `flagged` 篩選從 Reminders 資料庫（`~/Library/Group Containers/group.com.apple.reminders/Container_v1/Stores/Data-*.sqlite`，表 `ZREMCDREMINDER`，`ZIDENTIFIER` 對 `calendarItemIdentifier`、`ZFLAGGED`）唯讀讀取；寫入用一次 JXA `reminders.byId(...)`，約 1.2 秒
- create / update 先由 EventKit 存檔再寫 `flagged`。JXA 寫 `flagged` 失敗時仍回 `ok: true` 與已存檔的 reminder，另帶 `warning` 說明旗標未套用與原因，避免 agent 重試造成重複建立
- `early_reminder` 是 Reminders.app 的「提前提醒」，格式為正整數加單位 `m`、`h`、`d`、`w`、`mo`（例如 `30m`、`1d`）。提醒仍掛在 `due` 那天，只多一次提前通知；一筆提醒只保留一個，寫入時取代既有的
- `urgent` 是 Reminders.app 的「緊急」：到期時在使用者 iPhone 上像鬧鐘一樣響到關掉，必須有帶時間的 due。2026-11-13 實測由 lincy 主機寫入後，使用者的 iPhone 有響
- `recurrence` 可用 `daily`、`weekly`、`monthly`、`yearly`，`recurrence_interval` 預設 1。讀回只列第一條規則的頻率與間隔；在 Reminders.app 設的星期幾、結束日期等細節不會顯示，用工具重設 `recurrence` 會把它們換掉。週期提醒 `complete` 之後，同一個 id 前進到下一次（回傳 `completed: false` 與新的 due），另外產生一筆已完成的副本
- `tags` 整組取代既有標籤，不可含 `#` 或空白；`url` 必須帶 scheme；`location` 需要 `title`、`latitude`、`longitude`，可加 `radius_m`（預設 100）與 `trigger`（`arrive` / `leave`，預設 `arrive`）；`subtasks` 與 `images` 是追加，`images` 路徑必須在 `allowed_paths` 內，且存檔前確認檔案能解碼成圖片
- `clear` 只用於 update，可移除 `early_reminder`、`recurrence`、`location`、`url`、`tags`。同一次呼叫不可對同一欄位又設又清
- 防呆在存檔前完成：`early_reminder` 與 `recurrence` 需要 due、`urgent` 需要帶時間的 due（update 時以更新後的 due 判斷）、格式不符直接回 `Error:`
- 已設緊急的提醒不能改成整天：update 只傳整天的 `due` 會被拒絕，要同時傳 `urgent=false`
- 讀回的 row 只在有設定時才帶 `all_day`、`recurrence`、`location`、`early_reminders`、`urgent`、`tags`、`url`、`image_count`、`parent_id`、`subtask_ids`，避免 search 每筆都多出一串空欄位。子任務在 search 裡是獨立的提醒，帶 `parent_id`
- `early_reminder`、`urgent`、`tags`、`url`、`subtasks`、`images` 在 EventKit 存檔之後經 ReminderKit 寫入，寫完從資料庫讀回比對（`subtasks` 與 `images` 比對新增的數量）。寫入失敗、讀回失敗或讀回不符時仍回 `ok: true`，`warning` 列出可能沒套用的欄位，理由與 `flagged` 相同

### `notes_tool`

actions：`catalog`、`search`、`get`、`create`、`update`、`move`。

寫入：

- `create` 必須指定 `folder_id` 或 `folder_path`（來自 `catalog`，格式如 `iCloud/待讀`）
- `title` 是 Notes 真正的筆記名稱，`template_markdown` 管正文排版；同時使用時 tool 確保 `title` 成為第一個可見區塊。正文不要再用同樣文字寫 `# 主標題`，否則筆記名稱與正文大標會重複一份，正文建議從 `##` 開始
- `body` 轉成簡單 HTML，保留換行
- `template_markdown` 是受控 Markdown 子集，用來控制區塊順序，不做完整自由排版。支援 `#` / `##` / `###`、段落與空行、`**粗體**` / `*斜體*` / `` `inline code` ``、無序 / 編號清單、連結 `[文字](url)` 與裸 `https://...` URL、簡單表格 `|...|`、圖片 placeholder
- `variables` 與 `images` 的 key 可自由新增，模板寫 `{paper_title}`、`{image_cover}` 都可以。圖片 placeholder 支援 `{image_cover}` 與 `![封面](image_cover)` 兩種；`images.image_cover` 的值必須是可讀的本機圖片路徑
- 標題映射（`notes_template.py`）：`#` → `h1` 15.0pt bold、`##` → `h2` 13.5pt bold、`###` → `h3` 12pt bold；清單轉成純文字行，不轉成 HTML list
- Notes 寫回時可能把 `<a href>` 正規化成底線文字；保留完整 URL 最穩，不要假設自訂連結文字一定能點
- `move` 讓 agent 先暫存到某個 folder，之後再整理到正確分類

讀取：

- 讀取來源是 `~/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite`：entity 編號查 `Z_PRIMARYKEY`，store UUID 取 `Z_METADATA.Z_UUID`；純文字是 `ZICNOTEDATA.ZDATA` 的 gzip protobuf，欄位路徑 2 → 3 → 2（不含表格附件內的文字）
- `note_id` 格式 `x-coredata://<Z_UUID>/ICNote/p<Z_PK>`
- `get` 用一次 JXA `notes.byId(id).body()` 取完整 HTML，轉成 Markdown 回傳單一 `content_markdown` 並更新快取；遇到 `data:image/...` 內嵌圖片先走 vision 子代理，把圖片替換成文字摘要
- `search` 完全不呼叫 Notes.app，因為 Notes.app 偶爾會在單次 `body()` 卡住 8 到 85 秒。快取新鮮（`modified_stamp` 相符）時用快取的摘要，否則用資料庫純文字做摘要；結果帶 `summary_source`（`cache` / `plain_text` / `none`）。純文字摘要另存在快取的 `plain_summary`，不會讓完整內容的快取看起來是新的
- `search` 預設回摘要，不回 `body_html` 或全文；欄位包含 `summary`、`content_kind`、`has_images`、`source_url`、`content_chars`。支援 `offset` 分頁；`limit` 預設 5，最大受 `max_search_results` 限制
- `query` 比對標題、資料庫純文字，再比對新鮮快取的 Markdown 與摘要。純文字摘要以 `plain_summary_stamp` 判斷新鮮：與筆記目前的修改時間相符才拿來比對
- 本文沒下載或無法解碼、標題也不符的筆記無法判斷是否符合，計入 `body_unavailable_count`（帶 `query` 時才回傳）。只要有一則，`total_matches_exact` 就是 false，`warning` 也會說明。上鎖筆記和已有新鮮完整快取的筆記不計入
- 「最近刪除」資料夾與其中筆記一律排除；上鎖筆記回 `password_protected: true`、`content_kind: "locked_note"`，不讀內容
- 本文尚未同步（`ZDATA` 為 NULL，例如未下載的共享筆記）或無法解碼的筆記只影響自己：search 回 `content_kind: "unavailable_note"`、`summary_source: "none"`；缺少建立或修改時間的筆記回 `created_at` / `modified_at` 為 null，日期篩選不會命中、排序排在最後，也不使用快取；`get` 照常向 Notes.app 取 body
- `catalog` 回傳真實巢狀路徑與 `note_count`；存在 NoteStore.sqlite 之外的 IMAP 帳號（例如空的 `Google/Notes`）不會出現
- `search` 指定不存在的 folder 會報錯

範例（`title` 管筆記名稱，正文從 `##` 開始，模板順序就是區塊順序）：

```json
{
  "action": "create",
  "folder_path": "iCloud/待讀",
  "title": "多目標追蹤模型",
  "template_markdown": "來源：{url}\n\n## 原圖\n{image_cover}\n\n## 簡介\n{summary}\n\n## 重點\n- {point_1}\n- {point_2}",
  "variables": {
    "url": "https://x.com/...",
    "summary": "Roboflow 把多目標追蹤完整開源。",
    "point_1": "支援任意檢測器即插即用",
    "point_2": "CLI 一行命令可追蹤影片"
  },
  "images": {
    "image_cover": "/absolute/path/to/clip.png"
  }
}
```

### `photos_tool`

actions：`catalog`、`search`、`get_album`、`get_media`、`export`、`create_album`、`add_to_album`。

- id 是 PhotoKit `localIdentifier`（例如 `<UUID>/L0/001`）
- `search` 回傳 media item id，以及 `description`、`width`、`height`、`size`、`location`；`location` 是 `[緯度, 經度]`，沒有位置時為 null
- `get_album` 可用 `album_id`、`album_name`、`album_path`；`create_album` 可用 `parent_folder_id` 或 `parent_folder_path`
- `album_path` / `folder_path` 格式：`資料夾/子資料夾/相簿`，頂層相簿只有名稱；album 列另有 `path`、`parent_folder_id`、`parent_folder_name`
- 未帶 `sort_by` 時預設新到舊。日期排序在 PhotoKit fetch 內完成；`sort_by=filename_asc` 要載入所有符合的 asset，所以必須先縮小範圍
- 讀回的 `date` 以 app timezone 帶 offset 輸出
- `query` 比對標題、檔名、描述、關鍵字，不分大小寫，含非 ASCII 字母（`Été` 可找到 `été`）。兩邊都先轉 NFC 再比，Photos 存成分解形式（NFD）也找得到
- `search`、`get_media`、`export`、`add_to_album` 依 id 查 asset 的 PhotoKit fetch 包含 iCloud 共享相簿與 iTunes 同步的 asset（PhotoKit 預設只取個人圖庫）
- PhotoKit 已回傳但 Photos.sqlite 還沒有對應列的 asset（例如匯入或同步中），`title`、`filename`、`description`、`size` 回 null、`keywords` 回空陣列
- `export` 要帶 `media_ids`；`destination_dir` 必須落在 `allowed_paths` 內，未指定時匯出到 `photos_export_dir`。iCloud 最佳化儲存的原檔會下載
- `export` 寫出 asset 的每個內容 resource。原始檔：照片、RAW+JPEG 的另一半（AlternatePhoto）、原況照片的影片、影片、音訊。目前版本：編輯後的照片與原況影片（沒編輯就用原檔）、影片、音訊，不含 AlternatePhoto
- 同一 asset 的檔名都用第一個原始 resource 的檔名主體加各自副檔名，例如 `IMG_0001.HEIC` 與 `IMG_0001.MOV`。`export` 回傳 `failed: [{id, error}]`，單一 resource 寫入失敗只進 `failed`；全部失敗或 id 不存在會報錯

### `mail_tool`

actions：`catalog`、`search`、`get`、`export_attachment`、`trash`。

- 不提供 `account` 與 `mailbox_path`；Mail.app 已集中多帳號信件。`scope` 可用 `inbox`、`sent`、`drafts`、`trash`、`junk`、`outbox`、`all`，預設 `inbox`
- `search` 用 `scan_limit` 控制最多檢查幾封信，預設 300，上限 2000；檢查範圍是 scope 與日期區間內最新的 N 封，unread / flagged / 附件 / query 篩選在這個範圍內套用。`limit` 只控制回傳筆數
- `date_after` / `date_before` 以本地時間解析；`YYYY-MM-DD` 視為本地整天，避免 UTC 造成日期少抓或多抓
- `query` 預設只查寄件者與主旨；要查正文才設 `search_body=true`。此時正文沒下載到本機、標頭也不符的信會跳過，計入 `body_unavailable_count`；只要有一封，`matched_count_exact` 就是 false，`warning` 也會說明
- `search` 回傳 `message_ref`（格式 `mailmsg:<ROWID>`，輸入也接受裸數字 ROWID；ROWID 即 Envelope Index `messages.ROWID`，也等於 Mail AppleScript 的 message `id`）。`get`、`export_attachment`、`trash` 都用它，不讓 agent 自行拼 Mail.app 內部位置
- `attachment_ids` 是 IMAP part 編號（例如 `2`、`1.2`），與 Envelope Index `attachments` 表一致；未下載到本機的附件匯出時會報錯
- 轉寄附上的整封信（`message/rfc822` 且有檔名或 attachment disposition）算一個附件，匯出成 `.eml`，不拆開裡面的 part。沒有檔名的 inline `message/rfc822`（例如退信報告）依 IMAP 編號展開
- 正文優先用 `text/plain`；所有純文字 part 去掉空白後都是空的，就改用 HTML part 轉出的文字。正文未下載到本機時，`get` 的 `content` 為 null，`content_error` 說明需在 Mail.app 開啟該信
- inbox 未讀數以資料庫為準，可能和 Mail.app 的 `unreadCount` 不同
- `export_attachment` 的 `destination_dir` 必須落在 `allowed_paths` 內；未指定時匯出到 `mail_export_dir`
- `trash` 只接受 `message_ref` / `message_refs`，不接受 `query`；預設 `dry_run=true`。`dry_run=false` 單次最多 20 封，只移到垃圾桶，不做永久刪除
- `trash` 執行前比對每封信的 Message-ID，已在垃圾桶或找不到的信直接拒絕；`dry_run=true` 也會向 Mail.app 確認每封信可定位，並檢查垃圾桶信箱
- `trash` 找來源信箱與垃圾桶時，先用完整路徑（例如 `[Gmail]/Trash`）查，找不到再沿 `/` 逐層往下找；任一信箱找不到就回報問題，不移動任何信。兩種寫法都還沒在主機上對巢狀 IMAP 信箱驗證過

## 使用規則

- **先查分類，再寫入**：不要直接把文章存進 Notes 預設資料夾，或把會議建到預設 calendar。先 `catalog`，看有沒有 `待讀`、`工作`、`講座` 等分類，再指定 `folder_path` / `calendar` 寫入。
- **複合流程先拿資料再處理**：例如整理講座照片成文字是 `photos_tool` search → export → 對匯出的圖片跑 `read_image` → 寫進 `notes_tool`；建立會議前先 `calendar_tool(action="conflicts")`，`count=0` 才 `create`。
- **危險操作保守**：這些都是使用者真實資料，工具刻意不提供大量刪除。`mail_tool` 只提供 `trash`，先預覽、再把明確指定的信移到垃圾桶。要加刪除或大量搬移，必須另外設計保護機制。

## 實作細節

### 讀取為什麼不用 JXA

2026-10 在 macOS 26.7.1 實測，每個 Apple Event 約 1 秒。逐筆、逐欄位用 JXA 讀資料時，54 筆提醒的 search 超過 30 秒，Calendar 一週 search 13 到 29 秒，Photos 一週 search 與 Mail 掃 300 封都超過 90 秒。改成下列方式後，讀取都在 1 秒內：

| 工具 | 讀取 | 寫入 |
|------|------|------|
| `calendar_tool` | EventKit | EventKit |
| `reminders_tool` | EventKit；`flagged`、提前提醒、緊急、標籤、URL、子任務、圖片數讀 Reminders 資料庫 | EventKit；`flagged` 用一次 JXA `byId`；提前提醒、緊急、標籤、URL、子任務、圖片用私有 ReminderKit |
| `photos_tool` | PhotoKit；標題、描述、關鍵字、檔名讀 Photos.sqlite | PhotoKit `performChangesAndWait` |
| `notes_tool` | NoteStore.sqlite；完整 HTML 用一次 JXA `byId` | AppleScript，以 id 直接指定 note / folder |
| `mail_tool` | Envelope Index + `.emlx` | `trash` 用 JXA 直接指定單封信 |

規則：

- 不准用 `whose` 或逐筆掃描整個集合；JXA / AppleScript 只能以 id 直接指定單一物件
- 資料庫一律以 `file:...?mode=ro` 唯讀開啟；這些資料庫都是 WAL，唯讀連線看得到最新寫入
- Core Data 的 entity 編號在不同 macOS 版本、不同 store 檔會變，一律從 `Z_PRIMARYKEY` 查，不寫死
- 不提供退回 JXA 讀取的旁路或旗標；權限或 schema 不符就明確報錯

### EventKit

- 每個 entity type 一個 process-wide `EKEventStore`，每次使用前 `reset()`（約 2ms）。實測每次新建 store 在同一 process 內約 9 次查詢後 `calendarItemWithIdentifier_` 會回 None；長壽 store 又看不到其他 process 的修改，`refreshSourcesIfNecessary()` 也無效，只有 `reset()` 有效（`macos_apps/eventkit.py`）
- host 是單一 process，brain 與 worker 會從不同 thread 同時呼叫工具，所以 `open_store` 是 context manager：每個 entity type 一把 `RLock`，從 `reset()` 到最後一次 EventKit 存取或存檔都持有，避免另一個呼叫的 `reset()` 讓手上的物件失效；同一操作內巢狀呼叫不會 deadlock，也不會再 `reset()`
- Reminders fetch 是非同步 API，用 `threading.Event` 等，上限 `timeout_seconds`
- 不在工具內呼叫 requestAccess；授權交給 `permissions-warmup` 與 validate 階段

### ReminderKit（私有 API）

Reminders.app 的提前提醒、緊急、標籤、URL 欄位、圖片附件、子任務都不在公開的 EventKit 裡，AppleScript 字典也沒有。Reminders.app 自己透過私有的 `ReminderKit.framework` 寫這些欄位，`macos_apps/reminderkit.py` 用 pyobjc 呼叫同一組 class。以下都是 2026-11-13 在 macOS 26.7.1 的實測結果，不是 Apple 文件：

- 流程：`REMStore` 以 `x-apple-reminderkit://REMCDReminder/<id>` 取得提醒，`REMSaveRequest.updateReminder:` 拿到 change item，改完 `saveSynchronouslyWithError:`。`<id>` 就是 EventKit 的 `calendarItemIdentifier`（lincy 帳號的每一筆都與資料庫的 `ZCKIDENTIFIER` 相同）
- 提前提醒是 `REMDueDateDeltaAlert`，存在 `ZREMCDDUEDATEDELTAALERT`，與 EventKit 的 alarm 無關。在 Reminders.app 設的提前提醒，從 EventKit 讀只看得到到期時間那個絕對 alarm
- `REMDueDateDeltaInterval` 的 `count` 帶正負號，直接加到 due 上：提前要寫負數。寫正數時 Reminders.app 顯示「自訂／無」。工具只收正數，內部轉負
- 單位值：0 分、1 時、2 天、3 週、4 月
- `removeAllFetchedDueDateDeltaAlerts` 在一般 fetch 之後不會移除任何東西，還會讓新舊並存。既有的提前提醒要用資料庫讀到的 identifier 呼叫 `removeDueDateDeltaAlertsWithIdentifiers:`
- 緊急用 `urgentAlarmContext.setIsUrgentStateEnabledForCurrentUser:`。網路上的參考實作用的 `setPrefersUrgentPresentationStyleForDateAlarms:` 在 26.7.1 已經不存在
- ReminderKit 寫完之後再用 EventKit 存檔（例如改 due），這些欄位都保留
- 公開 API 的替代做法不可行：在提醒上加 `EKAlarm(relativeOffset:)`，Reminders.app 會把顯示時間改成「到期減提前量」（che-ical-mcp issue #433 的實測），等於把提醒掛回前幾天
- 資料庫讀取端：`ZREMCDOBJECT` 一張表放多種 entity，同名欄位會被 Core Data 加編號（26.7.1 上附件用 `ZREMINDER2` 指回提醒、標籤用 `ZREMINDER3`、標籤名稱在 `ZNAME1`）。查詢從 `PRAGMA table_info` 取所有 `ZREMINDER*`、`ZNAME*` 欄位再 `COALESCE`，不寫死編號。標籤名稱不從 `ZREMCDHASHTAGLABEL` 取，那張表在寫入後會晚一點才更新
- `Data-local.sqlite` 可能停在沒有緊急欄位的 schema，讀取端對這種 store 一律視為非緊急
- 風險：私有 API 沒有相容性保證。`reminderkit_problems()` 在 validate 階段逐一檢查用到的 class 與 selector，macOS 升級後缺任何一個就擋下啟動並列出名稱；修法是對照新版 framework 更新 `reminderkit.py`
- `flagged` 的寫入仍走 JXA，沒有搬到 ReminderKit

### 時間與路徑

- 所有日期時間輸入一律先在 Python 端用 app timezone 轉成帶 offset 的時間，再交給 EventKit / PhotoKit / JXA；輸出一律轉成 app timezone 帶 offset 的 ISO 字串
- 不透過年月日時分秒逐項組日期：那會依賴子行程的時區解釋，曾讓 Reminders due 在 UTC+8 下偏移 8 小時
- AppleScript 寫入的文字欄位不直接用 `system attribute` 傳內容，先寫成 UTF-8 暫存檔再讀回（`bridge.py`），避開 `osascript` 在非 ASCII 文字上的亂碼
- JXA / AppleScript 呼叫過慢或超時時，log 記下 `operation`、`elapsed` 與隱私安全的參數摘要
- `photos_tool(action="export")` 與 `mail_tool(action="export_attachment")` 先驗證 `destination_dir` 在 `allowed_paths` 內

## 測試範圍

自動化測試在 `tests/tools/test_macos_*.py`，至少涵蓋：

- 資料庫讀取：用只含真實欄位名稱的合成 sqlite（Reminders、NoteStore、Photos、Envelope Index）與合成 `.emlx`
- 權限缺少時的錯誤訊息與 validate 阻擋
- registry wiring：macOS 時註冊，非 macOS 不註冊
- action 參數驗證：缺必要參數時回 `Error: ...`
- export 路徑限制：不允許匯出到未授權路徑
- 時間：Mail 日期輸入轉成本地整天；Reminders 本地時間輸入轉成帶 app offset 的時間再交給 EventKit；讀回的 UTC 時間轉回 app local time
- Reminders 欄位（`test_macos_reminder_fields.py`）：整天 due、重複、位置、欄位防呆、ReminderKit 寫入失敗與讀回不符的 warning、合成 sqlite 的讀取端、`reminderkit_problems()`

真正讀寫 Calendar / Reminders / Notes / Photos / Mail 的整合測試不放進自動化測試，因為會碰到本機資料與系統權限。實機驗證在 lincy 主機以與正式程序相同的 TCC 負責程序執行；寫入只碰自己建立的 `[lincy-test]` 項目並在結束時刪除。從 ssh 直接跑的結果不準，因為 TCC 對 ssh 的授權與 Terminal 不同。
