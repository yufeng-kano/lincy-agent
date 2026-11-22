# Web Dashboard（lincy/web + web_ui）

監控 dashboard：token 用量、成本、read cache rate、brain prompt 組成，加上本機的 agent 操作介面（`/chat` Agent 頁）。

## 架構

dashboard 跑在 `lincy` 程序裡，沒有獨立的服務。host 在 daemon thread 起一個 uvicorn，bind `app.server`（預設 `127.0.0.1:9002`），同一個 FastAPI app 掛 control router 與 web router。分層、web lifespan、control API 見 [host-runtime.md](host-runtime.md)。

```
Browser → uvicorn (app.server) → FastAPI
                             ├── /api/agent/*  control router（host/control_api.py）
                             ├── /api/*        dashboard REST（lincy/web/api.py）
                             ├── /ws           WebSocket 即時推送
                             └── /*            Vue dist/ 靜態檔 + SPA fallback
```

三條資料流：

- 監控：session JSONL append → watchfiles 偵測 → 增量讀取 → `MetricsCache` 更新 → `/ws` push → 前端 store 更新。
- Agent 活動：runtime UI event → `FanoutUiSink`（`agent/build.py`）→ `state/ui_events/events.jsonl` → `watch_ui_events` → `/ws agent_event`；歷史用 `GET /api/agent/events`。
- 送訊：Agent 頁 composer → `POST /api/agent/messages {content, channel}` → `AgentHandle.submit()` → agent queue。回應只有 202 `{"status": "accepted", "channel": ...}`，不回傳訊息物件；送出的內容要等 `inbound_message` 事件從活動流回來才會出現在畫面上。

## 後端（`src/lincy/web/`）

| 檔案 | 職責 |
|------|------|
| `settings.py` | `WebSettings.from_config(config)`：從已載入的 `AppConfig` 推出 sessions 目錄、ui_events 事件檔、`soft_max_prompt_tokens`、pricing 來源與 cache、`src/web_ui/dist`；不讀 yaml 或環境 |
| `state.py` | `WebState`：lifespan 與 router 共用（`MetricsCache`，就緒前為 `None`；WebSocket 連線與 broadcast） |
| `lifespan.py` | 背景載入 pricing、建 `MetricsCache`、啟動 watchers；失敗只 log，health 的 `web` 回 `unavailable` |
| `api.py` | dashboard REST、`/ws`、靜態檔 + SPA fallback |
| `pricing.py` | LiteLLM 價目表（本地 cache 24h，`state/model_pricing_cache.json`）與計價 |
| `session_reader.py` | 增量 JSONL 讀取（byte offset） |
| `cache.py` | in-memory metrics：sessions、turns、responses 聚合 |
| `watcher.py` | `watchfiles.awatch()` 監控 session 目錄與 ui_events 事件檔（macOS FSEvents，不是 polling） |
| `context_composition.py` | Context 頁的 prompt 組成分析 |

### API

| Method | Path | 說明 |
|--------|------|------|
| GET | `/api/dashboard?from=&to=` | 總覽：cost、turns、read cache rate（全部 client 與 `brain_read_cache_rate`）、daily 聚合（每日另含 brain 口徑） |
| GET | `/api/sessions?from=&to=&limit=&offset=` | Session 列表 |
| GET | `/api/sessions/{id}` | Session 細節：turns + per-request breakdown |
| GET | `/api/requests?from=&to=&limit=&offset=` | 跨 session 的 request log，最新優先，`limit` 上限 1000 |
| GET | `/api/live` | 當前 active session 的 brain token 位置，見「Live token 口徑」 |
| GET | `/api/context/composition` | 最新一筆 brain request 的 prompt 組成，見「Context 頁」 |
| WS | `/ws` | 推送 `session_created`、`session_updated`、`live_token_update`、`agent_event` |

- `MetricsCache` 還沒就緒時，除 `/api/context/composition` 外都回 503。
- Agent 頁用到的 control API 是 `channels`、`messages`、`events`、`turn/cancel`、`session/*`、`reload`，規格見 [host-runtime.md](host-runtime.md) 的「HTTP API」。

### 日期篩選語意

`from` / `to` 以 **turn 開始時間** 與 **response 時間戳** 判斷，不看 session `created_at`：

