# 工作目錄結構

工作目錄由 `cfgs/agent.yaml` 的 `app.agent_os_dir` 指定，不在 repo 內。`uv run lincy init` 從 `src/lincy/workspace/templates/` 建立初始結構（`WorkspaceInitializer.create_structure()`），之後的版本升級靠 kernel migration（`src/lincy/workspace/migrations/`）。migration 只從 `BASELINE_VERSION`（目前 `0.87.1`）往上升級；kernel 版本低於 baseline（沒有 `kernel/info.yaml` 視同 `0.0.0`）時啟動直接報錯，見 [../host-runtime.md](../host-runtime.md)。

> 開發機上 `cfgs/agent.yaml` 的 `agent_os_dir` 指向正式工作區（iCloud 同步目錄）。跑 `init` / `check` / `start` 前先用 `cfgs/agent.override.yaml` 指到別處，見 [../local-config-override.md](../local-config-override.md)。

## 目錄樹

```
{agent_os_dir}/
├── kernel/                      # 系統核心，migration 管理
│   ├── info.yaml                # kernel 版本（version、updated）
│   ├── agents/{agent}/prompts/  # 各 agent 的 prompt：audio、brain、compactor、gui_manager、
│   │                            #   gui_worker、init、memory_editor、recall、vision、worker
│   └── builtin-skills/          # 內建 skill（index.md + {skill}/SKILL.md）
├── memory/                      # 可回憶的記憶，升級不覆蓋，只能經 memory_edit 寫入
│   ├── agent/
│   │   ├── index.md
│   │   ├── persona.md           # 身份、關係定位、情感邊界
│   │   ├── long-term.md         # 仍生效的規則、約定、重要記錄
│   │   ├── temp-memory.md       # 今日現況檔，整份改寫（見 ../memory-recall.md）
│   │   ├── artifacts.md         # artifacts/ 的可搜尋索引
│   │   └── identity/            # 自己的帳號與身份設定
│   ├── people/                  # 人物記憶（見 people-memory.md）
│   └── archive/
│       ├── temp-memory/         # 現況檔每日快照 YYYY-MM-DD.md
│       └── curation/            # curation 改寫前的原文快照（見 ../memory-curation.md）
├── personal-skills/             # 個人 skill package，不屬於 memory
│   ├── index.md                 # 由 runtime 依 SKILL.md frontmatter 重建
│   └── {skill}/SKILL.md
├── artifacts/                   # 檔案本體：files/、creations/
├── session/
│   ├── brain/{session_id}/      # meta.json、messages.jsonl、transcript.jsonl、requests/responses.jsonl
│   └── gui/                     # GUI 任務 session
├── state/                       # runtime 狀態，可重建，不屬於 memory
├── queue/                       # inbound queue：pending/、active/
├── cache/                       # apple_notes/、vision/、audio/
├── worker-notes/notes.md        # worker 共用筆記（見 ../worker-notes.md）
├── backups/                     # 升級前的 kernel/memory/personal-skills 備份、memory/ 定期 zip
└── tmp/
```

session 檔案格式見 [../session-debug-logs.md](../session-debug-logs.md)。`state/` 內的檔案（`shared_state.json`、`tasks.json`、`notes.json`、`contact_map.json`、`thread_registry.json`、`pinned_context.json`、`discord/`、`ui_events/` 等）各由對應功能文件說明。

## 各層規則

**kernel/**
- 由 migration 寫入，不要手改。改 prompt 或 builtin skill 時同步改 `src/lincy/workspace/templates/kernel/` 並新增 migration（規則見 `CLAUDE.md`）
- `init` 與每次 migration 後，`_prune_managed_prompt_duplicates()` 會刪掉 prompt 目錄裡的 Finder / iCloud 衝突副本（如 `system 2.md`）與 `.DS_Store`

**memory/**
- 寫入一律走 `memory_edit`；brain prompt 禁止 `write_file`、`edit_file`、shell 重導向寫 `memory/`
- `temp-memory.md` 的格式由 `memory/editor/service.py` 驗證，不合就整檔還原（細節見 [../memory-recall.md](../memory-recall.md)）
- `archive/` 是只寫一次的目的地，curation 不會整理它

**personal-skills/**
- 用一般檔案工具維護，不走 `memory_edit`
- `index.md` 不要手改，由 `rebuild_personal_skills_index()`（`src/lincy/skills/indexing.py`）重建

**artifacts/**
- 存檔案本體（附件、PDF、匯出、長篇創作）；搜尋入口寫在 `memory/agent/artifacts.md`
- 檔案會影響之後的行為時，另外更新 `long-term.md` 或 `people/`；之後要跟進就用 `schedule_action`

## 啟動載入

`ContextBuilder`（`src/lincy/context/builder.py`）在建 agent、resume、context refresh、overflow recovery 時呼叫 `reload_boot_files()`，從磁碟讀三組檔案：

| 來源 | 設定 | 注入方式 |
|------|------|---------|
| 核心規則 | `context.boot_files`（`persona.md`、`long-term.md`、兩份 skill index） | system 層的 `[Core Rules]` 區塊 |
| 背景參考 | `context.boot_files_as_tool`（`memory/agent/index.md`、`temp-memory.md`） | 合成 tool result `read_startup_context` |
| Pinned | `state/pinned_context.json` 登記的路徑（上限 8，`src/lincy/context/pinned_context.py`） | 合成 tool result `read_pinned_context` |

這些都屬於 prompt cache 前綴；內容沒變時不清 render cache。prompt cache 規則見 [../token-only-context-policy.md](../token-only-context-policy.md)。

## `index.md` 的兩種語義

檔名都是 `index.md`，行為依路徑區分（`src/lincy/memory/index_kind.py`）：

| 類型 | 路徑 | 格式 | 維護者 |
|------|------|------|-------|
| registry | 只有 `memory/people/index.md` | Markdown table | `src/lincy/workspace/people.py` |
| nav | 其他所有 `memory/**/index.md` | `- [name](path) — 描述` 清單 | `memory_edit` 建檔、刪檔時自動同步連結 |

nav index 的描述會併入 `memory_search` 的 BM25 token，描述寫得準搜尋才準。
