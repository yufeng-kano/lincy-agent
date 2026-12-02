# 郵件流程改版：brain 掌握事情，worker 處理信件

讓 brain 用很少的 context 知道毓峰每封新信的基本資訊和其中的待辦事項，信件分類與整理交給 worker 和腳本。

**狀態**：進行中（實作完成，待影子試跑）

## 背景

### 現況

Gmail 整理由 personal skill `personal-skills/gmail-triage/SKILL.md` 定義，一天跑 5 次（t_0323、t_0328、t_0329、t_0330、t_0331），學校信另外掃 2 次（t_0326、t_0327）。流程：

1. brain 用 `mail_tool search` / `get` 讀每封信，自己分類
2. brain 用 `write_file` 寫 `/tmp/lincy_job_gmail_MMDD/plan.tsv`（一行一封信：`message_id`、`action`、`label`、`note`）
3. brain 先 `read_file` 讀 skill 的 `scripts/apply.py`、`scripts/verify.py`，再用 `write_file` 整份複製到 job 資料夾（兩支腳本用 `__file__` 找同資料夾的 plan.tsv）
4. worker 只跑 `apply.py` → `verify.py`
5. brain 讀 `log.txt` 驗收

### 問題

2026-11-18 到 12-01 的實測（session `turns.jsonl` / `transcript.jsonl`）：

- 7 個郵件任務約佔 brain context 每日成長的 21%（約 72k tokens/天），平均每輪約 21k 字元
- 組成：`mail_tool` 讀信約 31%、重讀 SKILL.md 約 10%、讀加寫 apply/verify 腳本約 14%、plan.tsv 與驗收佔其餘
- brain 手抄 Message-ID 會抄錯（2026-12-02 把 `010101…` 抄成 `010001…`）；2026-10-28 worker 回報的 Message-ID 也曾是編造的

### 這個流程真正的目的

整理收件匣只是附帶工作。brain 讀信是為了**知道毓峰有哪些事**：作業截止、學校公告、帳單、實驗室通知，並據此建提醒、主動告知、排待辦。改版以這個目的為主。

## 設計決策

### brain 看到所有信的基本資訊

- **選擇**：每次整理，brain 都收到整批新信的寄件人、標題、日期清單
- **原因**：brain 是唯一決定「什麼重要」的角色。worker 漏標時，brain 還能從標題發現；毓峰問「今天有沒有某某寄信來」時 brain 答得出來。每封約 100 字元，一批 20 封約 2k，成本低
- **替代方案**：brain 只收 worker 挑過的重點。worker 判斷錯就整封消失，brain 無從補救，不採用

### 基本資訊由腳本產生，不由 worker 轉述

- **選擇**：寄件人、標題、日期、Message-ID 由腳本直接從 Gmail API 取得並輸出
- **原因**：這些是原始資料，腳本取得不會錯。讓模型轉述會有抄錯、漏列、編造的風險（同 Message-ID 問題）
- **替代方案**：worker 一併整理成清單。多一層模型轉述，不採用

### 模型永遠不抄寫 Message-ID

- **選擇**：腳本把新信列成編號清單（1、2、3…），分類結果只寫「編號 → 動作」，由腳本把編號對回 Message-ID 產生 plan.tsv
- **原因**：從根本消除抄錯與編造 ID。brain 和 worker 都受益
- **替代方案**：在 skill 裡提醒「逐字對照」。12/02 的錯誤就是在已有提醒時發生，不採用

### worker 負責分類與摘要

- **選擇**：worker（neon model）讀編號清單與內文摘錄，依分類規則產生「編號 → 動作」，並寫一段 summary：這批信大致內容、哪些可能重要、哪些沒把握
- **原因**：讀信分類是郵件任務 context 的最大來源。worker 有獨立 context，用完即丟
- **替代方案**：brain 繼續自己分類。context 成本維持現狀，不採用
- **防護**：沒把握的信一律標 `H`（不動）並列入 summary；不會因誤封存讓毓峰漏掉期限

### 重要的信 brain 親自讀原文