- 跨午夜仍在跑的 session 會出現在「今天」。
- `/api/requests` 依 response `ts` 過濾，最新優先。
- daily cost / token 依 response / turn 當日聚合。

### 實際服務的 provider

`/api/requests` 與 `/api/sessions/{id}` 的每筆 response 除了 `provider` / `model`（設定上的主 profile）外，另回：

- `served_provider` / `served_model`：真正回應的 failover candidate（來自 `responses.jsonl`，見 [session-debug-logs.md](session-debug-logs.md)）。
- `served_by_fallback`：`true` 走了 fallback、`false` 由主 profile 服務、`null` 代表**未知**（紀錄沒有 `served_candidate_index`，例如該 client 沒有 fallback chain）。`null` 時前端不顯示任何標記。

前端在 Requests 表與 session 展開列，於 `served_by_fallback === true` 時在 model 欄加一行 `-> provider:model` 的琥珀色註記。

### 計價

Anthropic 的 `prompt_tokens` 已包含 cache tokens（`llm/providers/anthropic_messages.py`）：

```
base_input = prompt_tokens - cache_read_tokens - cache_write_tokens
cost = base_input × input_rate + cache_read × cr_rate + cache_write × cw_rate + completion × output_rate
```

價目表沒有 cache 費率時，cache tokens 以 input 費率計。

每筆 response 依序取第一個有值的來源查價（`pricing.py` 的 `resolve_model_key`，由 `cache.py` 決定傳入哪組 provider/model）：

1. `response.served_upstream`：gateway 回報的上游 `provider/model`，例如 `claude-code/claude-opus-5-5`。Kano Proxy profile 的 `model` 是 group alias（例如 `brain-agent`），價目表查不到，只能靠這個欄位。
2. `served_provider` / `served_model`：實際回應的 failover candidate。
3. `provider` / `model`：設定上的主 profile。

- 上游名稱的比對規則照 Kano Proxy 的 `resolve_model_price`：去掉 provider 前綴與 `[1m]` 這類 bracket 後綴，依序試裸 id、逐段去掉 id 自身的路徑、加 `anthropic` / `openai` / `xai` / `gemini` / `vertex_ai` / `openrouter` 前綴。Gemini（含 `antigravity` 上游）另外試去掉 effort / thinking 後綴與 `-preview` 變體。`openrouter/` 上游只接受完全相同的 key。
- gateway 回報了上游、但價目表查不到時直接回 `None`，不退回主 profile：alias 本身沒有價格，退回去只會是猜測。
- 2026-09-29（Kano Proxy v4.11.0）以前的紀錄沒有 `served_upstream`，這些 kano-proxy 請求沒有 cost。
- 目的是讓 dashboard 的 cost 與 Kano Proxy `request_logs.cost` 同一口徑；2026-11-01～11-12 的實測兩邊在各上游模型上一致。
- plain `chat()`（compactor、web_fetch_summarizer、recall 等）的 usage 也記錄並計價，前提是 provider 有回報（見 [session-debug-logs.md](session-debug-logs.md)）。
- audio 與 vision 子代理的 client 沒有包 debug wrapper，不寫 `responses.jsonl`，dashboard 看不到它們的 cost。

`pricing.py` 的 `builtin_pricing_overrides()` 補 LiteLLM 沒有的 model（目前是 DeepSeek V4），LiteLLM 有同名 key 時以 LiteLLM 為準。DeepSeek V4 用官方原價，不用折扣價。這類條目帶 `pricing_source=local_override`、`pricing_source_url` 與 stale 狀態，前端在 Total Cost 與 request breakdown 顯示。

### 增量讀取

JSONL 是 append-only，每個檔案追蹤 `byte_offset`，只讀新行。

**部分行必須留給下一輪**：一筆 turn / response 記錄常超過 stdio buffer，會拆成多個 `write()` syscall。FSEvents 在兩次 syscall 之間觸發 reader 時，檔尾就是一行寫到一半的 JSON。

- offset 只推進到最後一個換行符，不能用 `fh.tell()`（它回報 buffered EOF）。
- 沒有 trailing `\n` 的尾段不解析、不推進 offset，等下次讀取補齊。若把半行當 malformed 跳過並推進 offset，該筆記錄會永久消失。

### Live token 口徑

