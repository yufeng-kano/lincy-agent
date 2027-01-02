# 自主喚醒系統（Heartbeat + Scheduled Actions）

Agent 有兩種自主喚醒：

1. **系統心跳**：隨機間隔自動喚醒，檢查記憶決定是否行動
2. **自主排程**：agent 透過 `schedule_action` tool 安排未來的喚醒（如提醒吃藥）

一般重新啟動不會喚醒 agent。唯一的啟動喚醒是 kernel 升級後的一次 `[STARTUP after upgrade]`。

## 核心機制：`not_before` 時間鎖

`InboundMessage.not_before: datetime | None`（`src/lincy/agent/schema.py`）：

- `None` → 立即可取
- 在未來 → 訊息寫入 `pending/` 但被鎖住，時間到了才釋放

Queue 兩池（`src/lincy/agent/queue.py`）：

```
put(msg)
  ├─ not_before 在未來 → _delayed（in-memory list）
  └─ 否則 → _mem（PriorityQueue，立即可取）

promotion thread（每 60 秒）
  └─ _delayed 中到期的 → 移到 _mem
```

所有訊息（不論是否 delayed）都持久化到 `pending/*.json`。重啟 recover 時依 `not_before` 重新路由。

## 系統心跳

`heartbeat.enabled` 時 `agent/build.py` 註冊 `SchedulerAdapter`（`src/lincy/agent/adapters/scheduler.py`，`channel_name="system"`，`priority=5`）。adapter 只在 `start()` 做 seeding，其餘方法皆為 no-op；遞迴邏輯在 `AgentCore._process_inbound()`。共用的建構函式在 `src/lincy/agent/heartbeat.py`。

### 啟動

```
start() 掃描 pending 中 metadata.system 的訊息
  ├─ 有升級摘要 → enqueue 一則 one-shot [STARTUP after upgrade]
  ├─ 有 not_before 仍在未來、且 recur_spec 等於目前 interval 的 recurring heartbeat
  │    → 保留所有舊的 pending system messages
  └─ 否則
       → 清除舊 system messages
       → seed 一個 delayed [HEARTBEAT]
```

保留未來心跳的原因：重啟不重置心跳計時，避免拉長兩次 brain request 的間隔、增加 prompt cache 冷啟動機率。

升級摘要：

- 來源是 host validate 階段的 kernel migration 摘要（`MigrationResult.format_startup_message()`，第一行 `[STARTUP after upgrade]`，接版本與變更清單），經 `state/pending_upgrade_notice.txt` 傳到正式啟動的程序，見 [host-runtime.md](host-runtime.md)「升級流程」。
- 訊息由 `make_upgrade_notice_message()` 建立：`priority=5`，metadata `{"system": True, "upgrade_notice": True}`，非 recurring。
- 升級通知只靠 `SchedulerAdapter` 送出。`heartbeat.enabled: false` 時 adapter 不註冊，摘要不會送到 brain。

### 設定

`HeartbeatConfig`（`src/lincy/core/schema.py`），預設 `enabled: false`、`interval: "2h-5h"`、`quiet_hours: []`。

- `interval`：`<n>[h|m]-<n>[h|m]`，在範圍內均勻隨機；上下界寫反會自動對調
- `quiet_hours`：本地時間 `HH:MM-HH:MM` 清單。心跳與 upgrade notice 若落在靜默時段，都延後到時段結束

目前 `cfgs/agent.yaml` 的實際值以該檔為準。

### 心跳 metadata

```python
{"system": True, "recurring": True, "recur_spec": "2h-5h"}
```

- `system`：`schedule_action` 不可刪；完成後若沒有 `send_message` 會被清出 ctx（見下方）
- `recurring`：處理完後自動建下一個，間隔取自 `recur_spec`

### 下一個心跳何時排

在 `_process_inbound()` 的 `finally`：

- recurring 訊息完成 → `_schedule_next_heartbeat()` 依 `recur_spec` 排下一個
- recurring 訊息失敗且不再重試 → 仍補排下一個，避免心跳鏈中斷
- 非 recurring 訊息（Discord、Gmail、scheduled action 等）成功完成 → `_defer_pending_heartbeat()`：刪掉 pending 心跳，以相同 `recur_spec` 從現在重新起算。原因：剛有活躍 turn，短時間內不需要自主喚醒
- 非 recurring 訊息失敗 → 不 defer；若開啟 failed inbound requeue，原訊息依 queue delay 重新入列

