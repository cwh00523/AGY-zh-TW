# 維護流程：AGY 發布新版本時

1. **偵測**：啟動工具，儀表板自動比對 `app.asar` 雜湊。若顯示「需要重新套用」，代表 AGY 已更新。
2. **關閉 AGY**：完全關閉 Antigravity（確認工作管理員無 language_server）。
3. **重新套用**：按「檢查更新 / 重新套用」或「重新套用」。工具會：
   - 建立新備份（新版本的原始 app.asar）
   - 重建 app.asar（注入 bootstrap）
   - 同步詞庫與執行期檔案
4. **驗證**：啟動 AGY，確認介面已翻譯且無異常；若啟動失敗，按「還原英文」回滾。
5. **補詞**：瀏覽新版介面，「待翻譯」頁會累積新字串；可手動翻譯或用 LLM 補翻，再按「同步詞庫」。
6. **詞庫匯出**：定期匯出詞庫 JSON 備份，避免遺失。

## 開發測試

```bash
python -m pytest tests/ -q
python cli.py apply --dry-run
python cli.py scan --bundles 2
node --check runtime/translator.js
```

## 版本紀錄

每次 AGY 更新後，建議在 `CHANGELOG.md` 追加「AGY x.y.z 相容性驗證」紀錄。