`/api/live` 與 top bar 的 Token Bar 顯示 **brain 當前輪的 prompt token**，與 `AgentHandle.token_status()` 同一口徑（見 [token-only-context-policy.md](token-only-context-policy.md) 的「顯示口徑」）：

- 取最新 turn 的 brain responses 的 `max(prompt_tokens)`，直接讀 `responses.jsonl`，不等 `turns.jsonl`。`turns.jsonl` 只在 turn 結束才 append，以它為來源會讓 bar 整輪停在上一輪的數字。
- 取 max 而非最後一筆，與 `agent/token_telemetry.py` 的 `TurnTokenUsage` 一致：turn 內若發生 compaction，prompt 不保證單調遞增。
- `client_label != "brain"` 的 response 不計入：它們是獨立的 context，不佔 brain 的 context window。
- `hard_limit` 由**最後一筆 brain response** 的計價 key 的 `max_input_tokens` 解析（查不到時 200000）。不得用全部 response 的最後一筆，那可能是剛結束的 worker，會讓 bar 的天花板跳動。

### 其他口徑

- `read_cache_rate = cache_read_tokens / prompt_tokens`；`brain_read_cache_rate` 同一公式，只納入 `client_label == "brain"`，沒有 brain response 時為 `null`。
- turn 列的 prompt、cache read/write、`read_cache_rate` 取該 turn 連到的 response：`turns.jsonl` 的 cache 數字不含 plain `chat()` 子代理，混用會讓同一列口徑不一。沒連到任何 response 時才沿用 `turns.jsonl`。
- session 的 `peak_prompt_tokens` 只看 tool-calling 的 response 與 turn 摘要，不算 plain `chat()`：compactor 一次送整段對話，會把峰值灌高。
- provider 不支援 write cache 度量時，前端顯示「無法測量」。

## Agent 活動流

把 `lincy` 的 typed UI event（tool call/result、assistant text、inbound/outbound、warning/error 等）鏡射到 Web，讓 `/chat` 頁看 brain 主時間軸與各子代理分頁。

- `build_agent()` 建立 `FanoutUiSink((UiEventExportSink(store),))`，所有元件都吃這個 sink。export sink 永遠開啟，沒有 config gate。
- UI 事件型別與 sink protocol 在 `src/lincy/ui/`（`events.py`、`sink.py`）；`UiEventExportSink` / `UiEventStore` 在 `src/lincy/agent/ui_event_stream.py`。
- 事件檔 `agent_os_dir/state/ui_events/events.jsonl`。每次啟動 `BuiltAgent.start()` 第一步 `rotate_on_start()`：舊檔改名 `events.prev.jsonl`（覆蓋更舊的），`seq` 從 1 重新計數。所以 Web 只看得到當次執行的活動，resume 重播的歷史事件也會進本次的事件檔。`events.prev.jsonl` 只留給人工檢查。
- `UiEventExportSink.emit` 全程包 try/except：export 失敗只 warn 一次就靜默，不得影響 agent。`FanoutUiSink` 也逐個 sink 隔離例外。
- 單一字串欄位上限 16000 字元，超過截斷並附 `... [truncated]`。

### Wire schema

```json
{"id": "<uuid4 hex>", "seq": 42, "ts": "<ISO datetime with tz>", "type": "tool_call", "agent": "worker-3", "data": {"name": "execute_shell", "summary": "..."}}
```

`type` 與 `data` 欄位由 `ui_event_stream.py` 的 `_EVENT_SPECS` 對應 `src/lincy/ui/events.py` 的 dataclass（`timestamp` 改名為 `ts`）。**新增事件型別時要同步更新 `_EVENT_SPECS` 與前端 `AgentUiEventType`**。

`ctx_status` 的 `text` 由 `AgentCore` 在每個 brain turn 的 token 統計定案時發出，內容同 `get_token_status_text()`。

### 子代理歸屬規則

`agent` 欄位只在 `tool_call` / `tool_result` 上判定：

- `name` 符合 `^(worker-\d+)\s+(.+)$` → `agent` 取 group 1，`data.name` 去掉前綴。
- `name == "gui_task"` → `agent = "gui_task"`。
- 其餘事件一律 `agent = null`（brain 主軌）。

這是在還原 `UiEventConsole.print_subagent_tool_call` / `print_subagent_tool_result`（`f"{label} {tool_name}"`）與 `print_gui_step`（固定 `gui_task`）的命名摺疊慣例。**改動這幾處命名時必須同步改 `_SUBAGENT_NAME_RE`**，否則子代理分頁會失效。

