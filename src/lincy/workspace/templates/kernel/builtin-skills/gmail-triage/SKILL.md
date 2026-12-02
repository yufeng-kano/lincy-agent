---
name: gmail-triage
description: "Gmail 新信批次整理（分類、加標籤、丟垃圾桶）與掌握新信待辦的固定流程。腳本取信並列成編號清單，worker 分類、執行與驗證，brain 只看清單與摘要、親讀重要信件。當整理收件匣、掃描學校或特定寄件人的新信、或需要一次改多封信標籤時使用。"
---

# Gmail 新信整理

## 用途

- 整理新信：每封都要有處理結果（丟垃圾桶、加標籤、封存或不動）。
- 掌握新信裡的事：作業截止、學校公告、帳單、實驗室通知，據此建提醒、主動告知、排待辦。這才是主要目的，整理收件匣是附帶工作。

## 分工

| 角色 | 做什麼 |
|------|--------|
| 腳本 | 取信、列編號清單、把編號對回 Message-ID、改標籤、驗證。寄件人、標題、日期這類原始資料只由腳本產生 |
| worker | 讀編號清單與內文摘錄，依分類規則寫 `decisions.tsv`，跑腳本，回報 |
| brain | 派工；看清單與摘要；對必讀範圍內的信親讀原文，再建提醒、告知、排待辦 |

**模型永遠不抄寫 Message-ID 或 Gmail id**。分類只寫編號，由 `build_plan.py` 對回。

## 個人規則放哪裡

本 skill 只放通用流程，隨系統升級覆寫，**不要修改本 skill**。帳號、標籤 ID、動作代碼、分類規則、哪些信要告知、收件匣保留規則，都寫在 `memory/agent/long-term-ops-mail.md`。新的分類規則也寫進那份記憶檔。

`build_plan.py` 直接從記憶檔讀動作代碼表，記憶檔裡要有一個 `gmail-actions` code block，一行一個代碼：

````
```gmail-actions
# code  add_labels  remove_labels
A       TRASH       -
B       Label_16    -
R       Label_14    Label_17
H       -           -
X       -           INBOX
```
````

- 欄位用空白分隔；多個標籤用逗號，不留空白；沒有就寫 `-`
- `TRASH` 單獨放在 add_labels 表示丟垃圾桶（可復原，不會永久刪除）
- add 與 remove 都是 `-` 的代碼是「不動」，沒把握的信只能用這種代碼

## brain：派工

1. job 資料夾：`/tmp/lincy_job_gmail_<MMDD_HHMM>`，每次新開，不重用。
2. `context_files`：本 `SKILL.md`、`memory/agent/long-term-ops-mail.md`，以及判斷重要性需要的記憶檔（例如課表、行程）。
3. 任務單寫明：
   - 腳本目錄的絕對路徑：`<agent_os_dir>/kernel/builtin-skills/gmail-triage/scripts`（路徑含空白，指令裡要加引號）
   - job 資料夾路徑
   - 上次整理的截止時間（上一次回報 `brief.txt` 第一行的 `fetched_at`）
   - 要不要另外處理舊信（見「舊信規則」）
4. `max_turns` 約 15。任務單禁止開瀏覽器、Mail.app、GUI。

## worker：步驟

以下 `$S` 代表腳本目錄、`$J` 代表 job 資料夾，執行時換成實際路徑並加引號。只能用 `uv run python`。

1. 取信：`uv run python "$S/fetch.py" "$J" --after "<截止時間>"`
   - 產生 `messages.tsv`（編號、ID、日期、寄件人、標題、標籤、內文摘錄）與 `brief.txt`
   - 篩選特定信件（例如只看學校信）用 `--query`，預設 `in:inbox`
   - `count=0`（沒有新信）就停在這裡，回報 `brief.txt` 第一行即可
2. 分類：讀 `messages.tsv`，依 `long-term-ops-mail.md` 的規則用 `write_file` 寫 `$J/decisions.tsv`，每封一行：

   ```
   no	action	important	unsure	reason
   1	A	0	0	促銷信
   2	S1	1	0	資料科學 HW3 12/09 截止
   3	H	0	1	不確定是不是實驗室要他回覆
   ```

   - 欄位用 tab 或空白分隔；`important`、`unsure` 只能是 0 或 1；reason 一句話
   - 每封都要有一行，只寫編號，不寫任何 ID
   - 沒把握就 `unsure=1` 並用「不動」代碼，不要為了整理而冒險封存或丟垃圾桶
   - `important=1`：可能需要使用者行動、有期限、或 `long-term-ops-mail.md` 列為要告知的信
