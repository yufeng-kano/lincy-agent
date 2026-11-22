# LLM Provider API 規格盤點

本文件記錄各 LLM provider 的 API 事實、本專案 adapter 規則、實測/逆向資訊，作為 LLM config/client 設計的依據。架構邊界見 [provider-architecture.md](provider-architecture.md)。

每個 provider 分三段：
1. **官方 API 事實**（有來源連結、可信度標註）
2. **本專案 adapter 規則**（本專案的映射/驗證邏輯，非 API 事實）
3. **實測/逆向資訊**（無官方保證的內容）

provider config 類別都在 `src/lincy/core/provider_schema.py`，client 在 `src/lincy/llm/providers/`。

---

## OpenAI

### 1. 官方 API 事實

| 項目 | 事實 | 來源類型 | 來源連結 | 可信度 | 模型/版本相關 |
|------|------|---------|---------|--------|-------------|
| Endpoint | `POST /v1/chat/completions` | 官方文件 | [OpenAI Chat API Reference](https://platform.openai.com/docs/api-reference/chat) | 高 | 否 |
| Auth | `Authorization: Bearer {api_key}` | 官方文件 | 同上 | 高 | 否 |
| **Chat Completions reasoning** | `reasoning_effort: "low"\|"medium"\|"high"` — **頂層 string 欄位** | 官方文件 | [GPT-5.2 Guide](https://developers.openai.com/api/docs/guides/latest-model/) 原文："Chat Completions API uses: `reasoning_effort: 'none'`" | 高 | 是（reasoning models） |
| **Responses API reasoning（對照）** | `reasoning: {"effort": "..."}` — nested object。**與 Chat Completions 格式不同**，本專案不使用 | 官方文件 | [OpenAI Reasoning Guide](https://developers.openai.com/api/docs/guides/reasoning/) + [GPT-5.2 Guide](https://developers.openai.com/api/docs/guides/latest-model/) | 高 | — |
| Effort 值（GPT-5.2+） | `"none"`, `"low"`, `"medium"`, `"high"`, `"xhigh"` | 官方文件 | [GPT-5.2 Guide](https://developers.openai.com/api/docs/guides/latest-model/) | 高 | 是（xhigh + none 僅 GPT-5.2+） |
| Vision | `image_url` content parts | 官方文件 | [OpenAI Chat API Reference](https://platform.openai.com/docs/api-reference/chat) | 高 | 是（vision models） |
| Audio input | `{"type": "input_audio", "input_audio": {"data": "<base64>", "format": "wav"\|"mp3"\|...}}` content part；`format` 是容器名不是 mime | 官方文件 + OpenRouter 文件 | [OpenAI gpt-audio](https://developers.openai.com/api/docs/models/gpt-audio)、[OpenRouter Audio Inputs](https://openrouter.ai/docs/features/multimodal/audio) | 高 | 是（audio models；OpenRouter 列出 wav/mp3/aiff/aac/ogg/flac/m4a/pcm16/pcm24，實際依模型） |
| Tools | OpenAI function calling format（`type: "function"`, `function: {name, description, parameters}`） | 官方文件 | 同上 | 高 | 否 |
| max_tokens | GPT-5+ 拒絕 `max_tokens`，改用 `max_completion_tokens` | 官方文件 | 同上 | 高 | 是（GPT-5+） |
| temperature | 可選 | 官方文件 | 同上 | 高 | 否 |
| **Prompt caching** | 自動 prefix-based，≥1024 tokens，128-token 遞增 | 官方文件 | [Prompt Caching](https://developers.openai.com/api/docs/guides/prompt-caching) | 高 | 否 |
| **prompt_cache_retention** | `"in_memory"`（預設，≤1h）或 `"24h"`（extended） | 官方文件 | 同上 | 高 | 是（24h 僅 GPT-5+, GPT-4.1） |
| Cache 計費 | write 免費；read 依模型折扣 | 官方文件 | [Pricing](https://openai.com/api/pricing/) | 高 | 是 |
| Cache usage 回傳 | `prompt_tokens_details.cached_tokens`；不回傳 write tokens | 官方文件 + 實測 | 同上 | 高 | 否 |
| `cache_control` 容忍 | content block 上的 Anthropic 式 `cache_control` 被 silent ignore，不報錯 | 實測 | `scripts/verify_openai_cache.py` | 中 | 否 |

### 2. 本專案 adapter 規則

| 項目 | 規則 | 程式碼位置 | 備註 |
|------|------|-----------|------|
| 送 `reasoning_effort` 頂層欄位 | `OpenAICompatibleClient` 送 `reasoning_effort` | `src/lincy/llm/providers/openai_compat.py` | 符合 Chat Completions 官方格式 |
| `enabled=false` 需要 override | 驗證要求有 `provider_overrides.openai_reasoning_effort`；override 存在時優先於 `reasoning.effort` | `OpenAIConfig.validate_reasoning()` + `src/lincy/llm/providers/openai.py` | 本專案規則，非 API 限制 |
| `reasoning.effort` 值 | config 接受 low/medium/high/xhigh/max 並原樣送成 `reasoning_effort`；`max` 屬 passthrough，OpenAI 官方未列為 Chat Completions effort | `OpenAIReasoningConfig` + `src/lincy/llm/providers/openai.py` | 上游不支援會回 request error；`capabilities.reasoning.supported_efforts` 只是提示，不作 hard gate |
| reasoning 不提供 `max_tokens` | `OpenAIReasoningConfig` 沒有 `max_tokens` 欄位 | `src/lincy/core/provider_schema.py` | Chat Completions 沒有 reasoning token budget |
| `max_completion_tokens` 切換 | `use_max_completion_tokens: true` 時，`max_tokens` 改送成 `max_completion_tokens` | `src/lincy/llm/providers/openai.py` | GPT-5+ 必要 |
| `prompt_cache_retention` | agent `cache.enabled` 且 `cache.ttl: "24h"` 時，組裝層傳 `prompt_cache_retention="24h"` 給 `OpenAIClient`；其他情況送 `null` | `src/lincy/agent/build.py` + `src/lincy/llm/providers/openai.py` | 不走 breakpoint path |
| 多個開頭 system message | 合併成一則 | `merge_leading_system_messages()`（`openai_compat.py`） | 官方未文件化多 system message |
| Audio content part | `ContentPart(type="audio")` 轉成 `input_audio`，`format` 由 `audio_format_for_media_type()` 的 mime 對照表決定（ogg/opus→`ogg`、mpeg/mp3→`mp3`、wav、mp4/m4a→`m4a`、aac、flac、aiff）；未知 mime raise，不猜。tool result 內的圖片與音訊延後成尾端 user message。能力由 `capabilities.audio` 宣告 | `src/lincy/llm/providers/openai_compat.py` | 對照表與 kano-proxy `/openai/v1` 的 format→mime 表一致 |

### 3. 逆向/實測資訊

| 項目 | 事實 | 來源類型 | 可信度 | 備註 |
|------|------|---------|--------|------|
| GPT-5.1 cache hit rate | 同 prefix 第二次呼叫 99.2% hit；跨 turn prefix 穩定 98.5%+ | 實測 | 高 | `scripts/verify_openai_cache.py` |
| write tokens | OpenAI 不回傳，adapter 記為 0 | 實測 | 高 | 成本公式 `base = prompt - read - write` 對 OpenAI 成立 |

---

## DeepSeek

### 1. 官方 API 事實

| 項目 | 事實 | 來源類型 | 來源連結 | 可信度 | 備註 |
|------|------|---------|---------|--------|------|
| Endpoint | `POST /chat/completions` | 官方文件 | [Create Chat Completion](https://api-docs.deepseek.com/api/create-chat-completion) | 高 | OpenAI-format base URL 為 `https://api.deepseek.com` |
| Auth | `Authorization: Bearer {api_key}` | 官方文件 | [Your First API Call](https://api-docs.deepseek.com/) | 高 | |
| 現行模型 | `deepseek-v4-flash`, `deepseek-v4-pro` | 官方文件 | [Models & Pricing](https://api-docs.deepseek.com/quick_start/pricing) | 高 | `deepseek-chat` / `deepseek-reasoner` 為相容別名，官方公告 2026-07-24 棄用 |
| Thinking toggle | `thinking: {"type": "enabled"\|"disabled"}` | 官方文件 | [Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode) | 高 | 預設 enabled |
| Thinking effort | 頂層 `reasoning_effort: "high"\|"max"` | 官方文件 | 同上 | 高 | `low`/`medium` 映射到 `high`，`xhigh` 映射到 `max` |
| Thinking 輸出 | 回應 message 的 `reasoning_content`，與 `content` 同層 | 官方文件 | [Create Chat Completion](https://api-docs.deepseek.com/api/create-chat-completion) | 高 | tool-call thinking 回合需回放 |
| Thinking 不支援取樣參數 | thinking mode 不支援 `temperature`, `top_p`, `presence_penalty`, `frequency_penalty` | 官方文件 | [Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode) | 高 | 可能不報錯但不生效 |
| Tool calls | OpenAI function calling format，支援 `strict` beta | 官方文件 | [Function Calling](https://api-docs.deepseek.com/guides/function_calling/) | 高 | strict 需 beta base URL |
| JSON Output | `response_format: {"type": "json_object"}` | 官方文件 | [JSON Output](https://api-docs.deepseek.com/guides/json_mode/) | 高 | 需在 prompt 明確要求 JSON |
| Context cache | 自動啟用；usage 回 `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`，`prompt_tokens = hit + miss` | 官方文件 | [Context Caching](https://api-docs.deepseek.com/guides/kv_cache) | 高 | |

### 2. 本專案 adapter 規則

| 項目 | 規則 | 程式碼位置 | 備註 |
|------|------|-----------|------|
| Provider 名稱 | 獨立 `provider: deepseek`，不共用 `openai` config | `DeepSeekConfig` + `src/lincy/llm/providers/deepseek.py` | DeepSeek 有專屬 thinking/cache 規則 |
| Base URL | `https://api.deepseek.com`，client 自行附加 `/chat/completions` | `src/lincy/llm/providers/deepseek.py` | validator 拒絕 `/v1` 或 `/chat/completions` 結尾 |
| Thinking config | YAML 用 `thinking.enabled` 與 `thinking.effort`；enabled 時 effort 必填且只允許 `high` / `max`，disabled 時不得設 effort | `DeepSeekConfig.validate_reasoning()` | 不接受官方會自動映射的 effort 值 |
| Thinking payload | enabled 送 `thinking.type=enabled` 與 `reasoning_effort`；disabled 只送 `thinking.type=disabled` | `src/lincy/llm/providers/deepseek.py` | |
| Temperature / vision | thinking enabled 時設 `temperature` 早停報錯；`vision: true` 早停報錯 | `DeepSeekConfig.validate_reasoning()` | 避免 silent no-op |
| Reasoning 回放 | assistant tool-call history 用 `reasoning_content` 欄位 | `src/lincy/llm/providers/deepseek.py` | 避免 thinking tool 回合 400 |
| 合成 tool call 回放 | thinking enabled 時，assistant tool-call history 沒有可回放的 `reasoning_content` 就送空字串 | `src/lincy/llm/providers/deepseek.py` | boot / pinned context / skill prerequisite 等系統合成 tool call 沒有模型 reasoning |
| Structured outputs | `response_schema` 不支援，早停報錯 | `src/lincy/llm/providers/deepseek.py` | JSON Output 不是 JSON Schema 介面 |
| Cache metrics | `prompt_cache_hit_tokens` → `cache_read_tokens`，`cache_write_tokens=0` | `src/lincy/llm/providers/deepseek.py` | 不回傳 write tokens |

### 3. 實測資訊

| 項目 | 事實 | 來源類型 | 可信度 | 備註 |
|------|------|---------|--------|------|
| `deepseek-v4-flash` no-thinking | `thinking.type=disabled` + JSON Output 回 `200` | 本機實測 | 高 | 2026-05-12，回傳 hit/miss tokens |
| `deepseek-v4-pro` thinking/max | `thinking.type=enabled` + `reasoning_effort=max` 回 `200` 且含 `reasoning_content` | 本機實測 | 高 | 2026-05-12 |
| thinking tool-result continuation | 最後一則為 tool result、前一則 assistant tool call 缺 `reasoning_content` 時回 `400`；送 `reasoning_content: ""` 回 `200` | lincy 實測 | 高 | 2026-05-12，錯誤訊息 `The reasoning_content in the thinking mode must be passed back to the API.` |

---

## Anthropic

### 1. 官方 API 事實

| 項目 | 事實 | 來源類型 | 來源連結 | 可信度 | 模型/版本相關 |
|------|------|---------|---------|--------|-------------|
| Endpoint | `POST /v1/messages` | 官方文件 | [Messages API](https://platform.claude.com/docs/en/api/messages) | 高 | 否 |
| Auth | `Authorization: Bearer {api_key}` 或 `x-api-key: {api_key}`，加 `anthropic-version: 2023-06-01` | 官方文件 | 同上 | 高 | 否 |
| max_tokens | **必填** | 官方文件 | 同上 | 高 | 否 |
| temperature | 可選，default 1.0 | 官方文件 | 同上 | 高 | 否 |
| Tools | `{name, description, input_schema: {type, properties, required}}`，**非** OpenAI function calling | 官方文件 | 同上 | 高 | 否 |
| Vision image source | `base64` 和 `url` 兩種 source type | 官方範例 | [Messages Examples](https://platform.claude.com/docs/en/api/messages-examples)，Vision 段落 Option 1 + Option 2 | 高 | 否 |
| Vision media types | `image/jpeg`, `image/png`, `image/gif`, `image/webp` | 官方文件 | [Messages API](https://platform.claude.com/docs/en/api/messages) | 高 | 否 |
| **Extended thinking（手動）** | `thinking: {"type": "enabled", "budget_tokens": N}`，budget_tokens >= 1024 | 官方文件 | [Extended Thinking](https://platform.claude.com/docs/en/build-with-claude/extended-thinking) | 高 | 是 |
| **Adaptive thinking** | `thinking: {"type": "adaptive"}` | 官方文件 | [Adaptive Thinking](https://platform.claude.com/docs/en/build-with-claude/adaptive-thinking) | 高 | 是（Opus 4.6、Sonnet 4.6 起） |
| **Effort 參數** | `output_config: {"effort": "low"\|"medium"\|"high"\|"max"}`，**獨立於 thinking**，影響所有 token；Sonnet 5 / Opus 5 另支援 `xhigh` | 官方文件 | [Effort](https://platform.claude.com/docs/en/build-with-claude/effort) | 高 | 是 |
| Effort `max` | 4.x 世代僅 Opus 4.6；Sonnet 5 / Opus 5 亦支援 | 官方文件 | 同上 | 高 | 是 |
| 4.6 的 manual thinking | `thinking.type: 'enabled'` 與 `budget_tokens` 在 Opus 4.6 和 Sonnet 4.6 上 deprecated | 官方文件 | [Adaptive Thinking](https://platform.claude.com/docs/en/build-with-claude/adaptive-thinking) Warning box | 高 | 是 |
| 4.5 以前 | Sonnet 4.5, Opus 4.5, Sonnet 4, Haiku 4.5 等僅支援 `thinking: {"type": "enabled", "budget_tokens": N}` | 官方文件 | [Extended Thinking](https://platform.claude.com/docs/en/build-with-claude/extended-thinking) | 高 | 是 |
| Sonnet 5 / Opus 5 thinking 預設 | adaptive thinking 預設開啟；`thinking.type=enabled` + `budget_tokens` 回 400；需顯式送 `thinking.type=disabled` 才能關閉 | 官方文件 | [Adaptive Thinking](https://platform.claude.com/docs/en/build-with-claude/adaptive-thinking) | 高 | 是 |
| Sonnet 5 / Opus 5 effort | 支援 `low/medium/high/xhigh/max`；Opus 5 非預設 `temperature`/`top_p`/`top_k` 可能回 400 | 官方文件 | [Effort](https://platform.claude.com/docs/en/build-with-claude/effort) | 高 | 是 |
| Opus 5 disabled thinking 的 effort 上限 | `thinking.type=disabled` 只在 effort `high` 以下被接受，配 `xhigh`/`max` 回 400 | 官方文件 | 同上 | 高 | 是 |
| Cache breakpoint 位置 | `cache_control` 可掛在 system text block、tool 定義與 message content block（`text`、`image`、`tool_use`、`tool_result`、`document`）；每個 request 最多 4 個；write 5 分鐘 TTL 為 1.25 倍、1 小時為 2 倍，read 約 0.1 倍；同一 request 內 TTL 較長的 breakpoint 必須排在較短的前面 | 官方文件 | [Prompt Caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) | 高 | 最小可快取長度依模型而異 |

### 2. 本專案 adapter 規則

Heyroute 與 Kano Proxy（`/anthropic` surface）的 client 繼承 `AnthropicClient`，以下規則三者共用。

| 項目 | 規則 | 程式碼位置 | 備註 |
|------|------|-----------|------|
| Thinking payload | YAML 直接用 Anthropic `thinking` 物件：`type=adaptive\|enabled\|disabled`；`enabled` 可選 `budget_tokens`（最低 1024） | `AnthropicConfig` + `src/lincy/llm/providers/anthropic_messages.py` | 遵循 Messages API native shape，沒有 `provider_overrides` |
| Effort payload | YAML 直接用 `output_config.effort`，原樣 passthrough | 同上 | `low/medium/high/xhigh/max` |
| Effort beta header | request 有 `output_config.effort` 時送 `anthropic-beta: effort-2025-11-24` | `src/lincy/llm/providers/anthropic.py` | |
| Effort x model 相容性 | 載入時早停驗證；`_CLAUDE_MODEL_EFFORTS` 只列已知有限制的 family（haiku-4-5、sonnet-4-5、opus-4-5、opus-4-6、sonnet-4-6），未列的 model id 放行 | `AnthropicConfig.validate_reasoning()` | 不在 runtime 降級 |
| Opus 5 disabled thinking | `thinking.type=disabled` + effort `xhigh`/`max` 載入時報錯 | `AnthropicConfig.validate_reasoning()` | 對齊官方 400 |
| Temperature | thinking active 時省略；disabled 或未設定 thinking 時才送 | `src/lincy/llm/providers/anthropic.py` | claude-5 系列在 thinking active 時拒絕 `temperature != 1` |
| Vision | YAML 用 plain `vision: true` | `LLMProviderConfig` | |
| Audio | 沒有 audio block；audio part 由 adapter raise | `src/lincy/llm/providers/anthropic_messages.py` | 音訊走 OpenAI-compatible provider |
| Thinking block round-trip | 回應的 `thinking`（含 `signature`）與 `redacted_thinking` block 原樣存進 `reasoning_details`；thinking 啟用時，重放 assistant 訊息把有簽名的 thinking block 放在 content 最前面，再接 text 與 tool_use。無簽名的 thinking block 不重放 | `src/lincy/llm/providers/anthropic_messages.py` | Anthropic 要求 tool-use 輪的 thinking block 原樣送回；Kano Proxy 前接 Gemini 時，functionCall 的 `thoughtSignature` 也掛在相鄰 thinking block |
| Tool result 合併 | 連續的 `role: "tool"` message 合併成單一 user message 的多個 `tool_result` block；遇到 assistant / user message 才開新的 | `convert_messages()`（`anthropic_messages.py`） | 平行 tool use 的正規形狀；Heyroute 硬性要求 |
| Tool result cache breakpoint | `role: "tool"` 的 `Message.cache_control` 輸出在該則的 `tool_result` block 上；合併時只有帶標記的那一個 block 有 `cache_control` | `src/lincy/llm/providers/anthropic_messages.py` | 由 `advance_cache_breakpoint(include_tool_results=True)` 設定，固定 5 分鐘 TTL |
| Breakpoint TTL clamp | `anthropic` / `heyroute` / `kano_proxy` / `openrouter` 是 breakpoint provider，最大 TTL `1h`；設定 `24h` 會 clamp 並 warning | `resolve_breakpoint_cache_ttl()`（`src/lincy/context/cache_breakpoints.py`） | 非 breakpoint provider 不送 `cache_control` |

### 3. 逆向/實測資訊

無。

---

## Heyroute

heyroute.ai 沒有可取得的 API 文件。本專案把它建模為 Anthropic Messages API 相容 gateway；可用性以下方實測為準。

### 1. 官方 API 事實

無公開文件。

### 2. 本專案 adapter 規則

| 項目 | 規則 | 程式碼位置 | 備註 |
|------|------|---------|------|
| Provider 名稱 | 獨立 `provider: heyroute`，`HeyrouteConfig(AnthropicConfig)` / `HeyrouteClient(AnthropicClient)` | `src/lincy/core/provider_schema.py` + `src/lincy/llm/providers/heyroute.py` | 不把 `anthropic` config 改成多個 API 形狀 |
| Base URL | 預設 `https://heyroute.ai/`，validator 去除尾端 `/` 並拒絕 `/v1`、`/v1/messages` 結尾，client 附加 `/v1/messages` | `HeyrouteConfig` + `src/lincy/llm/providers/anthropic.py` | |
| API key env | 預設 `HEYROUTE_API_KEY` | `HeyrouteConfig` | |
| Payload / response | 重用 Anthropic adapter（見上方 Anthropic 規則） | | |
| Prompt cache | 列入 `BREAKPOINT_CACHE_PROVIDERS`；不列入 `TOOL_RESULT_BREAKPOINT_PROVIDERS` | `src/lincy/context/cache_breakpoints.py` | tool result breakpoint 未實測 |

### 3. 實測 / 逆向資訊

2026-08-09 對 `https://heyroute.ai/v1/messages` 逐項 bisect（重放真實失敗的 brain request，Claude-Max20x key）：

| 項目 | 實測結果 | 備註 |
|------|---------|------|
| 平行 tool_use 的 tool_result 擺放 | **同一個 assistant turn 的所有 `tool_result` 必須在同一個 user message**；拆成多個 user message 一律 `HTTP 400 invalid_request` | 比 api.anthropic.com 嚴格（官方端點會自行合併連續 user turn） |
| 連續同 role message（純 text） | 可接受 | 400 只由拆開的 tool_result 觸發 |
| 錯誤格式 | `{"error": {"type": "invalid_request", "message": "请求无效，请检查请求参数。 (code: invalid_request, request id: ...)"}, "type": "error"}` | 不指出違規欄位，只能靠 bisect |
| Endpoint / auth / thinking / effort / cache_control | 與 Anthropic native shape 相容：`x-api-key` + `anthropic-version`、`thinking: adaptive`、`output_config.effort: xhigh`、`cache_control` 含 `ttl: 1h` 均回 200，usage 有 `ephemeral_1h_input_tokens` | |
| max_tokens | 128000 可接受 | |
| 模型 entitlement | key 逐一白名單；`claude-opus-5[1M]` / `claude-sonnet-5[1M]` 回 `HTTP 403 token_model_forbidden`，允許清單為 `claude-fable-5, claude-haiku-4-5, claude-opus-5, claude-sonnet-5` | `[1M]` 後綴視為獨立模型名 |
| Temperature | `temperature != 1` 在 claude-5 系列（fable-5 / sonnet-5）回 400；`claude-sonnet-4-6` 不受限 | adapter 在 thinking active 時已省略 temperature |

---

## Kano Proxy

kano-proxy 是自架 gateway，有兩個 surface：`/anthropic`（Anthropic Messages 形狀）與 `/openai/v1`（OpenAI Chat Completions 形狀）。正式環境所有 agent 都經由它。gateway 行為以 kano-proxy repo 的 `docs/api.md` 與下方實測為準。

### 1. Gateway 事實

| 項目 | 事實 | 來源類型 | 可信度 | 備註 |
|------|------|---------|--------|------|
| Anthropic surface | `POST {gateway}/v1/messages`，gateway root 為 `https://<domain>/g/<group>/anthropic`；`x-api-key` + `anthropic-version`；request / response 為 Anthropic native shape | kano-proxy `docs/api.md` + 正式環境使用 | 高 | |
| Served upstream headers | 非串流回應帶 `x-kano-upstream-provider`（provider id 或 custom slug）與 `x-kano-upstream-model`（裸 upstream model id）；兩個 surface 都有；成功與 upstream 錯誤 passthrough 都有，pre-dispatch 錯誤與 `stream: true` 沒有 | kano-proxy `docs/api.md` § Served upstream headers（v4.11.0） | 高 | model group 中途 failover 到別的 target 時，這是 client 唯一的訊號 |
| Session 識別 | gateway 把 `metadata.user_id` 轉成 Codex `prompt_cache_key` 與 `session_id`；未傳時每次產生新的上游 session | kano-proxy 原始碼（2026-09-09 對照 `src/proxy/dispatch_anthropic_via_openai.ts`、`src/providers/codex.ts`） | 高 | gateway 實作事實，不是 Anthropic 官方快取保證 |

### 2. 本專案 adapter 規則

| 項目 | 規則 | 程式碼位置 | 備註 |
|------|------|---------|------|
| Provider 名稱 | 獨立 `provider: kano_proxy`，`KanoProxyConfig(AnthropicConfig)` / `KanoProxyClient(AnthropicClient)`，payload 與 response mapping 重用 Anthropic adapter | `src/lincy/core/provider_schema.py` + `src/lincy/llm/providers/kano_proxy.py` | |
| Base URL | 預設 `https://kano-proxy.yuufeng.com/g/lincy/anthropic`，validator 去除尾端 `/` 並拒絕 `/v1`、`/v1/messages` 結尾，client 附加 `/v1/messages` | `KanoProxyConfig` + `src/lincy/llm/providers/anthropic.py` | |
| API key env | 預設 `KANO_PROXY_API_KEY` | `KanoProxyConfig` | 不 fallback 到 `ANTHROPIC_API_KEY` |
| Session metadata | 在 `llm_session` 範圍內時，request body 加 `metadata.user_id`（見 § 4） | `KanoProxyClient._build_request()` | |
| Prompt cache | 列入 `BREAKPOINT_CACHE_PROVIDERS` 與 `TOOL_RESULT_BREAKPOINT_PROVIDERS`（目前為 `anthropic`、`kano_proxy`）。組裝層只在 primary 與所有 `llm_fallbacks` 的 provider 都在清單內時，才讓 recall 與 worker 在最新 tool result 上多加一個 breakpoint | `src/lincy/context/cache_breakpoints.py` + `src/lincy/agent/build.py` | |
| Reasoning origin | `LLMResponse.served_upstream` 讀自上述 header；`served_by` / `reasoning_origin` 為 `{candidate}#{model} via {provider}/{model}`。同一 candidate 下只回放與最近一次回應相同 upstream 的 thinking signature；本程序尚未觀察到 upstream 時全部回放，被拒後仍有一次去除 thinking 的重送 | `src/lincy/llm/failover.py` + `src/lincy/llm/providers/anthropic.py` | 沒有 `via` 的 origin 在觀察到 upstream 後視為外來、不回放 |

### 3. 實測 / 逆向資訊

- **2026-09-14，Gemini 要求開頭是 user turn**：brain 的 boot files prefix 在 system 之後第一則就是 synthetic `assistant` tool_use，沒有前置 user turn。gateway 把 `brain-agent` 導到 Antigravity Gemini 時，Gemini 回 `400 Please ensure that function call turn comes immediately after a user turn or after a function response turn`。修正在 kano-proxy 的 Gemini 轉換層（`proxy/gemini_wire.ts` 的 `openWithUserTurn`），本專案 prefix 不變
- **2026-09-14，Gemini 要求 thoughtSignature**：Gemini 3 要求本輪 functionCall 帶回 `thoughtSignature`，否則 `400 Function call is missing a thought_signature in functionCall parts`。kano-proxy 把它放在相鄰的 thinking block，所以 adapter 必須保留並重放 thinking block（見 Anthropic adapter 規則）
- **2026-09-16，跨 target 的簽名**：group 從 Antigravity Gemini failover 到另一個 target 後，回應的 `thinking.signature` 變成 36 字元 UUID；Gemini 回來後這些 UUID 被 echo 成 `thoughtSignature`，連續 `400 Corrupted thought signature`。gateway 已改為丟棄非 Gemini 形狀的 signature。本專案對應規則是 `reasoning_origin` 過濾與簽名類 400 的 strip-all 重送（見 [provider-architecture.md](provider-architecture.md)「Agent-level LLM fallback」）
- **2026-09-29，gateway 隱藏 target 切換**：`request_logs` 與 session log 對照，`brain-agent` group 有兩輪被 antigravity/gemini-3.8-flash-high 服務，之後每輪回放這些 Gemini 簽章給 claude-code 都先收到一次 400，再由 strip-all 重送成功。這是 served upstream header 與 origin 規則的由來
- **2026-11-16，tool result breakpoint**（`/anthropic/v1/messages`，system 掛 `ttl: 1h`、最新 `tool_result` 掛 5 分鐘 `cache_control`，真實 tool loop 連跑四輪）：`ant-official/claude-haiku-5-5` 與 `claude-code/claude-haiku-5-5` 每輪都讀到上一輪的完整前文（claude-code 的 `cache_read_input_tokens` 依序 0、6059、12261、18314，每輪只寫入新增約 6K）；`antigravity/gemini-4-argon-medium`、`antigravity/gemini-3.8-flash-low`、`deepseek/deepseek-v4-pro` 都回 200，標記不影響它們的隱式快取。system（1h）、user message（1h）、tool result（5 分鐘）三個 breakpoint 同時存在也回 200。同日 `request_logs`：breakpoint 只停在 user message 時，`lincy/gui-manager-agent` 在 claude-code 上的 cache read 佔 prompt 15%、`lincy/worker-agent` 64%；`lincy/recall-agent` 沒有任何標記，read 與 write 都是 0

### 4. 對話與任務的快取識別

- `KanoProxyClient` 在 request body 加 `metadata.user_id`，取自 `llm_session` 範圍。識別是 agent 名稱與 session/task ID 的 sha256（64 個 hex 字元），不含使用者姓名、prompt 或金鑰
- Brain 用持久化 session ID；續聊、resume、tool loop 與重試沿用，新 session 切換。沒有 session store 時用 instance 內固定 UUID
- GUI manager 用 GUI session ID，resume 沿用
- 其他進入點每次呼叫各自建立 UUID：worker 每次任務、init、recall、memory editor 每次 plan、compactor、worker notes 壓縮、記憶同步、空回覆補答、vision / audio 子代理、GUI worker、web-fetch summarizer、Apple Notes 摘要
- 子任務結束後恢復外層識別；並行執行以 `ContextVar` 隔離，不修改共用 client 狀態
- 不在 `llm_session` 範圍內的呼叫不送 metadata。新增 agent 進入點時必須包 `llm_session`
- 固定識別只修正 Codex session 路由。cache hit 仍取決於相同 prompt 前綴與上游快取狀態，不承諾命中率

### 5. OpenAI-compatible surface 與音訊

| 項目 | 事實 / 規則 | 來源類型 | 可信度 | 備註 |
|------|------------|---------|--------|------|
| Endpoint | `https://<domain>/g/<group>/openai/v1/chat/completions`，Bearer 為同一把 group key | kano-proxy `docs/api.md` | 高 | `model` 必須是 group 內設定的名稱，否則 `400 invalid_model` |
| Audio input | user message 內接 `input_audio` part；antigravity target 轉成 Gemini `inlineData`，format→mime：wav、mp3/mpeg、m4a/mp4、aac、flac、ogg/opus→`audio/ogg`、aiff；未知 format 回 `400 unsupported_audio_format` | kano-proxy `docs/api.md` § Audio | 高 | 只看**最高優先 target** 判定能否吃音訊，不 fallthrough；claude-code / codex / anthropic-format target 回 `400 unsupported_modality` |
| `/anthropic` 無音訊 | Anthropic surface 不接也不轉音訊，包括 antigravity target | kano-proxy `docs/api.md` | 高 | 音訊一律走 `/openai/v1` |
| 本專案 provider | `provider: kano_proxy_openai`，`KanoProxyOpenAIConfig(OpenAIConfig)` / `KanoProxyOpenAIClient(OpenAIClient)`，只覆寫 `_served_upstream()` 讀上游 header；base_url 預設 `https://kano-proxy.yuufeng.com/g/lincy/openai/v1`，validator 拒絕 `/chat/completions` 尾綴；`api_key_env` 預設 `KANO_PROXY_API_KEY` | `src/lincy/core/provider_schema.py` + `src/lincy/llm/providers/kano_proxy.py` | — | 同一 gateway 兩種 wire format 拆成兩個 config。目前只有 audio 子代理（`cfgs/llm/kano-proxy/audio.yaml`）使用 |
| 實測 2026-10-12 | 從 lincy 主機送 Ogg/Opus（`format: ogg`）到 `init-agent`（純 antigravity Gemini 的 group model）：200、6.0 秒、逐字稿正確；`vision-agent`（首 target 為 OpenRouter gpt-5.6）回 404 `No endpoints found that support input audio`；`prompt_cache_retention: null` 與 `"24h"` 都被接受 | 實測 | 高 | 逐字稿預設簡體，audio prompt 明寫臺灣用字 |

---

## Gemini

### 1. 官方 API 事實

| 項目 | 事實 | 來源類型 | 來源連結 | 可信度 | 模型/版本相關 |
|------|------|---------|---------|--------|-------------|
| Endpoint | `generateContent`（REST） | 官方文件 | [Gemini Thinking](https://ai.google.dev/gemini-api/docs/thinking) | 高 | 否 |
| Auth | `x-goog-api-key` header 或 `key=` query parameter | 官方文件 | 同上 | 高 | 否 |
| Tools | `functionDeclarations`：`{name, description, parameters: {type, properties, required}}`。response function call 用 `args`（非 JSON string）；result 用 `functionResponse: {name, response: {...}}` | 官方文件 | [Gemini Function Calling](https://ai.google.dev/gemini-api/docs/function-calling) | 高 | 否 |
| Audio input | `inlineData: {mimeType, data}`，mime 支援 wav/mp3/aiff/aac/ogg/flac/mpeg/m4a/l16/opus/alaw/mulaw/webm；inline request 總量 20 MB；每秒音訊 32 tokens；單次 prompt 最長 9.5 小時 | 官方文件 | [Gemini Audio understanding](https://ai.google.dev/gemini-api/docs/audio) | 高 | 是 |
| Vision | `inlineData` parts（base64） | 官方文件 | 同上 | 高 | 否 |
| max_tokens | `generationConfig.maxOutputTokens` | 官方文件 | 同上 | 高 | 否 |
| **thinkingLevel（Gemini 3）** | `thinkingConfig: {"thinkingLevel": "minimal"\|"low"\|"medium"\|"high"}` | 官方文件 | [Gemini Thinking](https://ai.google.dev/gemini-api/docs/thinking) | 高 | 是 |
| thinkingLevel 支援矩陣 | 3.1 Pro: low/medium/high；3 Pro: low/high；3 Flash: minimal/low/medium/high | 官方文件 | 同上，ThinkingLevel 表格 | 高 | 是 |
| Gemini 3 Pro 不能關 thinking | 原文："You cannot disable thinking for Gemini 3 Pro." | 官方文件 | 同上 | 高 | 是 |
| Default thinkingLevel | `high`（所有 Gemini 3） | 官方文件 | 同上 | 高 | 是 |
| **thinkingBudget（Gemini 2.5）** | `thinkingConfig: {"thinkingBudget": N}`，0=關閉，-1=動態 | 官方文件 | 同上 | 高 | 是 |
| thinkingBudget 範圍 | 2.5 Pro: 128-32768；2.5 Flash: 0-24576；2.5 Flash Lite: 512-24576 | 官方文件 | 同上 | 高 | 是 |
| thinkingBudget 在 Gemini 3 | 向後相容接受，官方警告 "may result in unexpected performance" | 官方文件 | 同上 | 高 | 是 |

### 2. 本專案 adapter 規則

| 項目 | 規則 | 程式碼位置 | 備註 |
|------|------|-----------|------|
| effort → thinkingLevel | `_EFFORT_TO_LEVEL`：`low->LOW`, `medium->MEDIUM`, `high->HIGH` | `src/lincy/llm/providers/gemini.py` | 官方 API 值是小寫，SDK 用大寫 |
| 不支援 `minimal` | config 載入時拒絕 | `GeminiConfig.validate_reasoning()` | mapping 只有 low/medium/high |
| `reasoning.max_tokens` | 映射到 `thinkingBudget` | `src/lincy/llm/providers/gemini.py` | |
| `enabled=true` 無 budget | 補 `thinkingBudget: 1024` | `src/lincy/llm/providers/gemini.py` | 只設 effort 時 `enabled` 也會被正規化成 true，因此同時送出 `thinkingLevel` 與 `thinkingBudget` |
| `enabled=false` | 送 `thinkingBudget: 0`；model 含 `gemini-3-pro` 時載入即拒絕 | `GeminiConfig.validate_reasoning()` + `gemini.py` | |
| capabilities 驗證 | `reasoning` 需搭配 `capabilities.reasoning`；`supported_efforts` 是 hard gate | `GeminiConfig.validate_reasoning()` | 與 OpenAI 不同 |
| `provider_overrides` | `gemini_thinking_config` 整體覆蓋 `thinkingConfig` | `src/lincy/llm/providers/gemini.py` | escape hatch |

### 3. 逆向/實測資訊

無。

---

## OpenRouter

### 1. 官方 API 事實

| 項目 | 事實 | 來源類型 | 來源連結 | 可信度 | 模型/版本相關 |
|------|------|---------|---------|--------|-------------|
| Endpoint | `POST https://openrouter.ai/api/v1/chat/completions` | 官方文件 | [API Overview](https://openrouter.ai/docs/api/reference/overview) | 高 | 否 |
| Auth | `Authorization: Bearer {api_key}` | 官方文件 | 同上 | 高 | 否 |
| Optional headers | `HTTP-Referer`，`X-OpenRouter-Title`（alias `X-Title`） | 官方文件 | 同上 | 高 | 否 |
| Request 格式 | OpenAI Chat Completions 相容 | 官方文件 | 同上 | 高 | 否 |
| **Reasoning effort** | `reasoning: {"effort": "none"\|"minimal"\|"low"\|"medium"\|"high"\|"xhigh"}` | 官方文件 | [Reasoning Tokens](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens) | 高 | 否 |
| Reasoning max_tokens | `reasoning: {"max_tokens": N}`，最小 1024 | 官方文件 | 同上 | 高 | 依底層 provider |
| Reasoning exclude | `reasoning: {"exclude": true}` | 官方文件 | 同上 | 高 | 否 |
| Reasoning enabled | `reasoning: {"enabled": true}` — medium effort | 官方文件 | 同上 | 高 | 否 |
| effort 與 max_tokens | 互斥（"One of the following, not both"） | 官方文件 | 同上 | 高 | — |
| **Verbosity** | `verbosity: "low"\|"medium"\|"high"\|"max"`；Anthropic 路由映射到 `output_config.effort` | 官方文件 | [API Parameters](https://openrouter.ai/docs/api/reference/parameters) | 高 | `max` 支援度依模型 |
| Provider routing | `provider: {"order": [...], "allow_fallbacks": bool}` | 官方文件 | [Provider Routing](https://openrouter.ai/docs/guides/routing/provider-selection) | 高 | 依模型可用 endpoint |
| Tools | OpenAI function calling format | 官方文件 | [API Overview](https://openrouter.ai/docs/api/reference/overview) | 高 | 否 |
| Prompt caching | `cache_control: {"type": "ephemeral", "ttl": "1h"}` on content parts | 官方文件 | [Prompt Caching](https://openrouter.ai/docs/guides/best-practices/prompt-caching) | 高 | Claude 專用 TTL |
| Provider sticky routing | cache hit 後自動路由到相同 provider endpoint | 官方文件 | 同上 | 高 | 否 |
| Claude 4.6 adaptive thinking | `reasoning: {"enabled": true}` 走 adaptive thinking；`reasoning.max_tokens` 切回 budget-based | 官方文件 | [Claude 4.6 Migration Guide](https://openrouter.ai/docs/guides/guides/model-migrations/claude-4-6) | 高 | 僅 Claude Opus 4.6 / Sonnet 4.6 |

### 2. 本專案 adapter 規則

| 項目 | 規則 | 程式碼位置 | 備註 |
|------|------|-----------|------|
| effort / max_tokens 互斥 | 同時設定 → 載入時 ValueError | `OpenRouterConfig.validate_reasoning()` | 符合官方限制 |
| `supported_efforts` | 寫在 `reasoning.supported_efforts`，是 hard gate | `OpenRouterConfig.validate_reasoning()` | |
| `enabled=false` | 映射成 `{"effort": "none"}` | `src/lincy/llm/providers/openrouter.py` | |
| `enabled=true` 單獨 | 只設 `enabled=true` 時送 `{"enabled": true}` | `src/lincy/llm/providers/openrouter.py` | 讓 Claude 4.6 可顯式走 adaptive thinking |
| `verbosity` | YAML `verbosity` 補到頂層 `verbosity` | `src/lincy/llm/providers/openrouter.py` | |
| `provider_routing` | 映射到 request `provider` object（`order` / `ignore` / `require_parameters` / `allow_fallbacks`）；`null` 時不送 | `OpenRouterProviderRoutingConfig` + `openrouter.py` | |
| 多個開頭 system message | 合併成一則；路由固定到 Anthropic（`provider_routing.order` 有 `anthropic*`，或未設 order 時 model 以 `anthropic/` 開頭）則保留原結構 | `src/lincy/llm/providers/openrouter.py` | 部分下游 provider 拒絕多個 system；Anthropic 需要原結構放 breakpoint |
| Header | `site_name` 同時送 `X-OpenRouter-Title` 與 `X-Title`；`site_url` 送 `HTTP-Referer` | `openrouter.py` | |
| site 預設值 | `site_name` 為 null 時用 `app.openrouter_site_name`，再退回 agent 名稱；`site_url` 有設時自動附加 `/{agent_name}` | `_apply_agent_openrouter_defaults()`（`src/lincy/core/config.py`） | 每個 agent 分開歸因 |
| Audio | `audio: true` 宣告可接 `input_audio` | `OpenRouterConfig` | |
| Breakpoint | 屬 breakpoint provider，最大 TTL `1h`；`cache_control` 經 `_convert_content_parts()` passthrough | `src/lincy/context/cache_breakpoints.py` + `openai_compat.py` | 注入規則見下方「Prompt cache breakpoint 注入」 |

### 3. 逆向/實測資訊

無。

---

## Ollama

### 1. 官方 API 事實

| 項目 | 事實 | 來源類型 | 來源連結 | 可信度 | 模型/版本相關 |
|------|------|---------|---------|--------|-------------|
| Endpoint | `POST /api/chat`（native API） | 官方文件 | [Chat API](https://docs.ollama.com/api/chat) | 高 | 否 |
| Auth（本機 daemon） | 無 | 官方文件 | [Authentication](https://docs.ollama.com/api/authentication) | 高 | 否 |
| Cloud 模型經本機 daemon | 同一個本機 API 可 offload 到 Ollama cloud；官方範例用 `:cloud` model tags | 官方文件 | [Cloud](https://docs.ollama.com/cloud) | 高 | 是 |
| Native tools | `/api/chat` 支援 `tools` | 官方文件 | [Tool Calling](https://docs.ollama.com/capabilities/tool-calling) | 高 | 否 |
| Native structured outputs | `/api/chat` 支援 `format`（JSON schema） | 官方文件 | [Structured Outputs](https://docs.ollama.com/capabilities/structured-outputs) | 高 | 否 |
| Native vision | message 支援 `images` | 官方文件 | [Vision](https://docs.ollama.com/capabilities/vision) | 高 | 是 |
| Native runtime options | 支援 `options`；`temperature`、`num_predict` 為官方 runtime parameters | 官方文件 | [Chat API](https://docs.ollama.com/api/chat) + [Modelfile](https://docs.ollama.com/modelfile) | 高 | 否 |
| **Native thinking** | `think` 參數（boolean 或 level string） | 官方文件 | [Thinking](https://docs.ollama.com/capabilities/thinking) + [Chat API](https://docs.ollama.com/api/chat) | 高 | 是 |
| `think` 值 | boolean；level 公開文件明列 low/medium/high | 官方文件 | 同上 | 高 | 是 |
| Thinking 預設 | 支援 thinking 的模型預設啟用 | 官方文件 | 同上 | 高 | 是 |
| Thinking response | `message.thinking`（reasoning）+ `message.content`（answer） | 官方文件 | 同上 | 高 | 否 |
| Native usage 欄位 | non-streaming response 回 `prompt_eval_count` / `eval_count` | 官方文件 | [Chat API](https://docs.ollama.com/api/chat) | 高 | 否 |
| DeepSeek V4 thinking modes | 官方模型卡列出 Non-think / Think High / Think Max；Think Max 依官方 encoding 需要特殊 prefix 與 384K context | 官方模型卡 / encoding | [DeepSeek V4 README](https://huggingface.co/deepseek-ai/DeepSeek-V4-Pro/blob/main/README.md) + [encoding_dsv4.py](https://huggingface.co/deepseek-ai/DeepSeek-V4-Pro/blob/main/encoding/encoding_dsv4.py) | 高 | 是 |

### 2. 本專案 adapter 規則

| 項目 | 規則 | 程式碼位置 | 備註 |
|------|------|-----------|------|
| 單一路徑 | `ollama` provider 只走 native `/api/chat`；base_url 拒絕 `/v1` 結尾 | `OllamaNativeConfig` + `src/lincy/llm/providers/ollama_native.py` | 單一 client 對應單一 API format |
| thinking YAML | `thinking.mode=toggle\|effort`；toggle → `think: true/false`，effort → `think: "low"\|"medium"\|"high"\|"xhigh"\|"max"` 原樣送出 | `OllamaNativeConfig` + `ollama_native.py` | 上游不支援會回 request error |
| `gpt-oss:*` | 必須用 `thinking.mode=effort` | `OllamaNativeConfig.validate_reasoning()` | |
| `max_tokens` / `temperature` | 映射到 `options.num_predict` / `options.temperature` | `ollama_native.py` | |
| `response_schema` | 映射到 native `format` | `ollama_native.py` | |
| Audio | audio part 由 adapter raise | `ollama_native.py` | |
| 真實 tool-loop metadata round-trip | 真實 provider 回傳的 assistant tool history 保留原始 `tool_calls[]` metadata：`ToolCall.provider_roundtrip` 原樣回送，至少含 `id`、`function.index`、`thoughtSignature` 與未知欄位 | `ollama_native.py` + `src/lincy/llm/schema.py` | 不手動挑欄位 |
| synthetic tool history textification | `_SYNTHETIC_TOOL_CONTEXT_NAMES`（`read_startup_context`、`_load_skill_prerequisite`、`_load_common_ground_at_message_time`）的 synthetic tool pair 在出口改寫成 `system` 文字訊息 | `ollama_native.py` | 這些是內部上下文注入；Gemini-backed Ollama 對 function-call history 驗證更嚴而回 `400` |
| thinking replay guard | 真實 assistant tool history 含 `thinking` 但有 tool call 缺 `thoughtSignature` 時，replay 省略 `thinking` 只留 tool_calls | `ollama_native.py` | 否則 Gemini-backed Ollama 回 `400 "Function call is missing a thought_signature..."` |
| API key（cloud direct） | 設 `api_key` / `api_key_env` 時送 `Authorization: Bearer <key>`；未設不送 | `ollama_native.py` + `src/lincy/core/config.py` | 同一 provider 可接本機 daemon 或 `https://ollama.com` |
| profile 命名 | `cfgs/llm/ollama/` 只放 cloud model，目錄名帶 `-cloud` | `cfgs/llm/ollama/` | |

### 3. 逆向/實測資訊

| 項目 | 事實 | 來源類型 | 可信度 | 備註 |
|------|------|---------|--------|------|
| `ollama show` cloud capabilities | `kimi-k2.5:cloud`、`gemini-3-flash-preview` 具 vision；`glm-4.7:cloud`、`glm-5:cloud`、`gpt-oss:20b-cloud`、`minimax-m2.5:cloud` 不具 vision | 本機 `ollama show` 實測 | 中 | 用於 YAML 註解，不是通用 API 保證 |
| `deepseek-v4-flash:cloud` `think=max` | `POST https://ollama.com/api/chat` 送 `think: "max"` 回 200；相同短 prompt 下 `high` 為 `prompt_eval_count=13`、`thinking_chars=74`，`max` 為 `prompt_eval_count=92`、`thinking_chars=220` | 本機實測 | 中 | 2026-04-24；public docs 未列 `max`。`xhigh` 未實測 |

---

## LiteLLM

`provider: litellm`（`LiteLLMConfig` / `LiteLLMClient`）是 OpenAI-compatible proxy 的薄包裝：預設 base_url `http://localhost:4000/v1`，有 `api_key` 才送 Bearer，`reasoning_effort` 原樣 passthrough、不驗證。沒有官方事實與實測紀錄。

---

## 差異總結表

| 項目 | OpenAI | Anthropic | Gemini | OpenRouter | Ollama |
|------|--------|-----------|--------|------------|--------|
| Endpoint | Chat Completions | `/v1/messages` | `generateContent` | OpenAI compat | native `/api/chat` |
| Reasoning 參數 | `reasoning_effort`（頂層） | `thinking.type` + `output_config.effort` | `thinkingConfig` | `reasoning: {"effort":...}` | `think`（native） |
| Effort 值 | low/medium/high/xhigh/max（adapter passthrough；官方另列 none） | low/medium/high/xhigh/max（依模型） | low/medium/high（adapter）；官方另有 minimal | none/minimal/low/medium/high/xhigh | low/medium/high/xhigh/max（adapter passthrough） |
| Token budget | 無 | `thinking.budget_tokens` | `thinkingBudget` | `reasoning.max_tokens` | 無 |
| Vision | `image_url` | `image` block（base64/url） | `inlineData`（base64） | `image_url` | 依模型 |
| Audio input | `input_audio`（`capabilities.audio`） | **無**（adapter raise） | `inlineData`（`capabilities.audio`） | `input_audio`（`audio: true`） | **無**（adapter raise） |
| Tools | OpenAI function | Anthropic `input_schema` | Gemini `functionDeclarations` | OpenAI function | native `tools` |
| Auth | Bearer token | Bearer/x-api-key + version | API key (header/query) | Bearer token | 本機 daemon 無 |
| max_tokens | 可選（GPT-5+ 用 `max_completion_tokens`） | **必填** | 可選（maxOutputTokens） | 可選 | `options.num_predict` |
| Prompt cache | 自動 prefix（`prompt_cache_retention: "24h"`） | Anthropic breakpoint | 無 | `cache_control` breakpoint | 無 |

Heyroute 與 Kano Proxy（`kano_proxy`）沿用 Anthropic 欄，差異只有 gateway URL 與 API key env。`kano_proxy_openai` 沿用 OpenAI 欄。DeepSeek 是 OpenAI-compatible，差異見其章節。

---

## Prompt cache breakpoint 注入

適用 breakpoint provider（`BREAKPOINT_CACHE_PROVIDERS`：`anthropic`、`heyroute`、`kano_proxy`、`openrouter`）。

- `ContextBuilder` 放 BP1（system prompt）與 BP2（system-tier boot files），conversation tier 的兩個 breakpoint 放在上一個 user turn（`src/lincy/context/builder.py`）與本輪最新 user turn（`src/lincy/agent/responder.py`），細節見 [token-only-context-policy.md](token-only-context-policy.md)
- 所有 per-turn dynamic note（`current_local_time`、`[Timing Notice]`、`[Agent Notes]`、message-time common ground）只能附加在產生它的那一輪 user message，之後原樣保留，不得新增 system-tier message（見 `CLAUDE.md`「Prompt Cache 準則」）
- 啟用 `cache_ttl: 1h` 時，同一輪 prompt rebuild / tool loop 的 cache hit 應維持 90% 以上

---

## Usage Token 回收（non-streaming）

本專案只看 non-streaming 回應，不使用 streaming usage。

| Provider | Adapter 回收 prompt/completion/total | Adapter 回收 cache read/write | 缺值策略 |
|---|---|---|---|
| OpenAI / OpenRouter / LiteLLM（OpenAI-compatible） | 是 | 是（若有 `prompt_tokens_details`） | `usage=None` 時標記 unavailable |
| DeepSeek | 是 | read 來自 `prompt_cache_hit_tokens`，write 固定 0 | 同上 |
| Ollama（native `/api/chat`） | 是（`prompt_eval_count` / `eval_count`） | 否 | 欄位缺失時標記 unavailable |
| Anthropic / Heyroute / Kano Proxy | 是（prompt = input + cache_read + cache_creation；completion = output） | 是（`cache_read_input_tokens` / `cache_creation_input_tokens`） | `usage` 缺失時標記 unavailable |
| Gemini | 是（`promptTokenCount` / `candidatesTokenCount` / `totalTokenCount`） | 否 | `usageMetadata` 缺失時標記 unavailable |