## Agent 頁

`pages/ChatPage.vue`，路由 `/chat`，sidebar 名稱「Agent」。它是 agent 的操作介面與活動鏡像，不是獨立的聊天頻道：composer 只是把訊息「以某個 channel 的身分」丟進 agent queue，模型的可見回覆走那個 channel（例如選 `discord` 送出，回覆就送到 Discord）。本機單使用者介面，信任 loopback，不做登入、附件與 token streaming。

Header：

- 標題、狀態點、最新 `ctx_status` chip、Debug 開關（預設關）。
- 狀態點：最新的 `processing_*` 事件是 `processing_started` → Processing，否則 Ready；只有送出失敗才顯示 Error。
- 操作按鈕：New session、Compact、Clear、Reload、Cancel，分別打 `POST /api/agent/session/new`、`/session/compact`、`/session/clear`、`/reload`、`/turn/cancel`。Cancel 只在 Processing 時可按。成功後不做樂觀更新，等事件流回來。

時間軸：

- Tab bar：`Brain` + 每個子代理一個分頁（worker-N / gui_task），有未完成 tool call 時分頁點會 pulse。Composer 上方列出 live 子代理與正在跑的工具，點擊跳到該分頁。
- `inbound_message`（人類，靠右深色）與 `outbound_message`（agent，靠左淺色）渲染成聊天泡泡，顯示完整內容：Markdown → HTML，經 DOMPurify 消毒後 `v-html`（`components/agent/MarkdownContent.vue`）。泡泡上方顯示 channel badge、peer、時間，所有 channel 一視同仁。
- 其餘事件維持卡片列樣式、純文字：
  - `tool_call` 一列，可展開看完整摘要與配對到的 result；result 未到前顯示 pulse 點，`failed` 紅、`warning` 琥珀。
  - result 配對：同一 `(agent, name)` 依 seq FIFO。沒有對應 call 的 result 自成一列（`ui.show_tool_use` 關閉時只會送 failed/warning result）。
  - `tool_stream` 併入該軌目前開著的 tool_call，否則自成一列。
  - `assistant_text` 是 inner monologue 灰塊，長文折疊為 3 行。
  - `warning` / `error` 琥珀 / 紅色列；`interrupt_state` 只渲染非 idle 階段；`ctx_status` 只出現在 header chip。
  - `debug`、`processing_started` / `processing_finished`（turn 分隔線）、`resume_history` 只在 Debug 開啟時顯示。
- 捲動：距底部 80px 內才自動貼底，否則顯示「Jump to latest」；切分頁會重置。
- 空狀態且 WebSocket 斷線時提示 `lincy` 沒有在跑。

Composer：

- 送出 channel 清單來自 `GET /api/agent/channels`（`cli` 在前，不含 `system`）；請求失敗時至少提供 `["cli"]`。選擇存在 `localStorage` 的 `lincy.agent.send-channel`，缺值或不在清單內退回 `cli`。
- Enter 送出、Shift+Enter 換行。成功只清空輸入框，訊息要等 `inbound_message` 事件回來才出現。
- Agent 處理中仍可送出：進行中的 turn 會在下一個 tool call 前把它併入（見 [inbound-preempt.md](inbound-preempt.md)）。
- 失敗（409「Agent is still starting.」、400 channel 不合法或內容空白）顯示紅色錯誤橫幅，狀態點轉為 Error。

前端檔案：`stores/agentEvents.ts`（events 依 seq 排序、以 `id` 去重、上限 3000 筆，另輸出 `busy` 與配對、時間軸組裝的純函式）、`stores/chat.ts`（composer：channel 清單、選定 channel、送出狀態與錯誤）、`components/agent/AgentTimeline.vue`（渲染）。共用純函式放在 `stores/` 而不是 `src/lib/`，因為根目錄 `.gitignore` 的 `lib/` 規則會擋掉 `src/web_ui/src/lib/` 下的新檔。

## 前端（`src/web_ui/`）

Vue 3 + Vite + Bun + shadcn-vue + Tailwind CSS + Chart.js + Pinia。

