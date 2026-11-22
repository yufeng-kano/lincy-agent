# Agent Task System + Note System

## Agent Task System

結構化的 agent 待辦，結合 todo list 與日曆排程：

1. 追蹤持續性任務，不靠 memory 自由文字猜
2. 到期時自動喚醒處理（`[TASK DUE]`）
3. Heartbeat 時看到完整 pending 清單，可提前備料

### 與其他喚醒機制的分工

| 系統 | 定位 |
|------|------|
| `schedule_action` | 一次性鬧鐘（「3pm 叫我」）：wake-up 本身就是目的。見 [heartbeat.md](heartbeat.md) |
| `agent_task` | 持續任務（「每週一三五查信」）：有事要做，wake-up 只是手段 |
| heartbeat | 自主喚醒；處理時附上 pending task 清單 |

### Task 欄位

實作在 `src/lincy/agent/task_store.py`（`Task` dataclass），存於 `state/tasks.json`（`{"tasks": [...], "next_id": N}`），每次 mutation 以 `save_json` 原子寫回。

非顯而易見的欄位：

- `id`：自動產生，格式 `t_NNNN`
- `title`：高層意圖，不是具體指令（「查火車時刻表」，不是「查 08:00-10:00 台北到新竹的班次存到 temp-memory」）。細節由 agent 依當下脈絡決定
- `status`：`pending` / `completed`；recurring task complete 後重設為 `pending`
- `due`：下次到期時間（local time）；`null` = 無期限
- `source_app` / `source_id` / `source_label`：從 Calendar / Reminders / Notes / Photos 衍生的 follow-up 應帶上來源，heartbeat 看清單時才知道它從哪個外部 item 長出來

### Recurrence 格式

| 格式 | 說明 | 範例 |
|------|------|------|
| `daily@HH:MM` | 每天 | `daily@06:00` |
| `weekdays@HH:MM` | 週一到五 | `weekdays@09:00` |
| `weekly:D[,D...]@HH:MM` | 指定星期幾（ISO：1=Mon…7=Sun） | `weekly:1,3,5@09:00` |
| `monthly:D@HH:MM` | 每月指定日 | `monthly:1@10:00` |
| `every:Nh` / `every:Nm` | 固定間隔，從完成時間算起 | `every:2h` |

- `create` 有 recurrence 但沒給 `due` 時，第一次 `due` 由 recurrence 從現在算出
- Complete recurring task：從完成時間算下一個 `due`，`status` 維持 `pending`，重排 wake-up
- 一次性 task complete 後 `status=completed`，不再排程

`complete` 只代表 agent 自己的工作完成（已送提醒、已查資料），不代表使用者目標已閉環。涉及用藥、健康、安全、行程、承諾，或仍需確認使用者是否完成時，另外用 `schedule_action` 排追蹤；`agent_note` 只保存狀態，不會喚醒 agent。

### Tool：`agent_task`

實作在 `src/lincy/tools/builtin/agent_task.py`。

| Action | 參數 | 說明 |
|--------|------|------|
| `create` | `title`, `description?`, `due?`, `recurrence?`, `source_*?` | 有 `due`（或由 recurrence 算出）就排 wake-up |
| `complete` | `task_id` | recurring 自動排下一次 |
| `list` | — | 列出所有 task（含已完成）；pending task 的 `description` 縮排列在該行下方 |
| `update` | `task_id` + 要改的欄位 | `due` 變更時重排 wake-up |
| `remove` | `task_id` | 刪除 task 與對應 wake-up |

### 觸發：雙層保障

**1. Task wake-up（精準觸發）**：有 `due` 的 task 在 queue 中對應一則 `InboundMessage`：

```
channel: "system"
priority: 3
not_before / timestamp: <due>
metadata: {"task_id": "t_0001", "task_due": true}

[TASK DUE]
Task: [t_0001] 查火車時刻表
Recurrence: daily@06:00

Process this task. When done, call agent_task(action="complete", task_id="t_0001").
```

task 有 `description` 時，`AgentCore._inject_task_context` 在送達當下讀 `TaskStore`，把縮排的 `Description:` 區塊接在這則訊息後面（只限仍是 pending 的 task）。排入 queue 之後才改的 description 也會是最新內容。

Heartbeat 與 `[TASK DUE]` 附帶的 pending 清單不含 description：非 silent 的心跳會連同這份清單留在 context 裡。要看 description 用 `agent_task(action="list")`。

一致性靠 `metadata.task_id` 辨識：`complete`、`update`（due 變更）、`remove` 都先移除舊 wake-up，需要時再塞新的。

**2. Heartbeat 注入（全局視野）**：`AgentCore._inject_task_context()` 在處理 recurring heartbeat 或 `[TASK DUE]` 時，於訊息內容後附加 pending 清單。在處理當下才讀 store，避免心跳建立後幾小時 task 狀態已過期：

```
[HEARTBEAT]
Time: 2026-03-30 06:30

You have woken up spontaneously.
...

## Tasks (2)
- [t_0001] 查火車時刻表 (daily@06:00, overdue 30m)
- [t_0003] 回覆 pending emails (weekly:1,3,5@09:00, due in 2h30m)
```

用途：task wake-up 被錯過時的安全網；看到還有 2.5h 的任務可決定提前準備；全局安排優先序。

