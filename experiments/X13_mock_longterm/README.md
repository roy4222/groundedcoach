# X13 mock 長期資料：撐不撐得起每週分析頁

結果在 [RESULT.md](RESULT.md)。

## 回答什麼

真實使用者到 12/18 只會有幾筆紀錄，每週分析頁要靠 mock 資料展示。這個實驗看：3 位示範使用者 × 4 週的 mock 資料，經過真的 API（`/api/users/{id}/sessions`、`/weekly`）回來的內容，夠不夠畫出每週分析頁，回應時間多少，還缺什麼。

## 重跑

```bash
uv run python experiments/X13_mock_longterm/run.py --seed 7 --weeks 4 --n 50
```

- mock 的最後一天是今天（API 的週範圍跟著今天），所以不同天跑，日期和數字會跟著移；要只重現資料本身，用 `python -m groundedcoach.store.mockgen ... --end <日期>`。
- 只在 127.0.0.1 的隨機埠開 API，跑完只停自己開的那個程序；資料寫在暫存資料夾，跑完刪掉。
- 不呼叫任何模型、不需要金鑰。

## 不回答什麼

- 使用者有沒有進步：數字是編的（每份都標 mock），不能當成效的證據。
- Pi 5 上的回應時間：這次只在開發機量。