- **選擇**：brain 看完清單與 summary 後，對重要的信用 `mail_tool get` 親自讀內文，再決定建提醒、告知毓峰或排待辦
- **必讀範圍**（寫進 skill）：學校、實驗室、金流、帳號安全、截止相關的信，以及 worker 標成重要或沒把握的信
- **原因**：建提醒、告訴毓峰是會影響他的動作，依據應該是原文，不是 worker 的摘要
- **限制**：其他信 brain 不讀內文；否則省下的 context 會回來

### 不另建共用記憶

- **選擇**：worker 需要的背景（分類規則、課程、實驗室、帳單）由 brain 派工時用 `context_files` 帶入現有記憶檔，worker 只讀不寫
- **原因**：brain 是唯一寫記憶的角色（brain system prompt 規定日常記憶由 brain 用 `memory_edit`）。共用記憶會有兩邊同時寫的衝突、內容重複、記憶治理（字元預算、curation、備份）要另外接
- **替代方案**：共用記憶檔。理由同上，不採用。worker 共用筆記（`worker-notes/notes.md`，見 [../worker-notes.md](../worker-notes.md)）只適合記「分類容易錯的地方」這類方法，規則禁止放個人資料

### 腳本不再複製

- **選擇**：所有腳本接收 job 資料夾路徑參數，worker 直接執行 skill 目錄裡的原檔
- **原因**：省掉 brain 每次讀、寫腳本的 context（約佔郵件任務 14%）

### skill 放置位置

- **選擇**：改為內建 skill `kernel/builtin-skills/gmail-triage/`（template 在 `src/lincy/workspace/templates/kernel/builtin-skills/gmail-triage/`），以 migration 部署
- **原因**：腳本與流程進 repo 版本控管、可測試，部署走正常升級，不需要直接改正式機的 workspace
- **拆分原則**：skill 只放通用流程與腳本。毓峰專屬內容（Gmail 帳號、標籤 ID、動作代碼對照、分類規則、哪些信要告知、收件匣保留規則）全部放 `memory/agent/long-term-ops-mail.md`，派工時用 `context_files` 帶入
- **限制**：內建 skill 隨 kernel 升級覆寫，Lincy 不能改。SKILL.md 要明寫「新的分類規則寫進 `long-term-ops-mail.md`，不要改 skill」
- **同名處理**：內建優先於 personal（見 [../skill-runtime-governance.md](../skill-runtime-governance.md)），同名時 personal 被跳過並記 warning，所以升級通知要請 Lincy 處理舊的 personal skill
- **替代方案**：維持 personal skill。repo 不含這些檔案，開發機也不能改正式 workspace，部署只能靠使用者或 Lincy 手動更新，不採用

## 檔案結構

| 檔案 | 職責 |
|------|------|
| `src/lincy/workspace/templates/kernel/builtin-skills/gmail-triage/SKILL.md`（新增） | 通用流程（見技術設計），不含個人規則 |
| `.../gmail-triage/scripts/fetch.py`（新增） | 取得上次截止後的新信，輸出編號清單與 `brief.txt` |
| `.../gmail-triage/scripts/build_plan.py`（新增） | 讀 worker 的分類結果與記憶檔的動作代碼表，對回 Message-ID 與 Gmail id，寫 plan.tsv |
| `.../gmail-triage/scripts/apply.py`（新增） | 由現行 personal 版改寫：讀參數指定的 job 資料夾；標籤從 plan.tsv 的 `add_labels` / `remove_labels` 欄讀，不寫死 |
| `.../gmail-triage/scripts/verify.py`（新增） | 同上 |
| `.../gmail-triage/scripts/gmail_common.py`（新增） | 四支腳本共用：呼叫 `gws`、讀寫 TSV、404 判定 |
| `src/lincy/workspace/templates/kernel/builtin-skills/index.md` | 加入 gmail-triage |
| `src/lincy/workspace/migrations/m0193_builtin_gmail_triage.py`（新增） | 部署內建 skill；`summary` 通知 Lincy 搬移個人規則、處理舊 personal skill |
| `src/lincy/workspace/migrations/__init__.py` | 註冊 migration |