Priority（數字小者先處理）：CLI `0`、Discord / Gmail `1`、`schedule_action` `2`、task wake-up `3`、heartbeat `5`。

### Turn eviction

`[TASK DUE]` turn 與 `[SCHEDULED]` turn 用同一套 no-op 判定：沒有任何持久副作用就從 in-memory conversation 清除。判定規則見 [heartbeat.md](heartbeat.md) 的「Ctx 清除」。

---

## Agent Note System

結構化 key-value 即時狀態（位置、行程、當前活動）。note 新增或變動時注入 context，讓 agent 隨時可用。

| 層級 | 用途 | 更新速度 |
|------|------|---------|
| Memory | 長期知識（偏好、關係、歷史） | 慢，agent 主動寫 |
| **Note** | **即時狀態** | **快，trigger 提醒更新** |
| Conversation | 當前對話 | 即時，但 ephemeral |

實作：`src/lincy/agent/note_store.py`（`NoteStore`）、`src/lincy/tools/builtin/agent_note.py`。存於 `state/notes.json`，格式 `{"notes": {key: {value, triggers, description, source_app, source_id, source_label, updated_at}}}`。

### Tool：`agent_note`

| Action | 參數 | 說明 |
|--------|------|------|
| `create` | `key`, `value`, `triggers?`, `description?`, `source_*?` | 建立 note |
| `batch_update` | `updates[]`，每筆含 `key` 與要改的欄位 | 單筆更新也用這個 |
| `list` | — | 列出所有 notes（含 triggers、source） |
| `remove` | `key` | 刪除 note |

`agent_note` 寫入是狀態提交工具：同一 turn 成功一次後再寫會被 responder 擋下（與 `memory_edit`、`schedule_action` 共用規則，見 [heartbeat.md](heartbeat.md) 的 schedule_action 一節）。

### Guardrails（`tools.agent_note`）

`AgentNoteToolConfig`（`src/lincy/core/schema.py`）：`max_value_chars`（預設 80）、`max_notes`（預設 100）。

- `create` / `batch_update` 寫入的 value 超過 `max_value_chars` → 回 error，不改 state。錯誤訊息引導改寫到 `memory/agent/temp-memory.md`（今日現況）或 `memory/agent/long-term.md`（長期結論）
- `create` 時 store 已達 `max_notes` → 回 error，要求先合併或刪除
- 限制只套用在新寫入；既有超長 value 照常運作。每次成功呼叫（含 `list`）後，若仍有超長的既有 note，tool result 尾端追加一行 `warning: N notes exceed 80 chars: ...`（依長度遞減）。這個 warning 只出現在 tool result，不進 `[Agent Notes]` block

### Context 注入

note 有新增、變動或刪除時，該輪 user message 的 overlay 附加 `[Agent Notes]`，只列有變化的 note：

```
[Agent Notes]
location: "新竹" | updated_at 03-29 14:00
schedule_today: (removed)
```

- 每行 `key: "value" | updated_at MM-DD HH:MM`，用絕對時間：相對時間（`2h ago`）會讓 prompt rebuild 時 wall clock 漂移、破壞 cache 前綴
- 不帶 `source_*`：每次注入都要付 token，需要時用 `list` 查
- 沒列出的 note 沿用對話中最近一次出現的那一行；歷史中沒有任何 notes 紀錄時（第一輪）列出全部

Overlay 的組裝與保存機制（`agent/turn_overlay.py:build_turn_overlay_metadata()`、metadata `turn_overlay`）見 [token-only-context-policy.md](token-only-context-policy.md)。Notes 專屬的部分：

- 本輪注入的 delta 存在該輪 user entry 的 metadata `agent_notes_shown`（`key -> 行文字`，刪除為 `null`）
- delta 基準由保留中歷史 entry 的 `agent_notes_shown` 依序疊加（`diff_agent_notes()`），不另存狀態。compaction 丟掉舊 entry 後，對應 note 下一輪自然重新列出；metadata 隨 entry 寫入 `messages.jsonl`，重啟後結果不變
- **Turn-snapshot 語意**：overlay 在 turn 開始時定案。同一 turn 的 tool loop 中途改了 note，本輪剩餘的 LLM call 仍看到舊值，下一輪才以 delta 列出。這是刻意設計，換取 prompt cache 穩定
- **歷史不改寫**：舊輪的 overlay 原樣保留。刪除等於修改歷史，該位置之後的 cache 失效，也會觸發 Anthropic preserved thinking 的 prefix 檢查

### Trigger 機制

1. 每個 note 可設多個 trigger phrase
2. 非 system 的 inbound 到達時，對所有 triggers 做不分大小寫的 substring match（`NoteStore.find_matching_triggers`）
3. 命中時 `AgentCore._inject_note_triggers()` 在 turn content 附加：

```
[NOTE UPDATE] The following notes may need updating:
- location (current: "新竹")
Review and update these notes if the message indicates a change.
```

trigger 只是提醒，不自動更新；false positive 的成本是 agent 忽略它。

## Calendar / Reminders 當作 user input

`calendar_tool` / `reminders_tool` 是外部真實資料來源，不會自動同步成 `agent_note` 或排程。要不要查、查完要不要建立 `agent_task` 或 `agent_note`，由 LLM 當輪判斷。
