# Memory 匯入（ChatGPT / Claude / LINE）

把使用者過去和其他 AI 或在 LINE 上的對話匯入，讓 Lincy 能回想起來。

**狀態**：草稿

## 背景

使用者可能有 ChatGPT、Claude 的對話匯出或 LINE 聊天紀錄，希望 Lincy 繼承這些記憶。

## 與現有架構的接點

- 原文回想由 recall 子代理負責，語料限定在 `memory/` 與 `session/brain/*/transcript.jsonl`（`src/lincy/tools/builtin/recall.py` 的 path guard），見 [../memory-recall.md](../memory-recall.md)
- 長期事實寫在 `memory/agent/long-term.md` 與 `memory/people/{user_id}/`，只能經 `memory_edit` 寫入
- 新的 CLI 子命令要加在 `src/lincy/host/cli.py`

## 待決定

- **匯入目的地**：原文轉成 recall 可搜尋的檔案（放哪個路徑、什麼格式），還是只讓 brain / worker 讀過後摘要寫進 `memory/`，或兩者都做
- **平台優先順序**：ChatGPT（JSON 匯出）、Claude（JSON 匯出）、LINE（文字匯出）
- **觸發方式**：CLI 子命令，或交給 worker 依 skill 處理
- **人物對應**：匯入內容裡的人如何對到 `memory/people/` 的 `user_id`

## 完成條件

- [ ] 匯入目的地與格式定案
- [ ] 至少一個平台的 importer
- [ ] 匯入後 recall 或 `memory_search` 找得到內容
- [ ] 測試通過
