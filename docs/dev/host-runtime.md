# Host Runtime：單一 `lincy` 程序的分層、啟動階段、控制 API 與升級流程

## 原則

- 一個程序、一個名字：`lincy`。只有一個 HTTP server，同時掛 control API 與 dashboard。
- 內部三層單向依賴：`host` → `agent` → `channels`。host 只透過 `AgentHandle` 碰 agent。
- 啟動分四個階段 `validate → build → run → web`。前兩階段失敗就 exit 非零，不留副作用（例外見 validate 節）。
- 升級手動觸發（CLI 或 API）：pull → sync → Web UI build → 子程序 `check` → 等 idle → `os.execv`。check 不過就 rollback 磁碟，繼續跑舊版。
- crash 重啟交給 launchd（LaunchAgent，`KeepAlive.SuccessfulExit=false`）。
- `cli` channel 名稱沿用：brain prompt 與持久化 session 檔都用這個字串。

## 分層

```
host      進入點、CLI、四個階段、HTTP server、control API、upgrade、launchd
  |  只透過 AgentHandle 往下
agent     AgentCore、turn loop、context、session、memory、tools、skills、LLM、build_agent
  |  只透過 InboundMessage / UiSink 往下
channels  console、gmail、discord、scheduler（src/lincy/agent/adapters/）
```

- `src/lincy/ui/` 是 agent 層的輸出 port（typed UI event 與 sink），agent 與 web 都用它。
- `src/lincy/web/` 是 dashboard 的 server side。它只讀檔案與 `UiEventStore`，不 import host。
- **Import 方向規則**：只有 `lincy/__main__.py` 與 `host/` 自己 import `lincy.host`；`lincy/ui/` 不 import `lincy.agent`；不得出現 `textual` / `prompt_toolkit`。由 `tests/test_import_direction.py` 守。

單一程序內的分層換不到 crash 隔離。隔離靠三個程序邊界：launchd（重啟）、`check` 子程序（用新程式碼驗證）、`git reset --hard`（磁碟 rollback）。

`host/` 各檔職責：

| 檔案 | 職責 |
|---|---|
| `cli.py` | argparse 進入點（console script `lincy`） |
| `stages.py` | `validate()` / `build()` / `run_start()` / `run_check()` |
| `runtime.py` | `HostRuntime`：server thread、signal、exit / execv |
| `app.py` | `create_app()`、`include_web()` |
| `control_api.py` | `/api/agent/*` router、`RuntimeInfo`、`install_error_handlers()` |
| `check.py` | 環境檢查、`enriched_path()`、`REQUIRED_BINARIES` |
| `web_ui.py` | Web UI build 與來源指紋 |
| `upgrade.py` / `upgrade_notice.py` | `UpgradeManager`；kernel 升級摘要暫存檔 |
| `service.py` | launchd plist 與 `launchctl` 包裝 |
| `errors.py` | `HostError` 與子類別 |
| `init.py` | `lincy init` |

## CLI

| 指令 | 做什麼 |
|---|---|
| `lincy start [--new \| --resume ID]` | 前景跑四個階段。預設接續最近一個 session |
| `lincy check` | 跑 validate（不探測 port、不載入 session）+ build 後退出。upgrade 用子程序跑它當 gate |
| `lincy init` | 初始化 workspace；已初始化時詢問是否套用待升級的 migration |
| `lincy status` | `GET /api/agent/health`，印出 state、pid、session、啟動時間、git sha、upgrade、web；升級失敗時另印 error |
| `lincy stop` | `POST /api/agent/shutdown`，graceful，exit 0 |
| `lincy upgrade` | `POST /api/agent/upgrade` 後輪詢 health 直到結束 |
| `lincy service install` | 寫 LaunchAgent plist 並 `launchctl bootstrap` |
| `lincy service uninstall` | `launchctl bootout` 並刪 plist |
| `lincy service start` | `launchctl kickstart -k` |
| `lincy service status` | `launchctl print` 的 `state` / `pid` |

