# Changelog

## [1.1.0] - 2026-11-29

### Fixed
- Electron 44 預設 sandbox=true 導致 preload 無法 `require('fs')`，改為修補 `dist/utils.js` 關閉 Hub 視窗 sandbox
- 補充 27 條 AGY 實際介面字串翻譯，中文化已於本機 AGY 2.36.0 驗證生效

### Added
- PyInstaller 單檔 EXE：`dist/AGY-zh-TW.exe`

## [1.0.0] - 2026-11-29

### Added
- GUI（CustomTkinter）：儀表板、詞庫管理、待翻譯、更新與修復、執行日誌、設定
- AGY 安裝路徑自動偵測（Windows / macOS / Linux）
- 版本指紋與更新偵測（app.asar、language_server.exe、Antigravity.exe）
- ASAR 讀寫器（Python，無 Node 依賴）
- 備份 / 原子寫入 / 自動回滾
- 執行期 DOM 翻譯器（preload）與原生選單 / 對話框鉤子（main）
- 本機未翻譯字串收集器（HTTP，僅 127.0.0.1 + token）
- 詞庫驗證（佔位符、快捷鍵、專有名詞保護）
- 可選 LLM 補翻（OpenAI 相容 API）
- 從 Chromium 快取解壓 UI bundle 並提取介面字串
- 356 條種子 zh-TW 詞庫
