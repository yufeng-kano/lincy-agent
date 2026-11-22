# LINE Adapter（GUI-based）

讓 Lincy 透過 LINE Desktop 收發 LINE 訊息。

**狀態**：草稿

## 背景

LINE 沒有可用的個人帳號 API，只能操作 LINE Desktop。brain prompt 已有「LINE 頻道」段落（`kernel/agents/brain/prompts/system.md`），但 runtime 沒有 LINE adapter，目前只有 `console`、`gmail`、`discord`、`scheduler` 四個 adapter（`src/lincy/agent/adapters/`）。

## 與現有架構的接點

- adapter 實作 `ChannelAdapter` protocol（`src/lincy/agent/adapters/protocol.py`），由 `src/lincy/agent/build.py` 依 `channels.*` 設定註冊；收到的訊息以 `InboundMessage(channel="line", ...)` 進 queue
- 讀寫 LINE 都要動 GUI：直接呼叫 `GUIManager.execute_task(intent, app=...)`（`src/lincy/gui/manager.py`），不經 brain LLM
- GUI 任務由 `build.py` 建立的 `gui_lock` 序列化；adapter 必須拿同一把鎖，否則會和 brain 委派的 `gui_task` 搶滑鼠鍵盤
- GUI 後端是真實鍵鼠輸入、獨佔螢幕（見 [../gui-computer-use.md](../gui-computer-use.md)），每次讀寫都會打斷其他 GUI 任務，所以偵測新訊息要先用便宜的方法
- 主動聯繫的收件人由 ContactMap 反查（`src/lincy/agent/contact_map.py`）

## 待決定

- **新訊息偵測**：通知中心、Dock badge、AX 讀 LINE 視窗，三選一或組合；確認有新訊息才跑 GUI 任務讀內容
- **發送失敗**：重試次數、間隔、超過上限後怎麼保存與通知
- **讀取結果格式**：GUI 任務回報的發送者與內容如何轉成 `InboundMessage`，貼圖與圖片標記（brain prompt 已約定 `[sticker]`、`[image]`）
- **設定**：`channels.line` 的欄位（開關、輪詢間隔）

## 完成條件

- [ ] 偵測機制選定並實作
- [ ] 能讀取未讀訊息並推入 queue
- [ ] 能經 `send_message` 回覆與主動發送
- [ ] 發送失敗有重試與上限處理
- [ ] 與 brain 的 `gui_task` 透過 `gui_lock` 互斥
- [ ] 測試通過，`docs/dev/` 補上頻道文件