## 技術設計

### 資料流

1. **brain 派 worker**：任務單寫 job 資料夾路徑與上次截止時間；`context_files` 帶 `SKILL.md`、`memory/agent/long-term-ops-mail.md`，以及判斷重要性需要的記憶檔（如 `memory/people/yufeng/schedule.md`）
2. **worker 跑 `fetch.py <job_dir> --after <時間>`**：用 `gws` 取信，寫 `messages.tsv`（編號、Message-ID、Gmail id、寄件人、標題、日期、內文前幾百字）
3. **worker 分類**：讀 `messages.tsv`，寫 `decisions.tsv`（編號、動作、是否重要、是否沒把握、一句理由）。只寫編號，不寫 ID
4. **worker 跑 `build_plan.py <job_dir> --actions <long-term-ops-mail.md>`**：對回 Message-ID 寫 `plan.tsv`；編號不存在、重複或缺漏、代碼不在表內，就報錯停下
5. **worker 跑 `apply.py <job_dir>` → `verify.py <job_dir>`**：有 mismatch / notfound 重跑 apply 一次再 verify（沿用現行規則）
6. **worker 回報**：包含
   - `verify.py` 最後一行（`total=N ... mismatches=0 notfound=0`）
   - 全部信件的寄件人、標題、日期清單：**由腳本產生**（例如 `fetch.py` 另寫 `brief.txt`），worker 原樣貼上，不改寫
   - summary：這批大致內容、重要的信（編號 + 理由）、沒把握的信
7. **brain**：看清單與 summary，對必讀範圍內的信用 `mail_tool get` 讀原文，再建提醒、告知毓峰、排待辦；最後 `agent_task complete`

### 動作代碼

沿用現行 SKILL.md 的 A / B / C / D / F / G / S1 / S2 / S3 / E / R / H / X 定義與 2026-11-22、12-01 的收件匣規則，不在本任務變更。

### 驗收

- brain 不再讀 `log.txt` 全文，改以 worker 回報中 `verify.py` 的最後一行為準；`mismatches` 或 `notfound` 不為 0 才去讀 log
- 使用者已同意放寬現行「brain 親讀 log.txt」規則。理由：worker 貼回的是腳本輸出原文

## 實作細節

規劃沒寫到、實作時決定的部分：

- **動作代碼表**：`build_plan.py --actions <long-term-ops-mail.md>` 直接讀記憶檔裡的 `gmail-actions` code block（一行 `code add_labels remove_labels`，`-` 表示無，`TRASH` 單獨放 add 表示丟垃圾桶）。代碼表不經模型轉抄，腳本也不寫死任何標籤
- **plan.tsv 欄位**：`no`、`message_id`、`gmail_id`、`action`、`add_labels`、`remove_labels`、`note`。apply / verify 直接用 `fetch.py` 取得的 Gmail id，不再用 `rfc822msgid:` 反查
- **verify 規則**：add_labels 全部存在、remove_labels 全部不存在即 ok；不再另外檢查 INBOX 是否保留（保留與否由代碼表的 remove 欄表達）
- **沒把握**：`unsure=1` 的信只能用 add / remove 皆空的代碼，`build_plan.py` 強制檢查；不綁定 `H` 這個個人代碼
- **舊信規則**（例如通知信 24 小時後封存）：另開 job 資料夾，`fetch.py --query "in:inbox older_than:1d newer_than:3d"`、不帶 `--after`。query 必須有時間上限：2026-12-02 實測收件匣 `older_than:1d` 約 1.1 萬封，加 `newer_than:3d` 後 23 封
- **只分類模式**：任務單寫「只分類、不執行」時 worker 跑到 `build_plan.py` 為止，供步驟 4 影子試跑使用
- **`fetch.py` 拒絕重用 job 資料夾**：`decisions.tsv` 的編號對應那份 `messages.tsv`，重抓可能換號
- **`__pycache__`**：腳本設 `sys.dont_write_bytecode`，避免在 iCloud 同步的 kernel 目錄留下快取；migration 複製時也略過
- **舊 personal skill 先保留**：與步驟 3 原寫法不同。升級後現有任務仍跑舊流程、要用舊腳本，所以 migration summary 請 Lincy 等任務切換後再移除。同名期間 personal 版被跳過並記 warning，舊流程直接 `read_file` 它的 `SKILL.md`
- **沒有新信**：`fetch.py` 回 `count=0` 時 worker 直接回報，不跑後續腳本
- **過渡期**：migration summary 要求現有郵件任務照舊流程跑，新 skill 只在使用者要求試跑時以只分類模式使用
- migration：`m0193_builtin_gmail_triage.py`，kernel 版本 0.89.0