- 使用者只從 `CHAT_AGENT_USER` 來（`.env` 優先，其次環境變數），缺就是 `ConfigInvalid`，exit 1。
- `--resume` 必須帶 session id。
- `status` / `stop` / `upgrade` 的連線位址讀 `cfgs/agent.yaml` 的 `app.server`（`0.0.0.0` 改連 `127.0.0.1`，`::` 改連 `[::1]`）。連不上時印 `Error: lincy is not running at ...`，exit 1。
- 只有 `start` / `check` 設定 logging；其他指令只印結果。沒有 subcommand 時 argparse 印 usage 並 exit 2。
- 人類日常使用：`uv run lincy <cmd>`。launchd 與 execv 直接用 `.venv/bin/python -m lincy start`，不經過 `uv run`（`uv run` 每次會先 sync）。

## 啟動階段

| 階段 | 做什麼 | 失敗 |
|---|---|---|
| `validate` | 設定、workspace、環境就緒 | exit 1 |
| `build` | 組出 agent，不寫檔、不連網、不開 thread | exit 1 |
| `run` | HTTP server 起來、agent 開始跑 | 之後是 runtime 錯誤 |
| `web` | dashboard 資料初始化 | 非致命，health 回報 |

`lincy check` = `validate` + `build`。build 沒有副作用，所以 check 可以把整個 agent 組一遍再丟掉。它驗的不只是 yaml，還有 import、tool 接線、prompt 檔存在與否。

check 跳過 port 探測，並固定 `new_session=True`。原因：upgrade 在線上程序仍在跑時執行 check，server 佔著 port，agent 也正在往最新 session 追加內容。代價是 check 不驗 resume 路徑，這部分由真正啟動時的 build 負責。

### validate

輸出 `ValidatedEnv`（config、agent_os_dir、user_id、display_name、resume_id、upgrade_message）。

1. `load_config()`：agent.yaml + agent.override.yaml 合併、pydantic 嚴格驗證（`extra="forbid"`，未知欄位直接報錯）。`ValidationError`、`yaml.YAMLError`、`FileNotFoundError` 與 `load_config` 用來回報設定錯誤的 `SystemExit` 一律轉成 `ConfigInvalid`。
2. `configure_runtime_timezone(config.app.timezone)`。
3. 解析 `CHAT_AGENT_USER`，缺 → `ConfigInvalid`。
4. workspace 未初始化 → `WorkspaceNotReady`（訊息帶 `Run: uv run lincy init`）。
5. kernel migration：`needs_upgrade()` 時 `upgrade_kernel()`，有升級摘要就寫進暫存檔（見「升級流程」），再讀出 `upgrade_message`。kernel 版本低於 migration baseline 時 raise `UnsupportedKernelVersion`，包成 `WorkspaceNotReady`，exit 1（見「Kernel migration」）。放在 validate 是因為 build 可能依賴 migration 帶進來的 prompt 檔；migration 是版本化、有 backup 的。
   - 開發機的 `cfgs/agent.yaml` 若 `agent_os_dir` 指向正式工作區（iCloud 同步目錄），`lincy check` 會把待套用的 migration 直接寫進正式資料。開發機跑 check 前，先用 `cfgs/agent.override.yaml` 把 `agent_os_dir` 指到別處。
6. `rebuild_personal_skills_index()`。
7. 使用者 selector 解析（失敗 → `WorkspaceNotReady`），並 `ensure_user_memory_file()`（使用者記憶檔不存在時建立）。
8. 環境檢查 `check_environment()`（`host/check.py`），任一失敗 → `EnvironmentCheckFailed`，依序：
   - `app.server` port 沒被佔用（`lincy check` 跳過）。
   - `REQUIRED_BINARIES`（`git`、`uv`、`bun`、`node`）在 `enriched_path()` 補齊後的 PATH 上。node 是 `vue-tsc` 的 shebang 需要；launchd 的 PATH 幾乎是空的。
   - Web UI 新鮮度（`host/web_ui.py`），見下方。
   - `agents.gui_manager.enabled` 時 `check_gui_permissions(state_dir)`（`gui/permissions.py`）檢查輔助使用與螢幕錄製權限，再檢查 `gui_manager.desktop.default_input_source` 是已啟用的輸入法。見下方。
   - `tools.apple_apps.enabled` 時檢查 EventKit、Photos、Notes、Mail 權限，訊息提示 `uv run permissions-warmup`。理由同 GUI：缺權限會讓每次呼叫在 runtime 失敗。
