# Memory Recall：今日現況檔 + recall 子代理

brain 只知道載入 context 的東西，沒載入的記憶等於不存在。因此記憶分成兩半：

- `temp-memory.md` 是**今日現況檔**：整份改寫、固定四段、6000 字上限，只描述「現在」
- 過去的事交給 **recall 子代理**：Haiku 在私有工具迴圈裡 grep `memory/**/*.md`、每日現況快照與 `session/brain/*/transcript.jsonl`，回傳帶時間與來源的事實。每則用戶訊息先預抓一次附成 `[Recall]`，brain 也可以主動呼叫 `recall`

依據：原始 transcript 的 grep 檢索勝過整理式記憶（Raw-RAG、Is Grep All You Need、Anthropic 的 agent memory 文章）；實測數字見下方「實測」。

## 現況檔

```
# 今日現況

## 最後互動
## 今日時間線
## 未閉環
## 下一步
```

| 規則 | 落點 |
|------|------|
| 第一行 `# 今日現況`，四段順序固定，整檔 ≤ `tools.memory_edit.temp_memory_max_chars`（6000） | `src/lincy/memory/editor/service.py` `_validate_state_file()`：寫入後驗證，不合就整檔還原，回 `temp_memory_structure_invalid` / `temp_memory_too_large`。標題與段名取自 `STATE_FILE_TITLE` / `STATE_FILE_SECTIONS` |
| 整份改寫：只接受 `overwrite` / `replace_block` / `create_if_missing`，其他 operation 回 `temp_memory_operation_invalid` | service 端 `_check_state_file_operations()` 在套用前擋下；prompt 端 `kernel/agents/memory_editor/prompts/system.md`；planner 拿到全文 |
| 跨日後第一次改寫前，先把前一天的最後版本快照 | `_apply_one_request()` 在套用前呼叫 `snapshot_stale_state_file()`（見下方「每日快照」） |
| turn 內 rollback 還原完整內容 | `src/lincy/agent/turn_runtime.py` `_TurnMemorySnapshot` 對所有檔案存完整 bytes |
| brain 何時寫、寫什麼、不寫什麼 | `kernel/agents/brain/prompts/system.md`「每輪檢查」與「temp-memory.md 寫入規範」 |

### 狀態債

`AgentCore._turns_since_memory_sync` 是「沒有寫現況檔的**用戶**回合數」（`_track_state_file_debt()`）。`_classify_inbound_kind()` 把 `system` 頻道的 heartbeat / scheduled / task due，以及 `worker`、`shell_task` 頻道的子代理回報歸為內部回合，不計債。把內部回合算進去會逼出 `SCHEDULED silent`、`worker SUCCESS` 這類流水帳條目。

債在以下時點清償，都走 `_run_memory_sync_side_channel()`，提醒文是 `[MEMORY SYNC - STATE REFRESH]`（`turn_runtime._build_memory_sync_reminder()`）：

| 時機 | 位置 |
|------|------|
| soft limit 觸發 compaction 前 | `_maybe_run_pre_compaction_memory_sync()` |
| quiet hours 前的 pre-sleep sync | `_handle_pre_sleep_sync()` |
| 每日維護開頭 | `_perform_maintenance()` |
| 結束或重啟 | `graceful_exit()`（計數只在記憶體，不先清就會隨重啟消失） |
| 手動開新 session | `_perform_new_session()`，在清空對話前 |

只有 memory_edit 結果 JSON 為 `status: ok` 且 `applied` 含 `memory/agent/temp-memory.md` 才算清償（`_settle_state_file_debt()` 歸零）。被 service 退回並還原的改寫是 `status: failed` 的 JSON，不是 `Error` 字串，所以用 `is_failed_memory_edit_result()` 判定並重試一次。模型沒呼叫工具、只改了別的檔或丟例外，都把債留到下一個點，不靜默歸零。

### 每日快照

`src/lincy/memory/hooks.py` `snapshot_stale_state_file()` 讀檔案 mtime，最後寫入的本地日期早於今天，才把整檔寫到 `memory/archive/temp-memory/<該日>.md`（已存在則附加、內容相同則跳過），並重建該目錄 `index.md`。分區以最後寫入日為準，不是「昨天」。沒有 digest、不呼叫 LLM。