### Pre-Sleep Sync

心跳被 quiet hours 延後時（`_schedule_next_heartbeat()` 或 `_defer_pending_heartbeat()` 偵測到），額外排一則 30 分鐘後的 `[PRE-SLEEP SYNC]`：

- 目的：在 prompt cache 可能仍存活時，於長時間休眠前補寫現況檔
- 只跑 memory sync side-channel，不跑 brain responder
- `_turns_since_memory_sync == 0`（沒有未寫現況檔的用戶回合）時直接 ack，不呼叫 LLM
- metadata `{"system": True, "pre_sleep_sync": True}`，非 recurring，不受 defer 影響；每次排程前先移除舊的那則
- 啟動時沒有保留未來心跳的話，和普通心跳一樣被清除（`system: True`）

### Heartbeat Reliability Notice

Recurring heartbeat 進入 brain 前，`AgentCore._inject_heartbeat_reliability_notice()` 把 `[Heartbeat Reliability Notice]` 附加到該輪 user content：

- heartbeat 只是 opportunistic background scan，不是可靠追蹤或喚醒保證
- 用藥、健康、安全、行程、承諾、未閉環狀態不可留給未來 heartbeat、`agent_note` 或 `temp-memory.md`
- 需要稍後確認的事同輪建立 `schedule_action`；明確不追蹤時要保存理由

若以 `recur_spec` 最短間隔算出的下一個心跳落入 `quiet_hours`，再附加 `[Heartbeat Quiet-Hours Warning]`：這輪可能是靜默前最後一次心跳，必要追蹤要立刻排好。

注入只加在該輪 user content，不新增 system message，不改 system prompt / boot files / 舊歷史前綴（見 CLAUDE.md 的 Prompt Cache 準則）。

## schedule_action Tool

實作在 `src/lincy/tools/builtin/schedule_action.py`：

| action | 參數 | 說明 |
|--------|------|------|
| `batch_add` | `adds=[{"reason","trigger_spec"}]`（最多 12） | 單筆也放進 `adds`；`trigger_spec` 為本地時間 ISO datetime（`timezone` 設定），必須在未來 |
| `list` | - | 列出 `pending/` 中所有 system channel 訊息，心跳標 `[system]` |
| `batch_remove` | `pending_ids=[...]`（最多 12） | 檔名取自 `list`；含 `metadata.system` 的訊息不可刪 |

- 排出的訊息：`channel="system"`、`priority=2`、metadata `{"scheduled_reason": reason}`，內容以 `[SCHEDULED]` 開頭
- 寫入動作 batch-only：同一 turn 中 `batch_add` / `batch_remove` 成功一次後，再呼叫會被 responder 以錯誤擋下並結束 tool loop（`agent/responder.py` 的 state commit tracker，與 `agent_note`、`memory_edit` 共用）。`list` 是唯讀，但同一 turn 連續重複相同 `list` 也會被擋

Priority（數字小者先處理）：真人 direct channel inbound（Discord、Gmail）為 `1`，agent 排程為 `2`，系統心跳為 `5`。真人剛傳來的訊息先於 agent 先前排好的提醒；排程仍高於心跳。

## Proactive Send Yield（主動訊息讓路）

`channel="system"` 的 turn 呼叫 `send_message` 時，若目標 conversation scope 已有更新的、ready 的非 system inbound 在 queue 中，`send_message` 不送出，回錯誤並在 `turn_context.proactive_yield` 標記（`src/lincy/tools/builtin/send_message.py`），responder 隨即以 `ProactiveTurnYield` 結束該 turn。

- `[HEARTBEAT]`：放棄這次送出，心跳鏈照常往下
- `[SCHEDULED]`：該 queue item 原地改寫成 2 分鐘後重新評估的 `[SCHEDULED]` turn（`agent/requeue.py` 的 `requeue_yielded_scheduled_turn`），不重播原文