9. session 選擇：`--new` → `None`；`--resume ID` → 該 id；預設 → `list_recent(user_id, limit=1)`，沒有就等同 `--new`。只讀。`--resume` 的 id 是否存在由 build 的 `session_mgr.load()` 判定。

validate 只有這幾個寫入：kernel migration（含 `backups/` 備份）與升級摘要暫存檔、`rebuild_personal_skills_index()`、`ensure_user_memory_file()`、GUI 權限紀錄 `state/gui_permissions.json`、Web UI 重 build。

**Web UI 新鮮度**：`dist/index.html` 存在，且 `dist/.lincy-source-fingerprint` 等於 `src/web_ui` 目前來源的指紋（所有檔案相對路徑 + 內容做 sha256，略過 `node_modules/`、`dist/`、`.DS_Store`，含未 commit 的修改）。不符就跑 `bun install --frozen-lockfile` → `bun run build`，成功後寫入指紋；失敗時訊息帶 stderr 尾段與手動指令。

- 這是刻意的副作用：新 clone、手動 `git pull`、本機改前端後直接 `lincy start` 都會拿到對應的 `dist`。指紋相符時只花幾 ms。
- 指紋放在 `dist/` 內：vite build 開始時會清空 `dist/`，build 失敗或中斷就不會留下指紋，下次啟動會重 build。代價是手動 `bun run build` 也會清掉指紋，下一次啟動多 build 一次。
- 前端 build 壞掉時 lincy 起不來（launchd 會一直重試失敗）。這是早停的取捨：寧可不啟動，也不 serve 跟程式碼不一致的舊 `dist`。

**GUI 權限**：硬性早停，沒權限的 GUI agent 會全盲。launchd 下失敗訊息進 `logs/lincy.log`。

- 全部通過時把 `os.path.realpath(sys.executable)` 記到 `state/gui_permissions.json`。之後路徑變了（venv 重建、升級 Python）且缺權限時，訊息會提示要重新授權。
- TCC 以負責程序計：從 Terminal 跑 `lincy check` 看到的是 Terminal 的權限，正式以 launchd 服務為準。
- 鍵盤導覽與 Secure Input 不阻擋，只在 `lincy init` 提示。

### build

輸入 `BuildInputs`（由 host 從 `ValidatedEnv` 組出），輸出 `BuiltAgent`。`build_agent()`（`agent/build.py`）純粹建物件。操作者可修正的問題 raise `BuildError`，host 包成 `BuildFailed`、exit 1：

- `--resume ID` 找不到。
- brain / memory_editor / worker prompt 缺檔；`agents.memory_editor` 缺或未啟用。

「build 不寫檔」的實際邊界：

- 新 session 路徑不寫任何檔案。queue recover、ui_events 輪替、session 建立、shared_state cache 重建都延到 `BuiltAgent.start()`。
- 建構子仍會 `mkdir`（`SessionManager`、queue 的 `pending/` 與 `active/`、`MemoryBackupManager`、各 session store）。`SessionDebugStore` 的 `checkpoints/` 延到第一次寫 checkpoint / render cache 才建。
- resume 路徑也不寫檔：`session_mgr.load()` 只讀；dangling tool call 修補（`remove_dangling_tool_calls()`）只改記憶體，留在 build 是因為 render cache 匯入要對著修補後的歷史比對。`meta.json` 的 status 寫回與修補後歷史的寫回都在 `start()`。
- 建構子不連網：LLM client 只在呼叫時發 request；`DiscordAdapter` 在 `start()` 才連線。
- 守門測試：`tests/agent/build/test_build_side_effects.py`（`test_build_defers_writes_until_start`、`test_build_resume_reads_session_without_writing`）。

`BuiltAgent.start()` 的順序：

1. `ui_event_store.rotate_on_start()`：最先做，之後發出的事件才會落在本次執行的檔案。
2. `queue.recover()`。
3. shared_state cache 需要重建時 rebuild + `save()`。
4. 新 session → `session_mgr.create()`；resume → `mark_active()`，有修補時 `rewrite_messages()`，再印 `Resumed session ...` 與 `print_resume_history()`。

`BuiltAgent.run()` 先 `handle.mark_ready()`，再阻塞在 `core.run()`，回傳 `ExitReason.SHUTDOWN` 或 `RESTART`。`close()` 呼叫 `shell_task_manager.shutdown()`。

