# Inbound Preempt：同一對話的新訊息併入進行中的 turn

brain 正在跑 tool loop 時，同一個對話又來了新訊息，系統不等這輪跑完：取消還沒執行的 tool call，把新訊息接在對話後面，brain 在同一輪直接接著處理。使用者 channel（cli、Discord、Gmail）走同一條路；`system` 與背景任務結果（`worker`、`shell_task`）不觸發。

## 流程

1. 新訊息經 adapter 進入 queue（Discord 要先過 debounce，cli 與 Gmail 直接進）。
2. responder（`agent/responder.py`）依序執行一輪的所有 tool call，**每個**執行前呼叫 `check_preempt`，查 queue 裡有沒有同一對話的 ready inbound。
3. 命中時，這個與後面所有 tool call 都填入 `Error: preempted — new message arrived; action cancelled.` 的 tool result。該輪 assistant 的草稿文字清掉，已完成的 tool result 保留。
4. `on_preempt`（`AgentCore._make_preempt_taker`）用 `take_ready_pending_inbound` 把同一對話的訊息從 queue 拿出來，逐則 `print_inbound`、加成 user message（帶 channel / sender / timestamp / timing metadata）、ack receipt。
5. responder 重建 messages 再呼叫模型，迴圈繼續。拿不到訊息（例如中途被 `schedule_action` 移除）就結束本輪，下一輪再處理。

正在執行中的那一個 tool call 不會被殺掉，取消的是它後面的。模型呼叫同樣等它回來。

brain prompt（`workspace/templates/kernel/agents/brain/prompts/system.md` 的「同一輪被新訊息打斷」）告訴模型：被取消的呼叫沒有執行，先讀新訊息再決定要不要重做，不為被打斷道歉。

## 對話範圍

比對鍵是 `metadata["scope_id"]`，由 `AgentCore.enqueue` 用 `agent/scope.py` 算出後寫入：

| channel | scope |
|---------|-------|
| Discord DM | `discord:dm:{user_id}` |
| Discord guild 頻道 | `discord:channel:{channel_id}`（頻道內任何人發言都算） |
| Gmail | `gmail:thread:{thread_id}`，缺 thread 時 `gmail:sender:{email}` |
| cli | 無 scope，比對整個 channel |
| system、worker、shell_task | 永不觸發 |

- scope resolver 算不出 scope 的訊息（cli）不寫 `scope_id`，退回比對整個 channel。
- 背景任務結果（`worker`、`shell_task`）每則回報的是不同任務，不算同一對話：處理某個結果時進來的另一個結果等下一輪，不取消進行中的 tool call。
- `PersistentPriorityQueue.has_ready_pending_inbound` 與 `take_ready_pending_inbound` 只看 in-memory ready queue：delayed 訊息、其他 channel、system 訊息、背景任務結果不算。
- 跨 channel 不觸發：處理 cli 訊息時進來的 worker 結果或 Discord 訊息，等下一輪。

## 上限

`tools.max_preempts_per_turn`（`cfgs/agent.yaml`，現設 3）限制一輪最多併入幾次，避免連發訊息把一輪拉得無限長。超過上限後 tool call 照常執行，後續訊息等下一輪。`tools.max_tool_iterations` 照常累計。

## 與各 channel 的關係

- cli：`ConsoleAdapter.submit()` 在 turn 進行中也直接把訊息放進 queue，由進行中的 turn 併入。只有 `mark_ready()` 之前回 `AgentBusy("Agent is still starting.")`。
- Discord：訊息過完 debounce 進 queue 之前，brain 看不到它，preempt 以進入 queue 為準。DM debounce 見 `channels.discord.dm_debounce_seconds` 與 `dm_typing_quiet_seconds`。DM 的 recall 在 debounce 期間就開跑，訊息被併入進行中的 turn 時結果不使用（見 [memory-recall.md](memory-recall.md)）。

## Worker 的對應能力

brain 自己被打斷時，不會自動動到已派出的 worker。要改 worker 的方向用 `worker_append`，要停用 `worker_cancel`，見 [brain-worker-delegation.md](brain-worker-delegation.md) 的「中途控制」一節。