目的：舊提醒不插隊蓋過使用者剛傳來的新話題；延後後重新思考，而不是原文延後重播。

## 延後/重播 turn 的時間語意

`InboundMessage.timestamp` 代表原始事件時間，retry 或 delayed promotion 時不覆寫。

預定在未來觸發的訊息（heartbeat、pre-sleep sync、`[SCHEDULED]`、`[TASK DUE]`），事件時間是預定觸發時間 `not_before`，不是排入 queue 的時間；否則準時的 turn 也會附上 stale 提示。

為了避免晚到的 turn 重播過時內容，runtime 在該輪附加（`src/lincy/turn_timing.py`、`agent/turn_overlay.py`）：

- `current_local_time`：本次實際開始處理的時間
- `[Timing Notice]`：failed retry，或處理時間比事件時間晚 5 分鐘以上（scheduled、yielded 或 queue backlog）時，同時給原始事件時間、實際處理時間與 delay / stale 提示

這些是 current turn runtime note：只附加在產生它的那輪 user message，之後原樣保留，不得作為獨立 system message 或插到舊歷史前面（見 CLAUDE.md 的 Prompt Cache 準則）。

## Brain 端決策規則

規則本身在 brain prompt（`src/lincy/workspace/templates/kernel/agents/brain/prompts/system.md`），本文件不重複。要點：

- `[system]` 頻道的標籤：`[STARTUP after upgrade]`（kernel 升級後一次）、`[HEARTBEAT]`（隨機間隔）、`[SCHEDULED]`（agent 自排，按 reason 行動）、`[TASK DUE]`（`agent_task` 到期，見 [agent-task-system.md](agent-task-system.md)）
- 收到 `[HEARTBEAT]` / `[SCHEDULED]` 先做跟進決策，不等同於送訊；`silent wait` 是合法結果
- blocked state、topic cooldown、Hard Reminder vs Soft Follow-up 都是定性 prompt 規則，沒有工具層參數（例如沒有 jitter）

## Ctx 清除

心跳與排程 turn 會快速佔滿 `preserve_turns`，推走使用者對話。`_process_inbound()` 的 `finally` 在 turn `completed` 後判斷是否把整個 turn 從 in-memory conversation 移除（`conversation.truncate_to`）。Session JSONL 保留完整記錄；已持久化的記憶、排程不受影響。

- **靜默心跳**：`metadata.system` 為真且本輪沒有 `send_message`（`turn_context.sent_hashes` 為空）→ 清除。涵蓋 heartbeat 與 upgrade notice
- **排程 / task due no-op**：`[SCHEDULED]`（有 `scheduled_reason`）或 `task_due` turn 沒有任何持久副作用 → 清除
- **`evict_if_noop`**：帶此 metadata 的訊息（Discord adapter 使用）沒有 `send_message` 且無持久副作用 → 清除

持久副作用判定在 `src/lincy/agent/turn_effects.py`，任一成立就保留：

- `send_message`
- `schedule_action` `batch_add` / `batch_remove` 成功
- `memory_edit` 結果有 `applied[].status == "applied"`
- `agent_task` `create` / `complete` / `update` / `remove` 成功
- `agent_note` `create` / `batch_update` / `remove` 成功
- `discord_listen` `set` 成功

memory sync side-channel 不在主 conversation，不納入判定。

## 檔案清單

| 檔案 | 說明 |
|------|------|
| `src/lincy/agent/queue.py` | 延遲投遞（兩池 + promotion thread + scan/remove） |
| `src/lincy/agent/adapters/scheduler.py` | `SchedulerAdapter`、啟動 seeding、upgrade notice |
| `src/lincy/agent/heartbeat.py` | interval 解析、quiet hours、心跳與 pre-sleep sync 訊息 |
| `src/lincy/agent/core.py` | `_schedule_next_heartbeat()`、`_defer_pending_heartbeat()`、reliability notice、ctx 清除 |
| `src/lincy/agent/turn_effects.py` | no-op / 副作用判定 |
| `src/lincy/agent/requeue.py` | yielded scheduled turn 重排 |
| `src/lincy/tools/builtin/schedule_action.py` | `schedule_action` tool |
| `src/lincy/core/schema.py` | `HeartbeatConfig` |
