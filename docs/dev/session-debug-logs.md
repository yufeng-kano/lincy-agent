# Session Debug Logs

brain session 目錄（`<agent_os_dir>/session/brain/<session_id>/`）下的診斷檔。用來回答：這一輪模型看到什麼 prompt、為什麼這樣回答、cache read / write 多少、第幾個 LLM round、用了哪些 tool。寫入端是 `src/lincy/session/debug_store.py` 的 `SessionDebugStore`，LLM 呼叫由 `session/debug_client.py` 的 `DebugLoggingLLMClient` 包住。

## 檔案

- `meta.json`、`messages.jsonl`：session 本體。resume 只讀 `messages.jsonl`。
- `transcript.jsonl`：完整、只追加的對話原文，見「transcript.jsonl 與保留期」。
- `events.jsonl`：小型時間軸索引，事件種類 `turn_start`、`llm_request`、`llm_response`、`llm_error`、`compaction`、`turn_end`、`checkpoint`。
- `requests.jsonl`：本專案 normalized LLM 介面的完整 request（`messages`、`tools`、`temperature`、`response_schema`，加 `client_label`、`provider`、`model`、`call_type`、`round`）。不是 provider HTTP payload dump。
- `responses.jsonl`：normalized response。
  - `chat_with_tools` 存完整 `LLMResponse`。
  - plain `chat` 存 `response_text`；provider 有回報時另存 `response`（見「Plain chat 的 usage」）。
  - request 丟出 exception 時寫 `error`。
  - 另含 `served_provider` / `served_model` / `served_candidate_index`，見「Failover 實際服務者」。
- `turns.jsonl`：每個 turn 一行摘要：inbound kind、input、final content、llm rounds、cache read/write、tool names。有 compact 的 turn 另記 `compaction_source`、`compaction_trigger`、`compacted_messages_removed`、`compaction_fallback`。
- `checkpoints/latest.json`：目前 conversation 的完整 snapshot，只給 debug 用。
- `checkpoints/render_cache.jsonl`：已渲染的 conversation prefix，讓 resume 後 prompt cache 前綴穩定。resume 時比對 `messages.jsonl` 的對應訊息；角色、tool call id/name/arguments、tool result id/name 或原文內容對不上，就丟棄整份 render cache，避免舊 cache 污染下一輪 prompt。

`checkpoints/` 目錄延到第一次寫入才建立（build 階段不寫檔，見 [host-runtime.md](host-runtime.md)）。

## Failover 實際服務者

`provider` / `model` 記的是**設定上的主 profile**（`agents.<name>.llm`），不是實際回應者。主 provider 進入 failover cooldown 時，請求會靜默走 `llm_fallbacks`，只看這兩個欄位會把 fallback 的流量誤判成主 provider 的流量。

所以 `responses.jsonl` 與 `events.jsonl` 的 `llm_response` / `llm_error` 另外記：

| 欄位 | 說明 |
|------|------|
| `served_provider` / `served_model` | 實際回應（或丟出錯誤）的 candidate |
| `served_candidate_index` | 在**設定順序**中的位置，`0` 為主 profile、`>0` 為 fallback。cooldown 會改變嘗試順序，但這裡永遠是設定位置 |

- 串接方式：`FailoverLLMClient` 在勝出（或丟出錯誤）時把 candidate 寫進 `llm/failover.py` 的 ContextVar，`DebugLoggingLLMClient` 用 `observe_served_candidate()` 包住呼叫再讀回來。debug wrapper 在 failover client 之外，回傳值裡拿不到這個資訊。
- **缺值 = 未知**：單一 candidate（沒有 `llm_fallbacks`）不會產生 failover wrapper，寫 `None`。讀取端一律當「未知／假定為主 profile」，不可自行補值。
- `requests.jsonl` 沒有這些欄位：request 在呼叫前就落地，當下還不知道誰會接手。
- retry / failover 發生在 client wrapper 內部時，只保留最外層的 request/response 或 error，不逐次展開每個底層 attempt。

## 結束原因

`responses.jsonl` 的 `response.finish_reason` 與 `events.jsonl` 的 `llm_response.finish_reason` 記 provider 回報的結束原因。Anthropic / Kano Proxy 是 `stop_reason` 原值，OpenAI-compatible 是 `finish_reason`，Ollama 是 `done_reason`。

- 正常值：`end_turn`、`tool_use`（OpenAI-compatible 為 `stop`、`tool_calls`）。
- 異常值：`max_tokens`、`refusal`、`model_context_window_exceeded`、`length`、`content_filter`。這些都是 HTTP 200，不會進 `llm_error`。
- brain 的 responder 與 memory sync 收到異常值時寫一筆 warning（host log 與 UI warning event，內容為 `<label> response ended abnormally: finish_reason=...`）。runtime 不續寫也不重試，turn 照原本的 tool loop 規則往下走。
- 查某段時間有沒有被截斷或拒絕：對 `responses.jsonl` 篩 `response.finish_reason`。這項變更部署前寫下的 Anthropic / Kano Proxy 紀錄，這個欄位一律是 `null`（當時沒有帶出來），不代表正常結束。Kano Proxy 的 `/anthropic` surface 前接 Gemini 時，gateway 會把 Gemini 的 `finishReason` 轉成 `tool_use`、`max_tokens`、`refusal`、`end_turn`。

