# 本機設定覆蓋（agent.override.yaml）

`cfgs/agent.override.yaml` 讓你在本機調整設定（換 brain / fallback model、關掉某個 channel 等），不必修改受 git 控制的 `cfgs/agent.yaml`。`.gitignore` 以 `cfgs/**/*.override.yaml` 忽略它。

## 使用

```bash
cp cfgs/agent.override.yaml.example cfgs/agent.override.yaml
```

檔案不存在時完全不影響行為。

```yaml
# cfgs/agent.override.yaml
agents:
  brain:
    llm: cfgs/llm/kano-proxy/worker.yaml
    llm_fallbacks:
      - cfgs/llm/anthropic/claude-opus-5/thinking.yaml
```

套用時啟動 log 會列出被覆蓋的路徑：

```
INFO: Applied agent.override.yaml: agents.brain.llm, agents.brain.llm_fallbacks
```

## 合併規則

| 型別 | 行為 |
|------|------|
| dict | 遞迴合併；未提及的 key 保留 `agent.yaml` 的值 |
| list | 整份取代（要清空就寫 `[]`） |
| scalar | 取代 |

list 不做元素級合併：`llm_fallbacks`、`boot_files` 這類欄位做 append 的語義無法預期，一律寫出完整清單。

合併在 `load_raw_agent_config()`（`src/lincy/core/config.py`）內完成，發生在解析 LLM 路徑**之前**。此時兩邊的 `llm` 都還是字串路徑，不會出現 dict 蓋字串的髒合併。

## 邊界

- 合併後的設定以 schema 的 `extra="forbid"` 驗證：override 打錯 key 會在啟動（或 `lincy check`）時報錯，不會 silent ignore
- 已從 schema 移除的 key 列在 `_RETIRED_CONFIG_PATHS`，讀取時丟棄並印 warning。原因是 `load_config()` 在 kernel migration 之前跑，而 `cfgs/agent.override.yaml` 不在 migrator 掃描範圍內
- 不支援「刪除 key」語義（沒有 null sentinel）
- **不覆蓋 `cfgs/llm/**`**。本機要用不同的 provider profile，就在 `cfgs/llm/` 下自建檔案再由 override 指過去；多一層 provider config override 只會讓實際生效值難以追查。本機 profile 命名為 `*.override.yaml`（如 `cfgs/llm/kano-proxy/brain.override.yaml`），同一條 `.gitignore` 規則會忽略
- **不放 API key**，key 一律走 `.env`

## 讀取路徑

所有 `agent.yaml` 讀取者都走 `load_raw_agent_config()`，避免 agent 程序與周邊工具對同一個值（如 `app.agent_os_dir`、`app.timezone`）看法不一致：

- `load_config()` / `load_app_timezone()`（`src/lincy/core/config.py`）
- CLI 取 web server 位址（`src/lincy/host/cli.py` 的 `_base_url()`）

Web dashboard 不另外讀 yaml，直接用 host 已載入的 `AppConfig`（`WebSettings.from_config(config)`）。

## 測試

要斷言「repo 預設值」的測試用 `load_config("agent.yaml", apply_override=False)`，避免本機 override 汙染結果。