| 路由 | 頁面 | 說明 |
|------|------|------|
| `/monitor` | MonitorDashboard | 總覽：summary cards + 圖表 + sessions 表格 |
| `/monitor/requests` | MonitorRequests | 跨 session request log（limit 500），按 session 分組 |
| `/monitor/context` | MonitorContext | brain 最新一輪 prompt 組成 |
| `/monitor/:id` | MonitorSession | 單一 session：turn timeline + expandable responses |
| `/chat` | ChatPage | Agent 頁 |
| `/settings` | SettingsPlaceholder | 預留 |

Overview、Requests、Context 之間用 `MonitorTabs.vue` 切換。

即時更新：`stores/websocket.ts` 是 singleton WebSocket，3 秒自動重連；`stores/live.ts` 收 `live_token_update`；`stores/dashboard.ts` 收到 `session_updated` / `session_created` 時 refresh；`stores/agentEvents.ts` 載入 `/api/agent/events`，收到 `agent_event` 時依 `seq` 插入。

### Context 頁

`/monitor/context` 視覺化 brain 最新一輪 prompt 的組成，用來檢查 prompt cache 前綴大小與各段落佔比。

- 後端 `context_composition.py` 是純函式，不 import FastAPI。`GET /api/context/composition` 透過 `run_in_threadpool` 呼叫。
- **不進快取、每次請求都重新 parse**：streaming 讀 `requests.jsonl` 找最新一筆 `client_label == "brain"` 的 request。`requests.jsonl` 含完整 message payload，可能 10MB+，不得存進 `cache.py` 或被 `watcher.py` 監控。之後若有新功能要讀 `requests.jsonl`，比照這個 on-demand 模式。
- 沒有 session 或沒有完成的 brain request 時回 `available: false`。
- Token 數是估計值：ASCII 固定 3.6 chars/token；CJK 比率從**該筆 request 自己的 response**（同 `request_id` 的 `prompt_tokens`）反推校準，clamp 在 `[0.5, 3.0]` tok/char。找不到對應 response 或反推值超出範圍時，退回固定 1.5 tok/char 並標記 `calibrated: false`。
- 校準基準必須是同一筆 request 的 response，不能用 turn 的 `max_prompt_tokens`：turn 記錄要等 turn 結束才落地，而且它是所有 round 的最大值，拿來分配這個 round 的 segment 會對不上。
- 因此 `reported_prompt_tokens` 是這一筆 request 的實際 prompt token。最新 request 的 response 還沒回來時（tool loop 進行中），改用上一筆已完成的 brain request，確保畫面永遠是已經真實發生過的一次消耗。頁面同時顯示該筆的 `request_ts`。
- **Segment 拆分對應 brain request 送給 LLM 的實際順序**：tool definitions → system prompt → `[Core Rules]` boot files → `read_startup_context` 工具結果 → `read_pinned_context` 工具結果 → 對話歷史 → 當前輪。讀的是 `requests.jsonl`（wire-level payload），不重新呼叫 `ContextBuilder.build()`。
  - system prompt、boot files、對話歷史由 `context/builder.py` 的 `ContextBuilder.build()` 組裝。
  - 每輪的動態注入區塊（`[Runtime Context]`、`[Timing Notice]`、`[Agent Notes]`、`[Recall]`、common ground 等）由 `agent/turn_overlay.py` 在 turn 開始時組好、存進該輪 user entry 的 metadata，再由 `build()` 接在該 entry 內容後面。舊輪的區塊原樣留在歷史；`_LATEST_TURN_MARKERS` 只掃最新一則 user message，所以舊輪區塊計入對話歷史。
  - **修改這兩邊任一處的組裝步驟或注入順序時，必須在同一個改動內同步更新 `context_composition.py` 的分類邏輯**。