`tests/agent/build/` 撞到兩個預設排除：pytest 預設 `norecursedirs` 含 `build`，`.gitignore` 也忽略 `build/`。所以 `pyproject.toml` 自訂了 `norecursedirs`（預設值去掉 `build`），`.gitignore` 加了 `!tests/agent/build/`。

### run

`HostRuntime.run()`：

1. `RuntimeInfo(started_at, git_sha)`：`git_sha` 取 `git rev-parse --short HEAD`，失敗為 `unknown`。
2. `create_app()`：`install_error_handlers()` → control router → `web=True` 時 `include_web()`（web router、web lifespan、最後掛 static SPA，因為 SPA fallback 會吃掉所有沒匹配的路徑）。
   - `include_web()` 在函式內 import `lincy.web`，讓測試能只組 control app。這是 host 唯一的延遲 import：它只在啟動時跑一次，不會落在 upgrade 的 pull 之後。
3. uvicorn 在 daemon thread 跑，bind `app.server`。`log_config=None`，uvicorn logger 往 root 的 stderr handler 傳。
4. 等 server `started`，上限 5 秒。uvicorn bind 失敗時是結束 thread 而不是 raise，所以等待迴圈一看到 thread 死掉就 `HostError`（exit 1）。此時 health 的 `state` 是 `starting`。
5. `built.start()`，接著刪掉升級摘要暫存檔。
6. 註冊 SIGTERM / SIGINT → `handle.request_shutdown(graceful=True)`；結束後還原原本的 handler。
7. 主執行緒呼叫 `built.run()` 阻塞。
8. 結束後（`finally`）`built.close()`、通知 server 結束並 join 最多 5 秒：
   - `SHUTDOWN` → exit 0。
   - `RESTART` → flush stdout / stderr（`execv` 不會 flush Python 的 buffer），再 `os.execv(sys.executable, [sys.executable, "-m", "lincy", "start"])`。cwd 與 env 不變。

agent loop 在主執行緒，signal 才能直接進 queue。HTTP server 在 daemon thread，agent 結束它就跟著結束。

### web

`include_web()` 把 `web_lifespan` 設為 `app.router.lifespan_context`。`web_lifespan` 把初始化丟進背景 task 後立刻 yield，server 與 health 不必等 pricing 的網路請求。

- 背景 task 第一件事是啟動 ui_events watcher：watcher 從檔案當下的結尾開始讀，晚啟動就會漏掉 agent ready 後的事件。之後才載入 pricing、建 `MetricsCache`、在 thread 內 `refresh_all()`、啟動 session watcher。
- `app.state.web_status`（health 的 `web` 欄位）：初始化完成前 `loading`，成功 `ready`；任何例外只 log 並設為 `unavailable`，不影響 agent。理由：dashboard 是觀察者，pricing 來源是外網，離線時 agent 也要起得來。`create_app(web=False)`（只用於測試）時 health 回 `disabled`。
- cache 未就緒時，需要 `MetricsCache` 的 routes 回 503 `{"detail": "dashboard data is not available"}`。`/api/context/composition` 直接讀檔，不受影響。
- server 關閉時 lifespan 設 stop event，cancel 初始化 task 與 watchers。

## AgentHandle

`src/lincy/agent/handle.py` 定義 `AgentHandle` Protocol、`AgentState`（`starting` / `ready` / `busy` / `stopping`）、`ExitReason` 與例外類別。實作是 `agent/build.py` 的 `_Handle`，它把 `AgentCore`、`ConsoleAdapter`、`TurnCancelController`、`ShellTaskManager` 包起來，host 看不到這些型別。

例外與 HTTP 狀態碼：`AgentBusy` 409、`InvalidRequest` 400、`UnsupportedChannel` 400、`ShellSessionNotFound` 404。

