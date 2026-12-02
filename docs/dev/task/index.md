# 任務索引

專案待辦。開始工作前先看這裡；「任務」「待辦」「進度」指的是這份清單。

## 任務列表

| 文件 | 說明 | 狀態 |
|------|------|------|
| [gui-native-input-backend.md](gui-native-input-backend.md) | GUI 原生輸入後端的真機回歸 | 進行中（待真機回歸） |
| [memory-import.md](memory-import.md) | 匯入 ChatGPT / Claude / LINE 對話歷史 | 草稿 |
| [mail-awareness-pipeline.md](mail-awareness-pipeline.md) | 郵件流程改版：brain 掌握事情，worker 分類與整理 | 進行中（待影子試跑） |

## 流程

- **建立**：依 [template.md](template.md) 建立 `docs/dev/task/{kebab-case}.md`，加進上表。建立任務的 session 只寫文件，不馬上執行
- **執行**：草稿不可執行，先補成「完成規劃」
- **完成**：完成條件全部勾選後，把長期有用的內容（架構、設定、限制）寫進對應的功能文件，然後刪除任務檔並從上表移除。git 歷史就是歸檔