兩個觸發點：
- 每日維護開頭，在清償狀態債之前。否則 03:00 的改寫會混進前一天的分區
- brain 跨日後第一次改寫現況檔前（`memory/editor/service.py` 的 `_apply_one_request()`）。補上 00:00 到 03:00 之間改寫造成的空窗

## recall 子代理

| 元件 | 位置 | 說明 |
|------|------|------|
| `RecallAgent` | `src/lincy/tools/builtin/recall.py` | `recall(question, sender, channel, context_tail, exclude_paths, max_tool_calls, deadline_seconds, cancelled) -> str \| None`。request 寫 `Asked by: <sender> via <channel>`，第一人稱的問題指這個人。私有 `ToolRegistry` + 自己的 capped tool loop。達上限後多出的呼叫回「limit reached」，再送一次 finalization prompt 拿最終文字；超過 `deadline_seconds` 改送「Time budget reached」要模型直接作答（`RecallRun.timed_out`）；`cancelled` 被設定時，下一輪往返前直接結束。assistant 回合連同 `reasoning_content` / `reasoning_details` / `served_by` 一起重放。`NONE` 或空字串回 None；結果截到 `max_result_chars` |
| 私有工具 `grep` | 同上 | 不分大小寫 regex。`.md` 回 `path:line: text` 加前後文；`.jsonl` 逐行 parse `SessionEntry`，以 `render_transcript_entry()` 渲染成 `[YYYY-MM-DD (Ddd) HH:MM channel/sender role] 文字`，regex 只跑在渲染後的整行上，所以 pattern 可以同時限定日期、sender 與內文。長行以第一個命中為中心節錄到 300 字；`count_only` 回每檔命中數；總輸出 6000 字、最多 200 筆。`path_glob` 支援 `{a,b}` 大括號（最多 32 個展開）。結果順序：live 檔（`people/`、`agent/`）先、`archive/temp-memory/` 新到舊、其他 archive 新到舊、session 新到舊，截斷時先留現行事實 |
| 字面詞預篩 | `_grep_transcript()` | pattern 只是 `\|` 串接的字面詞時，先對原始 JSON 行做小寫子字串篩選，命中才 parse。條件與例外寫在程式註解；契約是渲染器只在原文外加時間戳、分隔符與固定標記（`render_transcript_entry()` docstring，有測試守著），所以預篩結果與全量解析相同 |
| 私有工具 `list_dir` / `read_file` | 同上 | `read_file` 對 `.jsonl` 逐條渲染帶行號，`limit=1` 回該筆完整內容（上限 12000 字），多筆時每筆截 1200 字 |
| 路徑守門 | `_allowed_relative()` / `_expand_glob()` | glob 必須以 `memory/` 或 `session/brain/` 開頭、不可含 `..`、resolve 後須在 agent_os_dir 內；`memory/` 下只讀 `.md`；session 下只讀 `transcript.jsonl` / `messages.jsonl`。debug dump、`events.jsonl`、`turns.jsonl`、`checkpoints/`、`state/` 一律不可見 |
| 搜尋範圍 | `_grep_transcript()` | 只搜渲染後的文字，**不含 metadata 與 JSON 欄位名**。否則 `turn_overlay` 裡的 `[Recall]` 會被下一次 recall 搜到，形成迴圈 |
| prompt | `kernel/agents/recall/prompts/system.md` | 英文指令、繁中輸出。第一輪直接 grep 記憶檔與當月 transcript，不先對全部 session 做 `count_only`；3-6 次呼叫內收手；答案最多 5 條，格式 `- [YYYY-MM-DD HH:MM][來源路徑] 事實`；衝突列「不確定」；沒有超出已載入檔案的內容就只回 `NONE` |
| 設定 | `cfgs/agent.yaml` `agents.recall` + `RecallAgentConfig`（`src/lincy/core/schema.py`） | `prefetch`、`prefetch_min_chars`（4）、`prefetch_max_tool_calls`（6）、`prefetch_deadline_seconds`（20）、`max_tool_calls`（12，主動呼叫用）、`max_result_chars`（1500）。LLM profile `cfgs/llm/kano-proxy/recall.yaml`（model `recall-agent`，effort medium），agent 設 30 秒 timeout、0 transient retry |
| 組裝 | `src/lincy/agent/build.py` + `tool_setup.py` | `agents.recall` enabled 且 prompt 存在才建；`session_debug_label="recall"`；同一個實例給 `AgentCore.recall_agent`（預抓）與 `recall` 工具 |
| Prompt cache | `agents.recall.cache`（`enabled: true`、`ttl: ephemeral`）+ `src/lincy/context/cache_breakpoints.py` | system message 掛 `cache_control`；每次 request 前 `advance_cache_breakpoint(include_tool_results=...)`：request 那則 user message 保留 breakpoint，最新的 grep 結果上再加一個並逐輪往後推，前文從快取讀。一次 recall 的幾輪相隔數秒，5 分鐘 TTL 足夠。provider 不在 `TOOL_RESULT_BREAKPOINT_PROVIDERS` 時只有 user message 有 breakpoint |

