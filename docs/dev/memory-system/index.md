# 記憶系統

Agent 工作目錄（`app.agent_os_dir`）的資料分層、brain system prompt、人物記憶與每日維護。改動記憶相關程式碼或 kernel 模板前先讀這裡。

## 文件列表

| 文件 | 說明 |
|------|------|
| [architecture.md](architecture.md) | 工作目錄結構、各層職責、啟動載入（boot files / pinned context）、`index.md` 兩種語義 |
| [system-prompt.md](system-prompt.md) | Brain system prompt 的位置、結構、placeholder 與 fragment、修改流程 |
| [people-memory.md](people-memory.md) | `memory/people/`：使用者與第三方人物的資料夾、registry 與 nav index |
| [maintenance.md](maintenance.md) | 每日維護順序、`memory_search` BM25 檢索 |

相關功能文件：

- [../memory-recall.md](../memory-recall.md)：今日現況檔 `temp-memory.md`、recall 子代理
- [../memory-curation.md](../memory-curation.md)：記憶檔字元預算與 worker 濃縮
- [../skill-runtime-governance.md](../skill-runtime-governance.md)：`personal-skills/` 與 skill 索引

## 原則

- `memory/` 只能經 `memory_edit` 寫入（brain 送 instruction，`memory_editor` 子代理規劃 operations，`src/lincy/memory/editor/apply.py` 套用，失敗整個 request 回滾）
- 不用向量檢索：定位檔案用 `memory_search`（BM25），回想過去原文用 recall 子代理（grep `memory/` 與 transcript）
- 每層資料夾以 `index.md` 導覽，連結由 `memory_edit` 自動維護
