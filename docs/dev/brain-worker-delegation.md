# Brain 指令委派 worker

Brain 沒有 shell 工具，所有指令執行、瀏覽器與桌面 UI 工作都委派 `worker` 子代理。
實作在 `src/lincy/worker/`（`runner.py`、`tool_adapter.py`、`control.py`、`notes.py`），組裝在 `src/lincy/agent/build.py`。

## 一個 runner，兩個呼叫者

`agent/build.py` 在 `AgentCore` 建構之前建立 `WorkerRunner`，同一個實例給兩個呼叫者用：

- brain 的 async `worker` tool
- maintenance 的記憶檔案治理（`src/lincy/memory/curation/worker_dispatch.py`），在 maintenance 執行緒上同步呼叫 `WorkerRunner.run(...)`，不經 tool call、佇列或背景 thread，也不帶 `control`

因為共用 runner：

- fail-closed 記憶寫入規則、`tool_overrides`（未加 memory guard 的檔案工具）、`excluded_tools` 完全相同。維護派工同樣在 `prompt` 明確指派記憶維護，並用 `context_files` 帶入 `kernel/builtin-skills/memory-maintenance/references/rules.md`
- session debug log 掛點共用（見 [session-debug-logs.md](session-debug-logs.md)），以 `worker_label` 區分：一般派工是 `worker-N`，maintenance 是 `maintenance-curation`

## 非同步派工

背景執行共用 `src/lincy/tools/background_dispatch.py`：

- Dispatch 立即回傳 `[WORKER DISPATCHED] worker-N (...)`，背景 daemon thread 跑 `WorkerRunner.run`
- 完成後把 `format_worker_result` 的內容包成 `InboundMessage(channel="worker", sender="system")` 塞回 queue；brain 於後續 turn 收到 `[worker, from system]` 訊息再接續處理
- 併發上限 `agents.worker.task_max_concurrency`（`BoundedSemaphore`）；超過回傳 `[WORKER BUSY]`，不排隊
- `create_worker_tool()` 一定要傳 `queue`，沒有同步執行模式
- 結果標頭：`[WORKER SUCCESS|TRUNCATED|FAILED|CANCELLED]`；背景執行本身拋例外時為 `[WORKER ERROR]`

## 中途控制：`worker_cancel` / `worker_append`

- 每個背景任務執行期間在 `WorkerControlRegistry` 登記一個 `WorkerControl`（label、description、cancel `Event`、append 清單），結束時移除。結果送回後 label 就查不到，兩個工具都回 `Error: no running worker named ...`
- `worker_append(worker, message)`：放進 append 清單。runner 在每輪 tool result 補完、下一次模型呼叫之前 drain，合成一則 `[Update from dispatcher]` user message 接在最後（滿足 Anthropic 對 tool_use / tool_result 順序的要求）。worker prompt 規定更新與原任務單衝突時以更新為準
- `worker_cancel(worker)`：set cancel `Event`。runner 在每個 tool call 執行前檢查，命中就把該 call 與其後的 call 填入 `Not executed: cancelled by the dispatcher.`；每輪結束也檢查一次，避免多打一次模型。正在跑的 tool call 會跑完，佔用的 slot 要等它回來才釋放
- 取消後與 turn 上限一樣要求一次不呼叫工具的強制回報（見下方「截斷、取消與例外時的回報」），結果 `cancelled=True`、`success=False`
- `worker`、`worker_cancel`、`worker_append` 一律從 worker 自己的 registry 排除，防遞迴

Brain 端規則（brain prompt）：需求變更、使用者補資料、任務單漏東西時用 `worker_append`，不要重派做同樣事情的 worker；任務不再需要或方向錯了用 `worker_cancel`；收到 `CANCELLED` 結果時依回報決定是否重派。

## 記憶寫入政策

- 共用 registry 的 `write_file` / `edit_file` 是 guarded 版：`memory/` 路徑一律回 `Use memory_edit` 錯誤（`agent/tool_setup.py` 的 `_is_memory_path`）
- Worker 透過 `tool_overrides=build_worker_file_tools(...)` 拿到未加 memory guard 的檔案工具。原因：worker 是指定的記憶維護執行者，維護任務由 skill 的 `rules.md` 治理；保留 guard 會讓維護任務卡死
- Brain 的日常記憶修改仍必須走 `memory_edit`；brain prompt 明訂唯一例外是 memory-maintenance 委派
- Worker prompt 有 fail-closed 規則：任務單沒有明確指派記憶維護（附規則）時，`memory/` 視為唯讀，需要寫入就停下回報
- Shell 層的 memory 寫入（`>>`、`tee`、`sed -i`、`rm`、`mv`）對 brain 與 worker 都封鎖（`tools/security.py` 的 `build_memory_shell_write_patterns`）