### 預抓與 `[Recall]`

`AgentCore.start_recall_prefetch()` 在 daemon thread 上開跑，回傳 `RecallPrefetch`（`src/lincy/agent/recall_prefetch.py`）；`AgentCore._add_turn_user_entry()` → `_prefetch_recall()` 等它的結果。

1. 只對 `user_message` 回合、`recall.prefetch` 開啟、訊息長度 ≥ `prefetch_min_chars` 才跑
2. Discord DM 在 debounce 期間就開跑：每收到一則訊息，或 buffer 內的訊息被編輯，`DiscordAdapter._restart_dm_recall()` 取消前一次，用 buffer 目前的全文重跑。離線期間漏接、由 `_backfill_missed_messages()` 補回的 DM 整批只跑一次。flush 時 handle 掛在 `InboundMessage.recall_prefetch` 上進 queue，回合只等還沒跑完的部分
3. 開跑後有別的回合先跑過（對話長度和 `RecallPrefetch.conversation_length` 不同）時結果作廢，由 `_prefetch_recall()` 在回合開始時重跑，因為那個回合可能改過記憶檔
4. 其他來源（cli、Gmail、Discord 被 tag 與啟動補抓）沒有 handle，由 `_prefetch_recall()` 在回合開始時開跑
5. 呼叫 `recall_agent.recall(...)`：`context_tail` 取開跑當下 `format_context_tail()` 的最近對話，`exclude_paths=self._loaded_context_paths()`，工具上限與 deadline 用 prefetch 版本。deadline 到了之後只准作答，所以預抓最長約 20 秒加最後一輪作答時間
6. 結果（含空字串）存進 `turn_metadata["recall_prefetch"]`：overflow retry 直接重用，不再搜一次。例外只記 warning，回合照常進行
7. `build_turn_overlay_metadata(recall=...)` 把 `[Recall]` 放在 `[Agent Notes]` 之後、common ground 之前。overlay 凍結在該回合的 user entry 上，符合 prompt cache 規則（見 [token-only-context-policy.md](token-only-context-policy.md)）

- handle 只在記憶體，queue 檔不寫。重啟後從磁碟載回的訊息、失敗後重排的 turn，都在回合開始時重跑一次
- preempt 併入進行中 turn 的訊息沒有 overlay，也就沒有 `[Recall]`，已經開跑的結果不使用；brain 需要時自己呼叫 `recall`

### `recall` 工具

`RECALL_DEFINITION` / `create_recall_tool()`：`question` 必須自包含（人、事、大約日期），子代理看不到對話。沒結果回 `No relevant memory found.`，失敗回 `Error: recall failed: ...`。brain prompt 的分工：`memory_search` 定位記憶檔與規則，`recall` 找「實際發生過什麼」。

## transcript.jsonl 與 debug dump 保留期