3. 產生 plan：`uv run python "$S/build_plan.py" "$J" --actions "<agent_os_dir>/memory/agent/long-term-ops-mail.md"`
   - 編號缺漏、重複、不存在，或動作代碼不在表內，會列出全部問題並停下。修正 `decisions.tsv` 後重跑
4. 執行：`uv run python "$S/apply.py" "$J"`
5. 驗證：`uv run python "$S/verify.py" "$J"`
   - 最後一行有 `mismatches` 或 `notfound` 不為 0 → 重跑 apply 一次再 verify（apply 可重複執行）
   - 不要自己寫迴圈、改腳本或另寫腳本
6. 回報，依序包含：
   - `verify.py` 的最後一行，原樣貼上
   - `brief.txt` 全文，原樣貼上，不改寫、不刪減
   - `build_plan.py` 印出的 important 與 unsure 清單，原樣貼上
   - 一段 summary：這批信大致內容、重要的信為什麼重要、沒把握的信卡在哪裡

### 只分類模式

任務單寫「只分類、不執行」時，跑到步驟 3 為止，不執行 apply 與 verify，回報改附 `build_plan.py` 的完整輸出。

### 舊信規則

需要處理收件匣裡較舊的信（例如收到超過 24 小時的通知信封存）時，另開第二個 job 資料夾，用 `--query` 取信、不帶 `--after`，再走同樣的步驟 2 到 5。第二批的 `brief.txt` 不用貼回，只貼 verify 最後一行與處理摘要。

- query 一定要有時間上限，例如 `--query "in:inbox older_than:1d newer_than:3d"`。收件匣可能累積上萬封舊信，不設上限會超過 `--max` 而停下
- 記憶檔有寄件人條件時一併加進 query（例如 `from:(a.com OR b.com)`），減少每次重看的信

## brain：收到回報後

1. **驗收**：看 worker 貼回的 `verify.py` 最後一行。`mismatches=0 notfound=0` 就算完成；不為 0 才 `read_file` 讀 `$J/log.txt`。
2. **看清單**：讀完 `brief.txt` 清單與 summary。worker 漏標的重要信，常常可以從標題看出來。
3. **必讀範圍**：以下的信用 `mail_tool get` 親自讀原文，再決定建提醒、告知使用者或排待辦：
   - 學校、實驗室、金流、帳號安全、截止相關的信
   - worker 標成 important 或 unsure 的信
4. **其他信不讀內文**。清單與 summary 已經夠用；逐封讀信會讓這個流程省下的 context 全部回來。
5. 下次的截止時間用這次 `brief.txt` 第一行的 `fetched_at`。
6. `agent_task complete`。

## 執行注意事項

- 腳本以 8 條執行緒平行呼叫 `gws`，單一指令應在 180 秒內完成。信件超過 `--max`（預設 300）封時 `fetch.py` 會停下，改用較晚的 `--after` 分批。
- 首輪 apply 偶爾有 1 筆 401 authError（「Error while setting token in cache」）：多條執行緒同時寫 gws token 快取的競爭，不是授權失效。重跑 apply 一次即可，不用重新授權。
- `mail_tool` 讀的 Mail.app 收件匣有同步延遲，Gmail 端已處理的信可能還顯示在收件匣；以 `verify.py` 結果為準。
- 不永久刪除、不改標籤定義、不下載附件、不存信件全文。
- `fetch.py` 拒絕寫入已經有 `messages.tsv` 的 job 資料夾：`decisions.tsv` 的編號對應那份清單，重抓可能換號。要重抓就開新資料夾。
- `gws` 指令語法（腳本已封裝，除錯時參考）：
  - 列信：`gws gmail users messages list --params '{"userId":"me","q":"in:inbox after:<epoch>"}'`
  - 讀信：`gws gmail users messages get --params '{"userId":"me","id":"<gid>","format":"minimal"}'`
  - 改標籤：`gws gmail users messages modify --params '{"userId":"me","id":"<gid>"}' --json '{"addLabelIds":["Label_16"],"removeLabelIds":[]}'`
  - 丟垃圾桶：`gws gmail users messages trash --params '{"userId":"me","id":"<gid>"}'`
