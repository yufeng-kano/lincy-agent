# Memory Curation：記憶檔案自動化重量管理

磁碟上的記憶永不刪除，但進 prompt 的重量由系統自動控制，不靠人工整理。本文件涵蓋檔案端的治理與對話端的 compaction。

## 設計原則

1. **零記憶損失**：改寫任何檔案前，原文必先成功寫入 `memory/archive/`。LLM 失敗時原檔不動，下次 maintenance 重試
2. **距離越遠、解析度越低**：今天的現況在場（`temp-memory.md`）、長期規則在場（`long-term.md`、pinned），其餘靠 recall 子代理從每日快照與 transcript 檢索（見 [memory-recall.md](memory-recall.md)）
3. **度量用字元數**：遵循 [token-only-context-policy.md](token-only-context-policy.md)，不做 tokenizer 預估。字元數對觸發治理已足夠（中文約 1–1.5 token/字）
4. **自動閉環**：超標 → 排入佇列 → 每日 maintenance 交給 worker 整理

## 元件

### 1. 字元預算警告（memory_edit 寫入端）

- `MemoryEditWarningsConfig`：`max_chars`（預設 10000）、per-pattern 覆蓋 `budgets`、`ignore` 清單
- `temp-memory.md` 在 ignore 內，它的長度由現況檔驗證 `tools.memory_edit.temp_memory_max_chars` 管（見 [memory-recall.md](memory-recall.md)）
- 掛點：`src/lincy/memory/editor/service.py` 的 `_check_file_warnings()`，每次寫入成功後量測
- 超標時回給模型的 `file_too_long` 警告明寫「已排入 curation，不要處理」。brain 不得在對話中自行派 worker 瘦身：那條路徑沒有快照保證，也會和 maintenance 雙重改寫同一檔案。`possible_duplicates` 警告不受影響

### 2. 超標佇列

- 超過預算時同時寫入 `state/memory-curation-queue.json`（`src/lincy/memory/curation/queue.py`）
- 條目 `{path, chars, budget, first_seen, last_seen}`，以 path 去重；重複命中只更新 `chars` / `last_seen`，`budget` 保留第一次記錄的值
- 純確定性邏輯，無 LLM

### 3. 定期全掃

佇列只在 `memory_edit` 寫入時填入，從未再被寫到的存量超標檔案永遠進不了佇列（實例：`long-term.md` 近兩倍預算卻從未被治理）。因此 maintenance 消化佇列前先用 `scan_over_budget_files()`（`scan.py`）全掃 `memory/`，套用同一套預算與 ignore 規則補入佇列。預算解析在 `budget.py`，寫入端與全掃共用。

### 4. 檔案整理（消化佇列）

由 `curate_queue_via_worker()`（`worker_dispatch.py`）驅動既有 `agents.worker`，`worker_label="maintenance-curation"`，附上 `kernel/builtin-skills/memory-maintenance/references/rules.md` 作為 context。不另設專屬 curator agent：同一檔案只能有一個改寫者，而且 worker 的按主題拆檔已足夠。

對佇列中每個檔案：

1. 原文快照到 `memory/archive/curation/<relpath>/<YYYY-MM-DD>.md`，`write_verified_snapshot()` 確認逐 byte 落地才進行下一步；同日已有不同內容的快照時拒絕覆寫
2. worker 改寫原檔：可原地濃縮（current-state + 濃縮歷史 + archive 指標），也可按主題拆檔（新檔需在同目錄 `index.md` 登錄）
3. 成功則移出佇列；失敗則原檔不動、留在佇列明日重試

**載入檔只准原地濃縮，不准拆分。** `context.boot_files`、`context.boot_files_as_tool` 與 `state/pinned_context.json` 裡的檔案每輪都進 prompt，規則被拆到未載入的分檔就等於消失。實例：2026-09-14 `long-term.md` 的約定被拆成六個分檔，其後十一個 session 中 brain 只讀過一次分檔，同型事件累計到第九次。`AgentCore._loaded_context_paths()` 提供這組路徑，命中時 worker prompt 只准原地濃縮（合併同主題條目、去掉案例敘述、保留所有生效規則與指標），不得建新檔、不得改 `index.md`。同一規則寫在 `memory-maintenance/references/rules.md`。

### 執行順序

`AgentCore._perform_maintenance()`：現況檔快照 → 清償狀態債 → 全掃 + 消化佇列 → `context_refresh` → backup → session file cleanup。治理排在 `context_refresh` 之前，讓 boot file reload 吃到整理結果。現況檔快照的規則見 [memory-recall.md](memory-recall.md)「每日快照」。

## 不變量

1. 改寫任何檔案前，原文必先成功寫入 archive
2. 治理流程永不修改或刪除 `memory/archive/` 下任何檔案
3. 現況檔快照只追加，不改寫既有快照
4. LLM 失敗的唯一後果是「今天沒瘦身」，絕不是「記憶消失」
5. 治理的每次 LLM 呼叫都落到 session debug log：curation 共用 brain 的 `WorkerRunner`，繼承它的 debug logging（見 [session-debug-logs.md](session-debug-logs.md)）

## 設定

```yaml
tools:
  memory_edit:
    temp_memory_max_chars: 6000   # 現況檔整檔上限，超過即拒絕並還原
    warnings:
      max_chars: 10000
      budgets: []                 # 選配 per-pattern 覆蓋：[{pattern, max_chars}]
      ignore: [temp-memory.md, index.md, archive/]

maintenance:
  curate:
    enabled: true
  session_file_cleanup:
    retention_days: 90
    # debug_retention_days 預設 min(7, retention_days)；只提前刪 requests.jsonl
```

## 對話 compaction

檔案端零損失，對話端也不該整段丟訊息。`ContextCompactor.compact()`（`src/lincy/agent/compaction.py`）分兩層：

| 順位 | 條件 | 行為 |
|------|------|------|
| 1 | `agents.compactor` 已啟用 | `CompactorAgent` 摘要式壓縮（保留教訓、約定、情感脈絡、待追事項） |
| 2 | 第 1 層失敗或未啟用 | `compact_local()`：直接丟掉舊訊息，作為最後保底 |

- 第 1 層保留最新 `preserve_turns` 輪不動，把更早的訊息轉成單一摘要訊息（`role=assistant`、metadata 標記 `rendered_static`）插在最前面。prompt 在 `src/lincy/workspace/templates/kernel/agents/compactor/prompts/system.md`，要求輸出語言與對話一致
- 第 1 層在 turn 關鍵路徑上（soft limit 觸發），但摘要失真的代價高於延遲，所以 `cfgs/llm/kano-proxy/compactor.yaml` 採深度 tier，慢的情況交給 `llm_fallbacks`
- 各層以 exception 判定失敗並逐層 fallback；結果的 `fallback` flag 標記「因上一層失敗才落到此層」。`compact_local()` 是純確定性操作，是保證 turn 不崩潰的最終防線
- 第 1 層用 `session_debug_label="compactor"`，落在 session debug log，可稽核