## 步驟

1. **寫腳本**：在 template 目錄寫 `fetch.py`、`build_plan.py`，並由現行 personal 版（`<agent_os_dir>/personal-skills/gmail-triage/scripts/`，唯讀參考）改寫 `apply.py`、`verify.py`。用 `gws` 唯讀指令（`messages list` / `get`）在本機測 `fetch.py`
2. **寫 SKILL.md**：照「資料流」寫流程；寫明 brain 必讀範圍、「其他信不讀內文」、「新規則寫進 `long-term-ops-mail.md`」；更新 `builtin-skills/index.md`
3. **寫 migration**：只部署內建 skill，不動 `memory/` 與 `personal-skills/`。後續整理交給 Lincy，透過升級通知告知：
   - migration 的 `summary` 會在升級後以 `[STARTUP after upgrade]` 送進 brain（見 [../host-runtime.md](../host-runtime.md) 的升級摘要；需 `heartbeat.enabled`）
   - `summary` 寫明三件事，由 Lincy 自行處理：(1) 把 `personal-skills/gmail-triage/SKILL.md` 裡的個人規則（動作代碼與標籤 ID 對照、2026-11-22 不移出收件匣、2026-12-01 通知類 24 小時後封存與自行判斷、E3 截止建提醒規則）整理進 `memory/agent/long-term-ops-mail.md`；(2) 確認搬完後移除或封存舊的 personal skill，否則同名時會被跳過並記 warning；(3) 以後新規則寫進記憶檔，不改 skill
   - 通用的執行注意事項（gws 語法、401 token 快取競爭、180 秒逾時）由開發者直接寫進內建 SKILL.md
   - 開發機測試前先覆寫 `agent_os_dir`，見記憶「lincy check migrates the live workspace」：開發機預設指向正式 iCloud 目錄
4. **影子試跑**：上線前幾天，worker 分類結果只寫 `decisions.tsv` 不執行，brain 仍照舊流程分類；比對兩邊的動作與「重要」判斷，一致率夠高再切換
5. **調整任務**：7 個郵件任務（t_0323、t_0326 到 t_0331）的描述改為走新流程；學校信掃描（t_0326、t_0327）可併入同一流程，只差篩選條件。任務資料屬正式 workspace，由 Lincy 在對話中更新

## 驗證

- 本機：`fetch.py` 對真實信箱唯讀執行，`messages.tsv` 筆數與 Gmail 一致；`build_plan.py` 對故意缺漏、重複、不存在的編號會報錯
- 影子試跑：比對 worker 與 brain 的動作一致率，以及 brain 必讀範圍內的信 worker 是否都有標出
- 上線後一週：從 `session/brain/*/turns.jsonl` 統計郵件任務每輪 `max_prompt_tokens` 增量，對照現況約 21k 字元/輪；`verify.py` 的 `notfound` 應為 0

## 完成條件

- [x] 內建 skill 與 migration 完成，`uv run pytest` 通過
- [x] `fetch.py`、`build_plan.py` 完成，`apply.py`、`verify.py` 接收 job 資料夾參數
- [x] SKILL.md 改寫完成，不再有複製腳本與 brain 逐封分類的步驟
- [ ] 影子試跑完成，使用者確認一致率可接受
- [ ] 郵件任務切換到新流程
- [ ] 上線一週後郵件任務的 context 增量明顯下降，且沒有漏告知的重要信
