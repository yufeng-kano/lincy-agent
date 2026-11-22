# Skill Runtime Governance

本文件定義 runtime 如何把 skill 從「提示建議」提升為「工具執行前置條件」。
實作在 `src/lincy/agent/skill_governance.py`（registry、preflight）與 `src/lincy/skills/`（frontmatter 解析、personal index）。

## 概覽

- Skill 是純知識單元，格式對齊跨平台 Agent Skills 標準（`SKILL.md` + YAML frontmatter）
- Governance 是 runtime 層的策略，定義在 `cfgs/agent.yaml`，與 skill 分離；skill 本身不知道自己被 govern
- 三層 skill root：builtin > personal > external

## Skill 格式

每個 skill 是獨立目錄，`SKILL.md` 是唯一入口：

```
skill-name/
├── SKILL.md              # 必要：frontmatter + 指示
├── scripts/              # 可選：可執行腳本
├── references/           # 可選：按需載入的參考文件
└── assets/               # 可選：模板、檔案
```

```yaml
---
name: skill-name          # 最多 64 字元；省略時用目錄名
description: "..."        # 最多 1024 字元；建議第三人稱
---
```

`SKILL.md` 讀不到、沒有有效 frontmatter 或驗證失敗 → 跳過該 skill 並 log warning。

## 三層 Skill Root

| 優先順序 | Root | 位置 | 用途 |
|---------|------|------|------|
| 1 | builtin | `{agent_os_dir}/kernel/builtin-skills/` | 系統內建，隨 kernel 升級（template 在 `src/lincy/workspace/templates/kernel/builtin-skills/`） |
| 2 | personal | `{agent_os_dir}/personal-skills/` | agent 自己學的 |
| 3 | external | `tools.skill_governance.external_skills_dir`（預設 `~/.agents/skills/`） | 生態系安裝（`npx skills add`） |

- 同名 skill：高優先順序贏，低優先順序跳過並 log warning
- external root 多掃一層子目錄（套件內可再包多個 skill）
- builtin / personal 的 `SKILL.md` 必須在 `agent_os_dir` 內，否則跳過

## 索引維護

- `kernel/builtin-skills/index.md`：由 kernel template 管理
- `personal-skills/index.md`：由 `rebuild_personal_skills_index()` 依各 skill frontmatter 重建
- external skills：不維護 `index.md`，直接掃描安裝目錄

`personal-skills/index.md` 的重建時機：

- workspace 初始化與 kernel migration 完成後（`workspace/initializer.py`）
- host validate stage，boot files 載入前（`host/stages.py`）
- runtime skill rescan 後（見下方 Hot Reload）

agent 不應手動編輯 `personal-skills/index.md`，只需維護各 skill 目錄內的 `SKILL.md` 與補充檔案。

## Governance 規則

```yaml
tools:
  skill_governance:
    external_skills_dir: "~/.agents/skills"
    rules:
      - skill: discord-messaging
        tool: send_message
        when:
          channel: discord
        enforcement: require_context
```

- `skill`：引用的 skill name
- `tool`：要治理的工具名
- `when`：工具參數精確比對（每個 key 都要相等）；空 dict 表示一律命中
- `enforcement`：只有 `require_context` 會觸發 preflight；`advisory` 目前不做任何事

Registry 載入時若 rule 引用的 skill 不存在 → log warning，不 crash（skill 可能稍後安裝）。

## Preflight 機制

掛點在 `responder.py` 的 tool loop（`_maybe_defer_tool_round_for_skills`），是唯一的 guide 注入路徑，不分 channel。
模型第一次要求受管工具時才注入 guide；沒有事前的 skill 預測步驟。

缺 prerequisite 時：

1. 該輪所有 tool calls 都不執行，各自回傳 deferral error tool result
2. 將 guide 內容以 synthetic assistant/tool pair（tool name `_load_skill_prerequisite`）加入 conversation
3. 既有 while-loop 自然再呼叫模型一次，由模型決定是否重送

### 已載入判定

掃描目前的 `Conversation`：

- 有 `_load_skill_prerequisite` 的 call + result → 已載入
- 模型透過 `read_file` 讀過該 skill 的 `SKILL.md` 且有 result → 已載入
- 這些訊息被 compact 掉後 → 下次受管工具出現時重新注入

## Hot Reload

由 `context.skill_rescan` 控制，預設與目前設定都是 `false`。
關閉的原因：rescan 會重建 personal index 並 reload boot files，改動 prompt prefix 造成 cache miss。

開啟時，每則 inbound 處理前比對所有 root 下 `SKILL.md` 的 mtime：

- 有新增、刪除或修改 → 重新載入 registry、重建 personal index、reload boot files
- 不使用 filesystem watcher

關閉時，skill 變動要等下次 host 啟動才生效。

## 邊界

- 保證的是「執行前，本輪上下文已看過 guide」
- 不保證每輪都重新呼叫 `read_file`
