# Brain System Prompt

Brain 的 system prompt 是 `kernel/agents/brain/prompts/system.md`，繁體中文撰寫。

| 位置 | 路徑 |
|------|------|
| 模板 | `src/lincy/workspace/templates/kernel/agents/brain/prompts/system.md` |
| 可選 fragment | `src/lincy/workspace/templates/kernel/agents/brain/prompts/fragments/*.md` |
| 部署 | `{agent_os_dir}/kernel/agents/brain/prompts/system.md` |

## 組裝

1. `WorkspaceManager.get_system_prompt("brain")` 讀原始檔
2. `{agent_os_dir}` 換成實際路徑（`src/lincy/agent/build.py`；`_reload_system_prompt()` 在 context refresh 時重做）
3. `BrainPromptPolicy`（`src/lincy/brain_prompt_policy.py`）經 `KernelPromptResolver`（`src/lincy/workspace/prompt_resolver.py`）處理 fragment placeholder：feature 開啟時換成 fragment 內容，關閉時換成空字串

| Placeholder | Fragment | Feature flag |
|-------------|----------|--------------|
| `{icloud_sync_awareness}` | `fragments/icloud-sync-awareness.md` | `features.icloud_sync_awareness.enabled` |
| `{send_message_batch_guidance}` | `fragments/send-message-batch-guidance.md` | `features.send_message_batch_guidance.enabled` |

system prompt 是 prompt cache 的第一段，內容必須靜態：時間、Timing Notice、common ground 等每輪資料由 `agent/turn_overlay.py` 附在當輪 user 訊息後面，不可寫進 system prompt（規則見 `CLAUDE.md`「Prompt Cache 準則」與 [../token-only-context-policy.md](../token-only-context-policy.md)）。

## 結構

章節由重要到次要排列，鐵則固定在最前面：

1. 鐵則（語言、時間判斷、路徑、索引紀律、寫入邊界、禁止幻覺、記憶格式、Skills-first、先判斷再行動）
2. 核心身份、環境（`{icloud_sync_awareness}` 插在這裡）
3. 啟動流程與 Message-Time Common Ground
4. 頻道與發話者識別（回應模型、`{send_message_batch_guidance}`、Gmail / LINE / Discord、陌生發話者）
5. 自動喚醒（`[STARTUP]`、`[HEARTBEAT]`、`[SCHEDULED]`、`[TASK DUE]`，見 [../heartbeat.md](../heartbeat.md)）
6. 觸發規則（衝突優先順序、A 記憶與認知、自我改進、鏈式排程、B 回憶與查詢、C 情緒與反思）
7. 每輪檢查（`temp-memory.md` 寫入規範、temp-memory 與 long-term 分流、artifacts 分流）
8. 時間記憶防護、People 資料夾、Skills 資料夾、今日現況檔、深層記憶寫入目標
9. 可用工具與各工具使用指引（`worker`、`agent_task`、`agent_note`、`memory_search`、`recall`、`memory_edit` 契約）
10. 行為準則

改之前用 `grep -n '^#' .../system.md` 看目前的章節，以檔案為準。

## 修改流程

1. 改模板；只在某些設定下才需要的規則，做成 fragment 檔加 placeholder，由 feature flag 控制，不要把 prompt 文字寫死在 Python
2. 新增 migration 部署到既有 workspace；動到 fragment 時，`system.md` 和 fragment 檔都要發
3. 牽涉到 runtime 行為時（工具結果格式、注入區塊名稱），同步改對應功能文件

注意：

- 新規則先找既有章節放，不要另開平行章節；prompt 已經很長，加規則前先看能不能合併或刪掉舊的
- prompt 裡提到的工具名、參數、結果前綴（如 `OK:` / `Error:`）、區塊名（如 `[Recall]`、`[Runtime Context]`）必須與程式碼一致