- `SessionManager.append_message()` 同時寫 `messages.jsonl` 與 `transcript.jsonl`；compaction 的 `rewrite_messages()` 只動前者。session rotate 重放保留歷史時 `transcript=False`。compaction 摘要不進 transcript
- overflow retry 會把同一則用戶訊息重新加進對話：`append_message()` 以 (channel, sender, message) 比對最近 16 筆 transcript，相同就不重寫。換 session 時清空比對清單
- `cleanup_sessions(..., debug_retention_days)`：`debug_retention_days` 不寫在 `cfgs/agent.yaml`，schema 預設 `min(7, retention_days)`。session 目錄未到 `retention_days` 但超過這個天數者，只刪 `requests.jsonl`（正式機曾累積到 16GB）；`responses.jsonl` 是 dashboard 用量圖的資料來源，留到 session 到期

## kano-proxy

group `lincy` 的 group model `recall-agent`，profile 走 `/g/lincy/anthropic`。targets 設定在 kano-proxy 端（2026-11 為 `claude-code/claude-haiku-5-5` → `ant-official/claude-haiku-5-5` → `antigravity/gemini-3.8-flash-low`）。

## 實測

2026-11-08，`ant-official/claude-haiku-5-5`，語料為正式機 memory/ 副本 + 三個 session 的 transcript，12 題已知答案、預抓模式（6 次工具呼叫上限）：

| effort | 命中 | 平均耗時 | 用滿 6 次的題數 |
|--------|------|----------|-----------------|
| medium（採用） | 11/12 | 10.6 秒（5 到 14 秒） | 7 |
| low | 10/12 | 9.0 秒 | 7 |

- 每次 LLM 往返約 2 秒，最後一輪產出答案約 4 到 5 秒；工具本身每次 0.1 秒以下。耗時幾乎全是往返次數，Haiku 多半一輪只發一個工具呼叫
- 漏的一題在 37KB 的日快照裡，常見字的命中超過 `max_matches`，答案被截掉；模型沒有照提示縮小 pattern
- archive 副本排在 live 檔前面時，6 題只中 4 題、1 題引用過期地址。這是 live 優先排序的原因
- 成本每題約 0.005 美元
- 2026-11-16 查正式 `request_logs`：沒有 breakpoint 時 recall 的 cache read / write 全是 0，一週 751 筆、1150 萬 prompt tokens、約 1.08 美元；一次 recall 各輪的 prompt 約 4K、14K、23K、27K tokens，重送的前文佔大部分。tool result breakpoint 每輪新增內容以 1.25 倍寫入，只跑一輪的 recall 最多貴 25%；同一週 186 次 recall 只有 2 次是單輪，平均每次 4.1 輪
- 2026-11-08 正式機第一次預抓花 22 秒：Haiku 4 輪 12.6 秒、grep 約 10 秒（第一輪對全部 session 做 `count_only` 3.3 秒、一輪浪費在當時不支援的大括號 glob、最後一輪寫 7 條答案 6.3 秒）。這是大括號 glob、字面詞預篩、prompt 限制第一輪與答案條數的原因

## 取捨與限制

- 每則用戶訊息多一次 Haiku 子代理呼叫，平均約 13 秒，`prefetch_deadline_seconds` 是上限。Discord DM 有 `dm_debounce_seconds` 可以重疊，其他來源整段疊在 brain 的回應時間上
- 連發訊息時每則都重跑，被取消的那次最多跑完手上那一輪
- 可調：`prefetch_max_tool_calls`（降到 4 約省 2 到 4 秒、漏題會增加）、`output_config.effort: low`（省約 1.5 秒、12 題少中 1 題）、關 `recall.prefetch` 退回純工具
- `[Recall]` 是子代理的搜尋結果，可信度中等；prompt 要求 brain 對關鍵事實先用 `recall` 或 `read_file` 確認
- grep 是 Python regex 掃檔。正式機（4 核 Skylake VM）全量掃 139 個 transcript（173 MB）字面詞預篩後約 2 秒，當月約 0.3 秒；本機快 5 倍。日期 glob 已覆蓋 `find` 的用途，不引入 ripgrep
