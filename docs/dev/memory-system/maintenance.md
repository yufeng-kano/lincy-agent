# 每日維護與記憶檢索

## 每日維護

`MaintenanceScheduler`（`src/lincy/agent/maintenance.py`）每分鐘檢查一次：本地時間落在 `maintenance.daily_hour`（3）到 `latest_hour`（6）之間、今天還沒跑，就把 `MaintenanceSentinel` 放進 queue，之後每 `retry_interval_minutes`（10）再放一次。agent 取出 sentinel 時 queue 裡沒有其他 inbound 才執行；過了 `latest_hour` 當天就跳過。維護本身超過重試間隔時，執行期間會再放進一個 sentinel，所以取出時若 `completed_today()` 為真就直接丟棄，避免整套重跑；維護失敗不算完成，仍會重試。

`AgentCore._perform_maintenance()`（`src/lincy/agent/core.py`）依序執行，每步失敗只記 warning，不擋後面的步驟：

1. **現況檔快照**：`snapshot_stale_state_file()`（`src/lincy/memory/hooks.py`）依 `temp-memory.md` 最後寫入的本地日期，早於今天就整檔寫到 `memory/archive/temp-memory/<該日>.md`。必須排在第 2 步之前，否則 03:00 的改寫會混進前一天的快照
2. **清償現況檔狀態債**：`_settle_state_file_debt()`，有用戶回合沒寫 `temp-memory.md` 時跑一次 `[MEMORY SYNC - STATE REFRESH]` side-channel（見 [../memory-recall.md](../memory-recall.md)）
3. **curation**：`maintenance.curate.enabled` 且有 worker 時，全掃超標檔案補進佇列，再交給 worker 依 `memory-maintenance` skill 濃縮或拆檔（見 [../memory-curation.md](../memory-curation.md)）
4. **context refresh**：`_perform_context_refresh()` 壓縮對話（保留 `maintenance.context_refresh.preserve_turns` 輪）、重新解析 system prompt、重讀 boot files、開新 session
5. **memory 備份**：`maintenance.backup.enabled` 時呼叫 `MemoryBackupManager.backup()`（`src/lincy/memory/backup.py`），每次維護都打包一次，把 `memory/` 打包成 `backups/memory/memory_YYYYMMDD_HHMMSS.zip`，超過 `retention_minutes` 的刪掉
6. **session 清理**：`cleanup_sessions()`（`src/lincy/session/cleanup.py`），超過 `session_file_cleanup.retention_days` 刪 `session/brain/` 的整個 session 目錄與 `session/gui/` 的檔案；`requests.jsonl` 提早在 `debug_retention_days`（預設 `min(7, retention_days)`）刪除（見 [../session-debug-logs.md](../session-debug-logs.md)）

## `memory_search`（BM25）

`src/lincy/memory/bm25_search.py`，設定在 `tools.memory_search.bm25`。用途是定位記憶檔與規則；回想過去發生的事交給 recall 子代理。

- 語料：`memory/` 下所有 `.md`，排除 `index.md` 本身與 `exclude` 列出的路徑（結尾 `/` 為前綴比對）。boot 已載入的檔案（`temp-memory.md`、`persona.md`、`long-term.md`）與 `memory/archive/curation/` 列在 `exclude`，避免浪費片段額度或命中過期快照
- tokenize：jieba 斷詞；`date_normalization` 開啟時，`2月22日` 正規化成 `02-22`、`2026年2月22日` 成 `2026-02-22`
- 每個檔案額外併入上層 `index.md` 對它的描述 token，所以 nav index 的描述會影響召回
- 每次查詢重新讀檔建索引，取分數大於 0 的前 `top_k` 個檔案，每檔最多 `max_snippets_per_file` 段、每段前後 `snippet_lines` 行，總長截在 `max_response_chars`
