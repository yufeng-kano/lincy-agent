# GUI 原生輸入後端：真機回歸

pyobjc 原生後端（AX 樹 + 截圖 + 真實鍵鼠，`src/lincy/gui/`）已實作並通過單元測試，剩下在 lincy 主機上的真機回歸。

**狀態**：進行中（待真機回歸）

## 背景

後端的架構、工具面、loop 治理、設定與權限見 [../gui-computer-use.md](../gui-computer-use.md)。單元測試只餵假資料，從沒送過任何真實 CGEvent，以下行為只能在真機確認。

## 尚未驗證的風險

- 開檔面板等其他程序的 UI 能否經 outside-focus 子樹看見（`ax.build_snapshot`）；開發機上 systemwide focus 查詢對 Firefox 回 -25204，只有假資料測過
- `TISSelectInputSource` 從背景執行緒呼叫是否生效
- scroll 方向與系統「自然捲動」設定的關係
- `maximize_window` 對會限制視窗尺寸的 app
- `activateWithOptions_` 在新版 macOS 是否真的把 app 帶到前景
- Chrome 大頁面的 AX 樹品質與耗時
- 點擊、拖曳、捲動、打字、按鍵的實際效果

## 步驟

1. 在 lincy 主機以 launchd 服務身分確認權限（Accessibility、Screen Recording）
2. 依 [../gui-computer-use.md](../gui-computer-use.md)「真機回歸清單」逐項執行，第一項是開檔面板的 smoke：`uv run python -m lincy.gui.smoke`
3. 發現問題就修 `src/lincy/gui/` 並補測試，kernel prompt 有改就附 migration

## 完成條件

- [ ] `gui-computer-use.md` 的真機回歸清單全部通過
- [ ] 回歸發現的問題已修正
- [ ] 本任務檔刪除，`gui-computer-use.md` 移除「待執行」字樣
