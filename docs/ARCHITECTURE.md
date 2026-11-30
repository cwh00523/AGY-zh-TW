# 架構設計

## 為什麼不直接改 AGY 的 UI bundle？

AGY 的介面由 `language_server.exe` 內嵌／下載的 Web bundle 提供，且每次更新都會被覆蓋。
本工具改採「執行期注入」：

1. 在 `app.asar` 的 `dist/preload.js` 尾端附加一段極小的 bootstrap（標記 `AGY_ZH_TW_PATCH:v1`）。
2. Bootstrap 在執行期 `require` 使用者資料目錄下的 `runtime/translator.js`。
3. Translator 以 `MutationObserver` 掃描 DOM，只替換「詞庫精確命中」的文字節點與屬性。
4. 新字串透過本機收集器累積到「待翻譯」頁，可手動或 LLM 補翻。

## AGY 更新時如何時時匹配

- **版本指紋**：`core/detector.fingerprint()` 計算 `app.asar` SHA256、`language_server.exe` 雜湊/大小/mtime、AGY 版本號。
- **狀態判定**：`core/patcher.patch_state()` 比對目前 `app.asar` 與上次記錄的 patched/original 雜湊：
  - `patched`：目前就是上次套用的版本
  - `pristine`：目前是上次的原始版本
  - `needs_reapply`：AGY 已更新或檔案被覆蓋
- **增量比對**：`core/extractor` 從 Chromium 快取解壓 UI bundle，提取字串并与詞庫 diff，列出新增/未翻譯/孤兒詞條。
- **詞庫複用**：詞庫是資料，不寫死在程式碼；更新後只需重新套用 patch（ASAR 重建），詞庫自動沿用。
- **自動重套用**：設定中可開啟「AGY 更新後自動重新套用」，工具在 AGY 關閉時自動備份新原始檔並重建。

## 資料流

```
GUI -> core.patcher.apply_patch -> repack app.asar (preload/main bootstrap)
runtime/translator.js <- require <- preload (isolated world)
translator.js -> MutationObserver -> DOM 翻譯
translator.js -> POST 127.0.0.1:port/api/missing -> Collector -> pending.json -> GUI
GUI -> core.translator.Glossary -> data/glossary_zh_TW.json + runtime/glossary.runtime.json
```