- `submit(content, channel="cli")`：content strip 後為空 → `InvalidRequest`；channel 必須是已註冊 adapter 且不是 `system`（精確比對），否則 `UnsupportedChannel`。`cli` 走 `ConsoleAdapter.submit()`，其他 channel 直接 `enqueue(InboundMessage(...))`，`metadata={"source": "web_console"}`。
- `mark_ready()` 之前 `submit()` 對所有 channel raise `AgentBusy("Agent is still starting.")`。理由：HTTP server 先於 `start()` 起來，`queue.recover()` 還沒跑時 `put()` 的序號從 0 開始，會覆寫磁碟上既有的 pending 檔。`ConsoleAdapter.submit()` 自己也有同樣的檢查。
- turn 進行中仍接受訊息：直接進 queue，由進行中的 turn 在下一個 tool call 前併入（見 [inbound-preempt.md](inbound-preempt.md)）。
- `state()` 的優先序：`STOPPING` > `STARTING` > `BUSY` > `READY`。`request_shutdown()` / `request_restart()` 一呼叫就進 `STOPPING`。
- `cancel_turn()` 只呼叫 `TurnCancelController.request()`，不丟 sentinel。
- `request_new_session` / `compact` / `clear` / `reload` / `shutdown` / `restart` 都是對 queue 丟 sentinel，由 agent thread 在 turn 邊界處理（`agent/queue.py`）。new session、compact、clear、reload 類 sentinel 用 priority 0（與使用者訊息同級）；`RestartSentinel` 與 `MaintenanceSentinel` 用 priority 999；`ShutdownSentinel` 用 -1。
- `RestartSentinel` 被 pop 出來時，依 priority queue 的定義，當下沒有任何 ready 的 inbound，這就是 idle。`AgentCore.run()` 執行 `graceful_exit()` 後回傳 `RESTART`。pop 之後才進來的訊息已持久化在 `queue/pending`，新程序 `recover()` 會撿回來（`cli` channel 除外：queue 以 `discard_channels={"cli"}` 建立）。
- `ctx_status` UI 事件由 `AgentCore._finalize_turn_token_status()` 在 brain turn 的 token 統計定案時發出，內容是 `AgentCore.get_token_status_text()`，Web Agent 頁 header 的 chip 靠它更新。

## HTTP API

一個 FastAPI app，bind `app.server`（預設 `127.0.0.1:9002`）。

### Control（`host/control_api.py`，prefix `/api/agent`）

| Method | Path | 說明 | 回應 |
|---|---|---|---|
| GET | `/health` | 永遠可用 | `{state, pid, session_id, started_at, git_sha, upgrade, web}` |
| POST | `/shutdown` | graceful shutdown | 202 `{status: "shutting_down"}` |
| POST | `/upgrade` | 啟動升級，見「升級流程」 | 202 `{status: "started", from_sha}`；進行中 409 |
| GET | `/channels` | 可送出的 channel，`cli` 在前 | `{channels: [...]}` |
| POST | `/messages` | body `{content, channel?}` | 202 `{status: "accepted", channel}`；starting 409；channel 或內容錯 400 |
| POST | `/turn/cancel` | 請求中止目前 turn | 202 |
| POST | `/session/new` | archive + 新 session | 202 |
| POST | `/session/compact` | 手動 compact | 202 |
| POST | `/session/clear` | 清空對話 | 202 |
| POST | `/reload` | body `{target: "all" \| "system-prompt"}`，預設 `all` | 202 `{status: "accepted", target}`；target 不合法 422 |
| GET | `/events?limit=` | 當次執行的 UI event。`limit` 預設 500，範圍 1..2000 | `{events: [...]}` |
| GET | `/shell/sessions` | shell_task 互動 session 清單 | `{sessions: [...]}` |
| POST | `/shell/sessions/{id}/input` | body 恰好一個 `{text}` 或 `{key}`，key 見 `SHELL_KEYS` | 200 `{result}` |
| POST | `/shell/sessions/{id}/cancel` | | 200 `{result}` |

- `health.upgrade`：`{state, from_sha, error}`。`health.web`：`loading` / `ready` / `unavailable` / `disabled`。
- `install_error_handlers()` 把 `AgentError` 與 `HostError`（例如 `UpgradeInProgress` → 409）翻成 `{error: message}` 加該類別的 `status_code`。endpoint 內沒有 try/except。body / query 驗證錯誤是 FastAPI 預設的 422 `{detail: [...]}`。
- `request_*` 類 endpoint 回 202：動作排進 queue，等 turn 邊界執行。
- Shell handoff：`shell_task` 背景 PTY 需要使用者接手時，handoff 文字指向 `POST /api/agent/shell/sessions/<id>/input`。Web UI 沒有 shell 接手介面，只有 API。