## UI 顯示

- `WorkerRunner(ui_console=...)` 接主 console；worker 每個內部 tool call / result 以 `worker-N tool_name` 為名發成 UI event（`UiEventConsole.print_subagent_tool_call/result`），Web Agent 頁依前綴歸到子代理分頁
- 遵守 `ui.show_tool_use`；失敗與帶 warning 的 result 一律顯示
- UI 發送包在 try/except：顯示層故障不得中斷 worker

## Prompt cache

Worker 與 brain 共用 `src/lincy/context/cache_breakpoints.py`，但不走 `ContextBuilder`（無 boot files / reminder）：

- `agents.worker.cache.enabled/ttl` 經 `resolve_breakpoint_cache_ttl` 夾到 provider 上限（`BREAKPOINT_MAX_TTL`，目前皆為 `1h`）
- system message 掛 `cache_control`
- 每次 tool-loop request（compact 之後）呼叫 `advance_cache_breakpoint`，conversation-tier breakpoint 推到最新合格 message（任務那則 user message，或之後的 dispatcher update）
- primary 與所有 `llm_fallbacks` 的 provider 都在 `TOOL_RESULT_BREAKPOINT_PROVIDERS`（`anthropic`、`kano_proxy`）時，另在最新的 tool result 加一個 breakpoint，固定 5 分鐘 TTL。原因：下一輪幾秒後就讀，不必付 1 小時 TTL 的 2 倍寫入價；工具跑超過 5 分鐘時，前面的前綴仍從 conversation-tier 的 1 小時快取讀
- 歷史超過 `max_context_tokens` 被 compact 改寫的那次 request 不掛 tool result breakpoint（`WorkerRunner._request_messages` 比對 compact 前後）：前綴每輪都在變，寫入的快取讀不回來

## Per-agent `excluded_tools`

`agents.{name}.excluded_tools`（`cfgs/agent.yaml`）是通用欄位：

- Brain：`AgentCore` 把共用 registry 包成 `FilteredToolRegistry`（`src/lincy/tools/registry.py`）
  - `get_definitions()` 濾掉被排除的工具，模型看不到
  - `execute()` / `has_tool()` 對被排除的名稱當成 unknown tool，模型幻覺出工具名也執行不到
  - 是 live view：startup 之後才註冊的工具（`send_message`、`worker` 等）也看得到
- Worker：`WorkerRunner._build_filtered_registry` 從 raw registry 自行 clone，兩邊的排除清單互相獨立
- 啟動驗證：所有註冊跑完後呼叫 `validate_excluded_tools()`（`agent/tool_setup.py`），排除清單有未註冊的工具名就 `SystemExit`
  - 條件式註冊的工具（`_CONDITIONAL_TOOLS`：`gui_task`、`screenshot`、`screenshot_by_subagent`、`get_channel_history`、`discord_listen`）略過未註冊檢查；其他名稱維持 typo 保護
  - 不在共用 registry 的 agent 專屬工具由 `extra_tools_by_agent` 傳入（`build.py` 傳 `{"worker": worker_extra_tools}`），只對該 agent 視為已知；例如 worker 可排除 `worker_note`，brain 排除它會被擋

目前設定：brain 排除 `execute_shell`、`shell_task`、`gui_task`；worker 排除 `screenshot`、`shell_task`、`discord_listen`（保留 `execute_shell` 與 `gui_task`）。`shell_task` 因此對兩者都不可用。`discord_listen` 只給 brain，見 [discord-channels.md](discord-channels.md)。

`screenshot_by_subagent` 不在排除清單內：brain LLM chain 沒有 non-vision 模型時它不會註冊（`agent/tool_setup.py` 的 `adaptive_own_vision` 分支）。若在 brain chain 加入 non-vision fallback，需同步檢查排除項。

回滾：刪掉 `cfgs/agent.yaml` 中對應的 `excluded_tools` 條目即可，程式碼不需改動。

## GUI 升級鏈

Brain 不直接呼叫 `gui_task`，瀏覽器、登入、桌面 UI、視覺確認的工作一律派 worker：

```
brain --worker--> worker --gui_task (同步)--> GUIManager
```

