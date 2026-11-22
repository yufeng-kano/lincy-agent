# LLM Provider 自治架構準則

本文件定義 LLM provider 整合的設計邊界，避免把 provider 差異塞進共用層。API 事實見 [provider-api-spec.md](provider-api-spec.md)。

## 核心原則

### 1. 先 API 事實，後抽象

先確認各 provider 的官方 API 格式、限制、模型/版本差異，再決定 YAML schema 與程式抽象。

禁止做法：
- 用現有程式碼或舊 YAML 反推 API 規格
- 為了統一格式而扭曲 provider 真實 API

### 2. 統一 client 介面，不統一 provider config 格式

統一的是呼叫介面（`chat`、`chat_with_tools`），不是所有 provider 的 YAML 與 payload。

- 各 provider 可使用不同的 reasoning/thinking 設定欄位
- 共用層不定義「通用 reasoning 值集合」來限制所有 provider
- 一個 concrete client 只對應一種 provider API format；provider 同時有 native 與 compat 路徑時，拆成不同 client/config

### 3. provider-specific 邏輯回到 provider 自己

放在各 provider config/client：
- reasoning/thinking 驗證規則
- payload 映射與欄位命名
- provider-specific override/escape hatch
- 能力差異（vision、audio、thinking 限制等）

不放在共用層（factory 或中央 reasoning 模組）：
- `isinstance` chain 判斷各 provider 規則
- provider payload 格式轉換
- provider-specific precedence（如 OpenRouter effort vs max_tokens）

### 4. factory 只做共通流程

`src/lincy/llm/factory.py` 只做 request timeout override 與 retry wrapper，然後呼叫 `config.create_client(**provider_kwargs)`。

factory 不 import 各 provider、不解讀 provider kwargs、不做 feature routing。各 provider 的 `create_client()` 明確宣告接受哪些 kwargs，不支援的 kwarg 直接 `TypeError`。

### 5. runtime feature 放在組裝層，不放進 provider YAML

runtime policy（例如 cache retention 這類請求路由）不是靜態模型設定。

- routing 放在組裝層 `src/lincy/agent/build.py`
- 只有需要的 provider 才收到該 runtime kwarg（例如只有 `OpenAIConfig` 收到 `prompt_cache_retention`）
- 不把 runtime feature 塞進 `cfgs/llm/*` provider profile
- 可調 policy 放 app-level config，由組裝層讀取

## 分層責任

| 位置 | 責任 |
|---|---|
| `src/lincy/core/provider_schema.py` | 每個 provider 一個 config class，各自擁有 reasoning/thinking 欄位、`validate_reasoning()`、`get_vision()` / `get_audio()`、`create_client()`；沒有跨 provider 的中央分發 |
| `src/lincy/llm/providers/*.py` | 各 provider 的 payload 映射、request/response 差異處理、adapter 規則與已知限制註解 |
| `src/lincy/llm/factory.py` | provider-agnostic 建立流程，timeout / retry 包裝 |
| `src/lincy/llm/agent_factory.py` | 依 `llm` + `llm_fallbacks` 組出 failover chain |
| `src/lincy/agent/build.py` | app-level policy 與 runtime kwargs 路由；允許最小限度的 provider-aware 判斷，但不直接組 payload |

## Agent-level LLM fallback

- `llm_fallbacks` 屬於 agent 組裝層，不屬於 provider config。chain 由 `create_agent_client()` 包成 `FailoverLLMClient`（`src/lincy/llm/failover.py`），不塞進單一 provider client 或 factory
- 有 fallback 時，非最後一個 candidate 的 `rate_limit_retries` 設為 0，429 立即切下一個，不耗盡重試預算
- 切換條件只限 transient、429，以及錯誤訊息符合 rate limit / quota / capacity / overloaded / subscription / upgrade access 類 pattern 的 provider-api 錯誤。不拿來掩蓋 request-format 或 context 問題；一般 auth / payload 錯誤不切換
- cooldown 以 provider + base_url + API key 為 key（`llm_failover_key()`，同帳號不同模型共用；API key 只以短 digest 表示，key 不含明文），有 `Retry-After` 時取較大值
- 有簽名的 thinking 只在產生它的 candidate 上有效。送出前依 `Message.reasoning_origin` 剝掉其他 candidate（或 Kano Proxy 回報的其他 upstream）產生的 `reasoning_details`；簽名類 400 則剝掉全部 thinking 重送一次
- `use_own_vision_ability: true` 時只要求 primary `llm` 具 vision，fallback 可混用。當前 prefer 的 candidate 有 vision 就走 own-vision，沒有就走 vision sub-agent。prompt 已含 image（或 audio）parts 時，failover 會跳過不支援的 candidate

## 呼叫期間的 session

對話／任務進入點以 `src/lincy/llm/session.py` 的 `llm_session(agent, session_id)` 建立呼叫範圍。`ContextVar` 讓重試沿用識別、巢狀子任務結束後恢復父層，並隔離並行任務。

provider adapter 自行把識別映射成 API 欄位。不把 session 塞進 YAML、message 內容或可變的共用 client 屬性。Kano Proxy 的規則見 [provider-api-spec.md](provider-api-spec.md)「對話與任務的快取識別」。

## 文件同步規則

provider 行為或 adapter 規則變更時：
1. 先更新 [provider-api-spec.md](provider-api-spec.md)，區分「官方 API 事實 / 本專案 adapter 規則 / 實測逆向資訊」
2. 再修改程式碼
3. 架構邊界調整時，更新本文件

## 常見反模式

- 在共用層建立 `ReasoningConfig` 後硬套所有 provider
- 在 factory 增加 provider-specific `if/elif` 或 `isinstance` 分支
- 把 runtime feature 塞進 provider YAML profile
- 對不支援的 provider kwargs 做 silent ignore
