# Lincy

像是真人的 AI 夥伴。

## 環境需求

- macOS only：GUI、Calendar / Reminders / Notes / Photos / Mail 工具透過 pyobjc（ApplicationServices、Quartz、Cocoa、EventKit、Photos）與 JXA 呼叫系統 API
- Python 3.12，用 [uv](https://docs.astral.sh/uv/) 管理
- `git`、`uv`、`bun`、`node`：啟動前的環境檢查會確認它們存在（`bun` / `node` 用來 build web dashboard，`git` / `uv` 用於升級）

## 快速開始

```bash
uv sync
cp .env.example .env          # 設定 CHAT_AGENT_USER 與需要的 API key
uv run lincy init             # 第一次：建立工作目錄
uv run lincy start            # 前景執行 agent 與 web dashboard
```

開發機注意：`cfgs/agent.yaml` 的 `app.agent_os_dir` 指向正式工作區（iCloud 同步目錄），`init` / `check` / `start` 都會寫入它（包含套用 kernel migration）。在開發機執行前，先在 `cfgs/agent.override.yaml` 把 `agent_os_dir` 指到別處，見 [docs/dev/local-config-override.md](docs/dev/local-config-override.md)。

`lincy` 是單一程序：agent 與 web dashboard（預設 `http://127.0.0.1:9002`，位址在 `app.server`）一起跑，web dashboard 過期時啟動前會先重新 build。使用者從 `.env` 的 `CHAT_AGENT_USER` 讀取，缺少就報錯退出。

## 指令

```bash
uv run lincy start [--new | --resume ID]   # 前景執行；--new 開新 session，--resume 接續指定 session
uv run lincy check                          # 驗證設定、工作目錄與組裝，不啟動
uv run lincy status                         # state、pid、session、git sha、升級狀態
uv run lincy stop                           # graceful shutdown
uv run lincy upgrade                        # 對執行中的 agent：git pull → uv sync → web UI build → check，通過才重啟，失敗自動 rollback；working tree 必須乾淨
uv run lincy service install                # 註冊 launchd LaunchAgent（開機啟動、crash 重啟）；另有 uninstall / start / status
```

設計細節見 [docs/dev/host-runtime.md](docs/dev/host-runtime.md)。

第一次使用 macOS 原生 app 工具前，可以先觸發系統授權視窗（只讀少量 metadata，不改資料、不寄信）：

```bash
uv run permissions-warmup          # 依序觸發授權
uv run permissions-warmup --list   # 只列出會觸發哪些 app
```

## 設定

- Agent runtime：`cfgs/agent.yaml`；本機覆蓋用 `cfgs/agent.override.yaml`（範本 `cfgs/agent.override.yaml.example`）
- LLM profile：`cfgs/llm/{anthropic,kano-proxy,ollama,openai,openrouter}/`
- API key 與帳號憑證：`.env`（範本 `.env.example`）；Gmail 設定見 [docs/dev/gmail-oauth-setup.md](docs/dev/gmail-oauth-setup.md)

## 開發

```bash
uv run pytest
uv run ruff check
```

開發文件從 [docs/dev/index.md](docs/dev/index.md) 開始。