- **互動分流**：凡涉及瀏覽器互動（填表、點擊網頁 UI、上傳檔案、登入態操作、確認渲染畫面），worker 直接呼叫 `gui_task`，不再先用 CLI 或 Chrome AppleScript 探測或注入 JS；僅無須互動的公開資料讀取／API 呼叫走 HTTP / CLI / 官方 API（被擋時升級 `gui_task`）。規則寫在 worker system prompt，同時禁用 agent-browser 等 headless browser CLI
- **能力範圍**：GUI agent 只有看（焦點視窗的 AX 樹 + 截圖）與真實鍵鼠，沒有 shell、不能存檔、讀不到 worker 的檔案。準備工作（上傳檔案放好、算好要填的值、能開的頁面先開好）與事後驗證歸 worker。架構見 [gui-computer-use.md](gui-computer-use.md)
- **intent 五欄**：目標、成功條件、要填的值（逐項）、已準備好的東西、禁止事項；不寫操作步驟。知道目標 app 時帶 `app`（英文名或 bundle id）
- **結果**：`[GUI SUCCESS]` / `[GUI FAILED]` / `[GUI BLOCKED]` / `[GUI PAUSED]`，標頭帶 `session: <id>`。`agents.gui_manager.max_steps` 是每次呼叫的步數上限，用完或重複動作無效時回 `PAUSED`，附 situation report
- **續跑**：`PAUSED` 或 `BLOCKED` 時預設帶同一個 `session_id` 再呼叫，intent 寫新指示；report 顯示方向錯誤（錯的 app、頁面或做法）才開新 session
- **attempt 語意**：同一 session 續跑不限次數；不帶 `session_id` 的呼叫開新 session，每個任務合計至多 2 個（含第一個）。總步數由 worker 的 turn 上限間接管住
- **跨 worker 接續**：worker 被截斷或取消時，強制回報 prompt 要求帶出未完成 GUI session 的 `session_id` 與狀態。brain 看到 `PAUSED` 的 GUI session 不當失敗處理，以原任務單加上「續跑 GUI session <id>」重新委派
- `gui_task` 同步執行，註冊在共用 registry；GUI 關閉時（`agent/build.py` 沒有建 `GUIManager`）不註冊，worker 也看不到
- **Slot 佔用**：`gui_task` 等待共用 `gui_lock` 最多 `agents.gui_manager.lock_wait_seconds` 秒（預設 300），逾時回 `[GUI BUSY]` 且不執行。等待期間該 worker 持續佔住一個 `task_max_concurrency` slot，brain 可能收到 `[WORKER BUSY]`

## Worker 共用筆記

Worker 有一份自由格式的共用筆記，每個任務開頭整份注入，任務結束可用 worker-only 工具 `worker_note` 補記。Brain 不讀也不維護它，任務單不需要重複筆記裡的操作經驗。見 [worker-notes.md](worker-notes.md)。

## 任務單規則（brain 端）

- `worker` 沒有本輪對話上下文，`prompt` 必須自包含：目標、完成條件、關鍵資訊原文
- 相關 `SKILL.md`（含它引用的參考檔）與需要的 `memory/` 檔案用 `context_files` 帶入
- 對外可見的提交（表單、寄信、下單）：關鍵欄位值逐項寫在 `prompt`，並要求 worker 只用任務單裡的值
- worker 回報缺資訊時補齊後重新委派，不可讓它猜

Worker 端（system prompt）對應 fail-closed：缺必要資訊時停下回報缺什麼，不猜、不編；回報寫出實際送出的值與未完成項目。

## 截斷、取消與例外時的回報

目的：讓 brain 能接續，不必從頭重派。實作在 `WorkerRunner.run`（`src/lincy/worker/runner.py`）。

- **Action log**（確定性，不經 LLM）：`WorkerResult.action_log` 由本次 tool loop 的 messages 產生，一個 tool call 一行 `N. tool(args) -> result`（args 截 200 字、result 截 300 字並壓成單行）。總長上限 4000 字，超過時保留最後幾筆並標示省略筆數。只在截斷、取消與例外時產生
- **強制回報**：撞到 `max_turns` 且仍有待執行 tool call 時，把這些 call 補上 `Not executed: worker turn limit reached.`（id/name 對齊，provider 才接受歷史）。截斷或取消後加一則 user 訊息（`_FORCED_REPORT_PROMPT` / `_CANCELLED_REPORT_PROMPT`）要求不呼叫工具，回報已完成事項、實際送出的值、未完成項、留下的檔案路徑與未完成 GUI session，再呼叫一次模型
  - 工具定義仍附上：Anthropic 不接受帶 tool_use/tool_result 歷史卻沒有 tools 的 request；prompt 禁止呼叫
  - 回覆文字非空就作為 result text（即使同時帶了 tool call，該 call 不執行），否則沿用最後一段 assistant 文字
  - 這次呼叫失敗只記 warning
  - token 計入 `tokens_used`，不增加 `turns_used`
- **對 brain 的呈現**：`format_worker_result` 在非 SUCCESS 時於 text / error 之後附 `[Action log]` 區塊；SUCCESS 不附，worker 自己的回報已足夠