## Plain chat 的 usage

`chat()` 只回傳文字，debug wrapper 從回傳值拿不到 token 數與上游名稱。做法與 failover 實際服務者相同：

- provider 的 `chat()` 在回傳前呼叫 `report_chat_response()`，把解析好的 `LLMResponse` 寫進 `llm/chat_response.py` 的 ContextVar。目前 Anthropic 與 OpenAI-compatible client 有回報。
- `DebugLoggingLLMClient.chat()` 用 `observe_chat_response()` 包住呼叫，讀回後交給 `record_text_response(response=...)`。
- 存 `response` 時清掉 `content`（與 `response_text` 重複）與 reasoning（`reasoning_content`、`reasoning_details`）：計價只需要 usage 與 `served_upstream`。
- 沒回報的 provider 寫 `response = None`。
- 這份 usage **不併入** turn 的 usage 摘要（`max_prompt_tokens`、cache read/write）：plain chat 幾乎都是子代理（例如 compactor），它的 prompt 不是 brain 本輪的 context。

## Dangling tool call 修補

硬中斷（kill / crash）可能讓 `messages.jsonl` 留下沒有 tool result 的 assistant tool call。provider API 會拒收這種歷史。

- resume 載入與每個 turn 開始時呼叫 `Conversation.remove_dangling_tool_calls()`。只保留緊接在同一個 assistant tool-call message 後、id 相符的連續 tool result。跨越 user / assistant message 的晚到 result 與反向孤兒都會移除。
- 有修補就 `rewrite_messages` 回寫磁碟。修補後 render cache 比對不上會自動作廢，屬預期行為。

## transcript.jsonl 與保留期

- `SessionManager.append_message()` 把同一行同時寫進 `messages.jsonl` 與 `transcript.jsonl`。compaction 的 `rewrite_messages()` 只改 `messages.jsonl`，所以 `transcript.jsonl` 是該 session 完整、只追加的對話原文（含 tool call 與 tool result）。
- overflow retry 重新加入的同一則用戶訊息不會在 transcript 出現兩次：`append_message` 以 (channel, sender, message) 比對最近 16 筆；`run_turn` 一開始就固定 inbound 時間戳，讓兩次嘗試的 message 一致。
- context refresh 開新 session 時，保留的歷史用 `append_message(entry, transcript=False)` 重放，不會在新 session 的 transcript 重複出現。
- compaction 摘要只進 `messages.jsonl`，不進 transcript。
- `maintenance.session_file_cleanup.debug_retention_days`（沒設時為 `min(7, retention_days)`）到期只刪 `requests.jsonl`。`responses.jsonl` 是 dashboard 用量圖的來源，與 `messages.jsonl`、`transcript.jsonl` 一起留到 `retention_days`（schema 預設 30，`cfgs/agent.yaml` 設 90）。
- recall 子代理只讀 `transcript.jsonl` / `messages.jsonl`，拒絕其他 session 檔（`tools/builtin/recall.py` 的 `_SESSION_FILES`，見 [memory-recall.md](memory-recall.md)）。

## 掛點

`agent/build.py` 以 `_build_subagent_client(..., session_debug_label=...)` 建立、帶 label 的 client 都會寫進同一個 session 目錄，以 `client_label` 區分：

- `brain`
- `memory_sync`（只在 brain provider 是 `openrouter` 時另建 client；其他情況 memory sync side-channel 用 brain client，記為 `brain`）
- `recall`（每則用戶訊息的預抓與 `recall` 工具）
- `compactor`（對話 compaction 第 1 層摘要，見 [memory-curation.md](memory-curation.md) 的「對話 compaction」）
- `web_fetch_summarizer`
- `gui_manager`
- worker subagent：`WorkerRunner` 以 `worker_label` 當 `client_label`，一般派工是 `worker-N`，maintenance 的記憶檔案治理是 `maintenance-curation`

audio 與 vision 子代理的 client 沒有包 debug wrapper，不寫這些檔案。

一個 turn 內的 tool loop、memory sync side-channel 都落在同一個 session 目錄，共用同一個 turn id。maintenance 的 worker 派工不屬於任何使用者 turn，但沿用同一個 session sink，一樣可用 `client_label` 在 `requests.jsonl` / `responses.jsonl` 過濾。

Discord DM 的 `recall` 預抓在它的 turn 開始前就送出 request（見 [memory-recall.md](memory-recall.md)）。turn 開始前送出的那幾筆，`turn_id` 是當時進行中的 turn，沒有就是 `null`。dashboard 的每日成本照算，單輪與 session 成本只加總有 `turn_id` 的 response。