### Web（`web/api.py`）

`/api/dashboard`、`/api/sessions`、`/api/sessions/{id}`、`/api/requests`、`/api/live`、`/api/context/composition`、`/ws`、`/assets` 與 SPA fallback。規格見 [web-dashboard.md](web-dashboard.md)。

SPA fallback 只回傳 resolve 後仍在 `static_dir` 內的檔案，其餘一律回 `index.html`。理由：路徑是 URL decode 後才進 route，`/%2e%2e/...` 可以跳出 `static_dir`。

## 升級流程

`host/upgrade.py` 的 `UpgradeManager`。CLI 與 Web 都打 `POST /api/agent/upgrade`。

狀態：`idle → fetching → pulling → syncing → building → checking → restart_pending`；失敗分支 `rolling_back → failed`；fetch 後沒有新 commit 則 `up_to_date`。

每個子程序用同一份 env：目前的 `os.environ`，`PATH` 換成 `enriched_path()`（launchd 給的 PATH 幾乎是空的，uv / bun / node 在使用者目錄）。

1. `start()` 在 lock 內執行：狀態不是 `idle` / `failed` / `up_to_date` → `UpgradeInProgress`（409）。`from_sha` 同步取 `git rev-parse HEAD`（202 回應要帶它），狀態設為 `fetching`，其餘步驟在 daemon thread 跑。
2. working tree 不乾淨（`git status --porcelain` 非空）→ `failed`。rollback 會 `reset --hard`，髒的 tree 不能碰。
3. branch 取 `git rev-parse --abbrev-ref HEAD`；detached → `failed`。`git fetch origin <branch>`；`origin/<branch> == from_sha` → `up_to_date`。
4. `git pull --ff-only`。
5. `uv sync`。
6. `build_web_ui()`：`bun install --frozen-lockfile` → `bun run build`，成功後寫入指紋，所以步驟 7 的 check 不會再 build。`--frozen-lockfile` 讓 `package.json` 與 `bun.lock` 不一致時直接失敗。
7. `<sys.executable> -m lincy check`。
8. check 通過：`handle.request_restart()`，狀態 `restart_pending`。agent idle 時回傳 `RESTART`，host `execv`。新程序的 `health.git_sha` 是新的、`upgrade.state` 是 `idle`。

失敗處理：

- 步驟 2 到 4 的任何例外 → `failed`，不 rollback：磁碟還沒動過。
- 步驟 5 到 7 的任何例外（含 exit 非零，以及找不到 `uv` / `bun` 時的 `FileNotFoundError`）→ rollback：狀態 `rolling_back`，`git reset --hard <from_sha>`、`uv sync`、`build_web_ui()`，最後 `failed`，error 帶失敗步驟的 stderr 尾段（最多 2000 字元）。rollback 自己某一步失敗時，error 附加 `rollback: ...` 一行，此時磁碟可能不一致，需要人工處理。
- thread 最外層再接一次例外。否則狀態會卡在進行中，之後每次升級請求都 409。

為什麼 check 失敗一定要 rollback 磁碟：不 rollback 的話，磁碟是沒驗過的新版、記憶體是舊版，任何原因讓 launchd 重啟都會起到沒驗過的程式碼。

pull 到 execv 之間程序繼續接訊息。這段時間若執行到還沒 import 過的模組，會讀到新版程式碼。窗口以秒計，所以 host 層本身不得有 lazy import。

kernel migration 在 check 的 validate 階段就已套用，早於新版通過驗證；rollback 只還原 repo，不還原 kernel。舊程式碼配新 kernel 與使用者手動降版是同一種情況，接受，但有一個已知後果：

- m0190（0.88.0）刪除 `agents/gui_worker/prompts/layout.md` 與 `system.md`。升級若在 m0190 套用後 rollback 到 0.88.0 之前的程式碼，舊版找不到這兩個檔，會靜默停用 `screenshot_by_subagent`，直到重新升級成功，或從 `backups/` 還原 kernel。

