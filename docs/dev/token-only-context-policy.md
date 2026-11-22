# Token-only 上下文策略

runtime 的 token 管理只以 provider 回傳的 usage 為準，不用字元估算。

## 核心原則

1. 不做送出前 tokenizer 預估
2. 不做額外 token count API 呼叫
3. 只用 non-streaming 回應中的 usage 欄位（各 provider 的回收規則見 [provider-api-spec.md](provider-api-spec.md)「Usage Token 回收」）
4. soft limit 是回合後處理，不阻擋當前回合完成

## Prompt Cache 不可破壞的前綴

- `ContextBuilder`（`src/lincy/context/builder.py`）的 BP1 / BP2 是 system-tier cache prefix：system prompt + boot files
- per-turn reminder / hint / overlay **不可**改寫 BP1 / BP2，也**不可**另插 system message 做近端提醒
- 隨本輪變動的資訊（`current_local_time`、`[Timing Notice]`、`[Agent Notes]`、message-time common ground）只能附加在**產生它的那一輪** user message，之後原樣留在歷史，不得刪除或改寫
- 原因：
  - 改動前綴會降低 cache hit
  - 刪除或改寫舊輪區塊等於修改歷史：該位置之後的 cache 全部失效，也會觸發 Anthropic preserved thinking 的 prefix 檢查
- 落地方式：`AgentCore._add_turn_user_entry()` 在每個 turn attempt 開始時呼叫 `build_turn_overlay_metadata()`（`src/lincy/agent/turn_overlay.py`），依序組好 `[Runtime Context]` / `[Timing Notice]` / `[Agent Notes]` / `[Recall]`（見 [memory-recall.md](memory-recall.md)）/ common ground，存進該輪 user entry 的 metadata `turn_overlay`，隨 entry 寫入 `messages.jsonl`
- `ContextBuilder.build()` 每次都把 `turn_overlay` 接在該 entry 內容後面。同一輪 tool loop 重建、之後各輪、重啟恢復 session，送出的位元組都相同（`tests/agent/test_turn_overlay_injection.py` 驗證 Anthropic payload 跨輪一致）
- `[Agent Notes]` 只列新增、變動或刪除的 note（見 [agent-task-system.md](agent-task-system.md) 的 Agent Note System）

## Prompt Cache 操作目標

- 啟用 `cache_ttl: 1h` 的正常 brain request，同一輪 prompt 在 tool loop / rebuild 中重送時，cache hit 應維持 **90% 以上**
- 長 prompt 常落到明顯低於 90%（例如 0% / 14% / 50%）視為 runtime regression
- conversation tier 有兩個 breakpoint：builder 放在**上一個 user turn**（message-level），responder 每次 request 前用 `advance_cache_breakpoint()` 放在最新一則可帶文字的訊息（通常是本輪 user turn）。不要在跨 turn 時改放上一輪 final assistant：上一輪長工具回合沒有既有 cache endpoint，下一輪第一個 request 會大幅 miss
- 例外只限於：
  - 第一次冷 cache
  - 本輪最新 user turn 本身被刻意改寫
  - boot files / system prompt / tool schema 確實變更

## NG 行為

- 在 `ContextBuilder.build()` 內讀 `tz_now()` 或其他 wall-clock 值組 prompt
- 把 per-turn dynamic note 做成獨立 `system` message
- 把 dynamic overlay 插在 latest turn 之前（例如 pre-latest-user synthetic pair）
- 下一輪刪除或改寫舊輪已送出的 per-turn 區塊
- 同一輪重建 prompt 時重新計算會變的提示，而不是用 turn-start metadata snapshot

## 軟上限（soft limit）

- 設定：`context.soft_max_prompt_tokens`。它是**保守安全值**，不是逼近 provider context window 的目標。數值要能容納一個完整正常 turn：prompt 成長、tool loop、synthetic context（common ground / skill guide）與最終回覆
- 判定：brain 回應的 `prompt_tokens` 超過上限時，回合結束後才 compact，影響下一輪。runtime 不做送出前 hard stop；真正溢出由下方硬超限 fallback 接手
- compact 保留最新 `context.preserve_turns` 輪 user turn。brain 的 turn 多半是排程或 task-due 的 tool loop，保留輪數太少只剩不到一小時的真實對話
- compact 成功後呼叫 `builder.reload_boot_files()`。boot content 平時是 session 啟動或 `context_refresh` 時的快照；compaction 已經讓 prefix 之後全部重建，此時順便換入當天 `temp-memory.md` 與 pinned 檔案的最新內容。代價是一次 prefix 重寫，頻率與 compaction 相同
- **Pre-compaction sync**：即將 compact、`_turns_since_memory_sync > 0`（沒寫現況檔的用戶回合數，內部回合不計），且本輪也沒寫現況檔時，先跑一次 `[MEMORY SYNC - STATE REFRESH]` side-channel 讓 brain 重寫 `temp-memory.md`，再 compact。sync 失敗仍會 compact，debt 保留。其他會結清 debt 的時點是睡前、每日維護、新 session 與程序結束（`_settle_state_file_debt()`）

## usage 缺值

provider 沒回 usage 時不估算，也不中止。狀態列保留上一次有 usage 的數值；還沒有任何 usage 時顯示 `tok --/<soft_limit> (--.-%)`。

## 硬超限 fallback

provider 回 `ContextLengthExceededError` 時（`AgentCore._handle_context_overflow_retry()`）：

1. 回滾本輪記憶變更並截掉本輪訊息
2. `reload_boot_files()`
3. 以 `context.preserve_turns` compact
4. 單次 retry（不再跑 memory sync）
5. retry 仍超限則本輪失敗

## 顯示口徑

狀態列只顯示 brain usage，不加總 memory / vision / gui 子代理。主值是 brain prompt token 與 soft limit 百分比，後面接 cache read（`cache r<read>/<prompt>`）與有寫入時的 `w<write>`；brain provider 量不到 cache read 時改顯示 `cache unavailable`。超過 soft limit 時加 `soft-over`（`src/lincy/agent/token_telemetry.py`）。