- 前端：`components/dashboard/ContextDonut.vue`（手刻 SVG donut）+ `stores/contextComposition.ts`（抓取 / refresh，並輸出 `staticPrefixTokens`、`largestItem`、`cacheBreakpoints`、`segmentColor` 等純函式給頁面與 donut 共用）。
- 六色分類色盤 `CONTEXT_PALETTE`（`stores/contextComposition.ts`）依 prompt 順序對應 tool_definitions、system_prompt、boot_core_rules、boot_tool_files、pinned_context、conversation（history 與 current_turn 共用一色）。色盤已做 CVD 驗證，含 donut 首尾相鄰的 pair。其中三色在白底上對比度低於 3:1，**不能只靠色塊辨識**：in-slice 百分比標籤、legend 文字與 breakdown table 都要保留。in-slice 標籤文字顏色由 `ContextDonut.vue` 的 `labelColorFor` 依 relative luminance 決定黑或白。
- Files bars 與 breakdown table 的色塊都呼叫同一個 `segmentColor()`，顏色不會與 donut 分岔。
- Refresh 時機：mount、手動按鈕、`session_updated`。`session_updated` 走 trailing debounce 2 秒，加上最長等待 10 秒：tool loop 每個 round 都會觸發 `session_updated`，純 trailing debounce 會一直重新計時、整輪都不刷新；leading-edge 或 in-flight 時直接丟棄則會讓畫面停在第一次的快照。

### 視覺風格

- 背景白、卡片 `1px #E5E7EB` 邊框、主色 `#111827`、次色 `#6B7280`，數字一律 `tabular-nums`。
- **零漸層、零彩色背景**。彩色只用來表示狀態：綠點（連線、Ready、live）、琥珀 `#F59E0B` 與紅 `#EF4444`（token bar、warning / error、fallback 註記）。
- Context 頁的 donut / sequence bar / files bar 色塊是唯一受認可的例外：那是 segment 的 data encoding，不是 UI chrome，不得拿來用在其他頁面的裝飾或狀態色。

### Token Bar

`components/topbar/TokenBar.vue`，top bar 右上，只在有 active session 時顯示：

- 預設天花板是 soft limit；點擊切換成 hard limit（`max_input_tokens`），並在 soft limit 位置畫細線。
- 顏色依 soft limit 使用率：`≤70%` 灰、`70-85%` 黑、`85-100%` 琥珀、`>100%` 紅。
- Hover tooltip 顯示 current / soft / max 完整數字。

### 圖表

- **Daily Cost**：每日花費 bar chart。
- **Read Cache Rate**（`DailyCacheChart.vue`）：**Brain** 與 **Sub-agents / All clients** 兩條 series 分開畫。brain 的 prompt cache 走 Anthropic breakpoint；worker、compactor 等 sub-agent 各自獨立 context，背後常是另一個 upstream（例如 Gemini 的 implicit cache，每個任務開頭幾個 round 必然 0%、write 永遠 0）。混在一起時曲線上的 0% 幾乎全來自 sub-agent，看不出 brain 真正的命中率。所以按 `client_label` 分系列。
  - Today：per-request 粒度，x 軸是 0 到 24 小時的線性時間軸，夜間空檔呈現為空白。Brain 以折線連接，sub-agent 只畫點（相鄰兩點通常屬於不同 worker）。資料來自 `/api/requests`（limit 1000）。
  - 7D / 30D / Month：per-day 粒度，Brain 用 `daily_costs[].brain_read_cache_rate`，All clients 用 `daily_costs[].read_cache_rate`。
- Summary card「Brain Read Cache Rate」主數字是 brain 口徑，副標是全部 client 口徑。`write_cache` 與 `read_cache_rate` 分開顯示。

`TimeRangeSelector.vue` 提供 Today / 7D / 30D 與 Month（年份切換 + 月份網格，未來月份禁用）。

## 啟動與開發

dashboard 隨 `lincy` 一起起來（`uv run lincy start`，或 `uv run lincy service install` 交給 launchd），前端不用手動 build：validate 階段比對 `src/web_ui` 來源指紋，`dist` 不存在或過期就自動 `bun install --frozen-lockfile && bun run build`，失敗就不啟動。`lincy upgrade` 在 pull 後也跑同一套 build。細節見 [host-runtime.md](host-runtime.md) 的 validate 節。機器上要有 `bun` 與 `node`。

手動 `cd src/web_ui && bun run build` 時，PATH 也必須找得到 `node`：`vue-tsc` 的 shebang 是 `#!/usr/bin/env node`。`node` 不在 PATH 時 bun 會改用自己的 runtime 執行 `vue-tsc`，Volar 解析失效，表面上像「找不到所有 `.vue` 檔」（`TS2307`），其實檔案都在。

開發模式（HMR）：

```bash
uv run lincy start                 # 後端就是 lincy 本身，app.server 預設 :9002
cd src/web_ui && bun run dev       # :5173，proxy /api 與 /ws → :9002
```
