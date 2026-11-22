# 人物記憶（`memory/people/`）

每個人一個資料夾，存 agent 對這個人的認知。實作在 `src/lincy/workspace/people.py`，brain 端的寫入規則在 brain prompt「People 資料夾」章節。

## 結構

```
memory/people/
├── index.md              # registry：所有人的名錄
├── {user_id}/            # 使用者
│   ├── index.md          # nav：連到 basic-info.md 與子檔案
│   ├── basic-info.md     # 摘要
│   └── {topic}.md        # 詳細主題（health.md、schedule.md 等）
└── {pinyin}/             # 第三方人物，資料夾名用小寫拼音加連字號
    ├── index.md
    └── basic-info.md
```

## 啟動時的使用者

`lincy start` / `lincy check` 從 `.env`（或環境變數）的 `CHAT_AGENT_USER` 取使用者（`src/lincy/host/stages.py`），缺少就報錯退出：

1. `resolve_user_selector()`：值符合 `^[a-z][a-z0-9_-]{0,31}$` 就直接當 `user_id`；否則比對 registry 的 `display_name` 與 `aliases`（不分大小寫），都沒有就由 `generate_user_id()` 從名稱產生新 id。每次都會更新該列的 `last_seen`
2. `ensure_user_memory_file()`：`{user_id}/basic-info.md` 不存在時建立空白模板，並建立只含 `basic-info` 連結的 `index.md`

`basic-info.md` 不在 `context.boot_files` 裡；brain 用 `pin_context` 釘選後才每輪載入（登記在 `state/pinned_context.json`，見 [architecture.md](architecture.md)「啟動載入」）。

## `people/index.md`（registry）

```markdown
| user_id | display_name | aliases | last_seen |
|---------|--------------|---------|-----------|
| alice | Alice |  | 2026-01-28 |
```

- 由 `load_people_index()` / `save_people_index()` 讀寫，寫入時輸出固定格式
- `memory_edit` 的通用 index 維護不碰這個檔；`memory_edit` 寫到 `memory/people/{user_id}/...` 後，`memory/editor/service.py` 呼叫 `sync_people_index_entry()` 依檔案系統狀態新增、更新或移除該列

## `{user_id}/` 內容規則

- `index.md` 是 nav index，新增或刪除子檔案時由 `memory_edit` 自動同步連結
- `basic-info.md` 記目前的理解，不是日誌：過時資訊直接改或刪；推論標 `[觀察]`，不確定標 `待確認`
- 單一主題累積到約 6-8 條細節、或跨多日反覆更新、或 `basic-info.md` 接近 120 行時，拆成子檔案，`basic-info.md` 留摘要（經驗值，寫在 brain prompt）
- 第三方人物要有明確名字加至少一項持續性屬性才建檔；泛稱（「我同學」）不建