升級摘要：migration 的摘要（`format_startup_message()`）由 check 子程序產生，但它的 agent 隨即丟掉；execv 後的正式 start 看到 kernel 已是新版，`needs_upgrade()` 為 false。所以 validate 把摘要寫到 `state/pending_upgrade_notice.txt`（`host/upgrade_notice.py`），每次 validate 都從這個檔讀 `upgrade_message`，`HostRuntime.run()` 在 `built.start()` 之後刪掉它。摘要以 `[STARTUP after upgrade]` 開頭，由 `SchedulerAdapter` 排進 queue，所以只有 `heartbeat.enabled` 時才會送到 brain（見 [heartbeat.md](heartbeat.md)）。

`lincy upgrade` CLI：先 GET health 記下 `git_sha`，POST 後每秒 GET health。

- `git_sha` 與起始值不同 → 完成（execv 後的新程序），exit 0。
- `upgrade.state` 是 `up_to_date` → exit 0；`failed` → 印 error，exit 1。
- poll 期間的連線錯誤（execv 重啟中）忽略、繼續等。上限 15 分鐘，逾時 exit 1。

### Kernel migration

- migration 放在 `src/lincy/workspace/migrations/`，`ALL_MIGRATIONS` 依序註冊。kernel 版本記在 `kernel/info.yaml`，沒有這個檔視為 `0.0.0`。
- `BASELINE_VERSION`（目前 `0.87.1`）以前的 migration 已併掉。release 只升級版本不低於 baseline 的 workspace。
- 低於 baseline 時 `Migrator.get_pending_migrations()` raise `UnsupportedKernelVersion`：validate 包成 `WorkspaceNotReady`，exit 1；`lincy init` 印出錯誤後結束。這類 workspace 要先用 baseline 之前的 release 升級，或重新 init。
- `upgrade_kernel()` 套用前先把 `kernel/`、`memory/`、`personal-skills/` 複製到 `backups/v<舊版本>_<時間>/`。

## launchd

`host/service.py`。`lincy service install` 寫入 `~/Library/LaunchAgents/com.lincy.agent.plist`：

```
Label                 com.lincy.agent
ProgramArguments      <repo>/.venv/bin/python -m lincy start
WorkingDirectory      <repo>
RunAtLoad             true
KeepAlive             { SuccessfulExit = false }
ThrottleInterval      10
StandardOutPath       <repo>/logs/lincy.log
StandardErrorPath     <repo>/logs/lincy.log
EnvironmentVariables  { PATH = enriched_path() }
ProcessType           Interactive
```

- `<repo>` 是 `host/check.py` 的 `REPO_ROOT`（由 `__file__` 推出的絕對路徑）。
- 一定是 LaunchAgent（gui domain）：GUI computer use 的 AX 權限需要使用者 session。輔助使用與螢幕錄製權限要授給 `ProgramArguments` 裡的 Python 解析後的執行檔，部署細節見 [gui-computer-use.md](gui-computer-use.md)「權限與部署」。
- `SuccessfulExit=false`：`lincy stop` exit 0 不會被拉起來；crash（非零）會，間隔 10 秒。
- execv 不換 PID，launchd 不會察覺升級重啟。
- install 執行 `launchctl bootstrap gui/<uid> <plist>`；uninstall 執行 `launchctl bootout gui/<uid>/com.lincy.agent` 再刪檔。
- `.env` 由 lincy 自己讀（dotenv），plist 不放 secret。

## 錯誤處理與 logging

- `host/errors.py`：`HostError`（`status_code = 500`）與子類別：
  - `ConfigInvalid`：設定檔錯誤、缺 `CHAT_AGENT_USER`。
  - `WorkspaceNotReady`：workspace 未初始化、使用者 selector 解析失敗。
  - `EnvironmentCheckFailed`：port 被佔用、必要執行檔不在 PATH、Web UI 自動 build 失敗、GUI 或 Apple app 權限不足。
  - `BuildFailed`：包住 `BuildError`。
  - `UpgradeInProgress`：`status_code = 409`。
- `cli.main()` 只在最外層接一次 `HostError`，印 `Error: ...`，exit 1；經 HTTP 時由 `install_error_handlers` 依 `status_code` 回應。
- logging 走 stderr，格式 `%(asctime)s [%(name)s] %(levelname)s: %(message)s`。launchd 把 stdout 與 stderr 都導到 `logs/lincy.log`。
