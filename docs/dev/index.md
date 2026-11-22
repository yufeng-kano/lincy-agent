# 開發文件索引

依任務載入相關文件。新增或修改文件前先讀 [doc-guide.md](doc-guide.md)。沒有明確任務時，看 [task/index.md](task/index.md) 的待辦。

## 文件列表

| 文件 | 說明 |
|------|------|
| [doc-guide.md](doc-guide.md) | 文件撰寫規範：放哪裡、寫什麼、索引一致性 |
| [goals.md](goals.md) | 專案目標：想做出什麼樣的 AI 夥伴 |
| [host-runtime.md](host-runtime.md) | 單一 `lincy` 程序：host/agent/channels 分層、validate/build/run/web 四階段、`AgentHandle`、control API、手動升級與 rollback、kernel migration baseline、launchd |
| [local-config-override.md](local-config-override.md) | `cfgs/agent.override.yaml` 本機設定覆蓋：合併規則、統一讀取路徑 |
| [provider-architecture.md](provider-architecture.md) | LLM Provider 自治架構準則（config/client/factory 邊界） |
| [provider-api-spec.md](provider-api-spec.md) | LLM Provider API 規格盤點、Kano Proxy 各 agent 的快取 session 生命週期 |
| [token-only-context-policy.md](token-only-context-policy.md) | Token-only 上下文策略（prompt cache 前綴、soft limit、usage 缺值、overflow fallback、顯示口徑） |
| [session-debug-logs.md](session-debug-logs.md) | Brain session 診斷檔案格式：failover 實際服務者、plain chat usage、dangling tool call 修補、transcript 保留期、各 client 掛點 |
| [skill-runtime-governance.md](skill-runtime-governance.md) | Skill runtime 治理：`SKILL.md` frontmatter、三層 skill root、索引維護、governance 規則與 tool preflight |
| [heartbeat.md](heartbeat.md) | 自主喚醒系統（Heartbeat + Scheduled Actions） |
| [agent-task-system.md](agent-task-system.md) | Agent Task System（結構化待辦、recurrence、`[TASK DUE]` 與 heartbeat 注入）與 Agent Note（即時狀態 key-value、`[Agent Notes]` delta 注入、trigger 提醒） |
| [inbound-preempt.md](inbound-preempt.md) | 同一對話的新訊息併入進行中的 turn：取消待執行 tool call、從 queue 取訊息接續、scope 規則、每輪上限 |
| [brain-worker-delegation.md](brain-worker-delegation.md) | Brain 無 shell 工具：per-agent `excluded_tools` 機制、任務單規則、worker fail-closed 協定 |
| [worker-notes.md](worker-notes.md) | Worker 自由格式共用筆記：任務開頭注入、`worker_note` 補記、超過閾值由 compactor 壓縮 |
| [memory-curation.md](memory-curation.md) | 記憶檔案自動化重量管理（字元預算警告、超標佇列、worker 原地濃縮或拆檔、現況檔每日快照）與對話 compaction 兩層架構（compactor agent / local） |
| [memory-recall.md](memory-recall.md) | Memory Recall：`temp-memory.md` 今日現況檔（整份改寫、狀態債）、recall 子代理（Haiku + grep 記憶檔與 `transcript.jsonl`）、`[Recall]` 預抓、`recall` 工具、transcript 與 debug dump 保留期 |
| [discord-channels.md](discord-channels.md) | Discord 頻道收聽：registry 與 cursor、`all` / `mention_only` / `mute`、第一次被 tag 登記、被 tag 補抓前文、巡看、重啟 catch-up 與 backfill、`discord_listen` 由 agent 自己決定 |
| [gmail-oauth-setup.md](gmail-oauth-setup.md) | Gmail adapter 的 OAuth2 設定：Google Cloud 專案、refresh token、`.env`、故障排除 |
| [audio-read.md](audio-read.md) | Audio Read：語音訊息交給 audio 子代理（`read_audio_by_subagent`）、`ContentPart` audio、provider 映射與拒絕規則、kano-proxy `/openai/v1` 路由、Discord 自動提示 |
| [macos-app-tools.md](macos-app-tools.md) | macOS 原生個人資料工具：Calendar / Reminders / Notes / Photos / Mail 的 tool 設計與使用規則 |
| [gui-computer-use.md](gui-computer-use.md) | GUI Computer Use：pyobjc 原生後端（AX 樹 + 截圖 + 真實鍵鼠）、state 格式與座標、loop 治理與 PAUSED 續跑、權限與部署 |
| [web-dashboard.md](web-dashboard.md) | Web Dashboard：`src/lincy/web` + `src/web_ui` 架構、API、Agent 頁、前端設計、注意事項 |

## 子資料夾

| 資料夾 | 說明 |
|--------|------|
| [memory-system/](memory-system/index.md) | 記憶系統：工作目錄結構、brain system prompt、人物記憶、每日維護與 BM25 檢索 |
| [task/](task/index.md) | 專案待辦與任務文件模板 |
