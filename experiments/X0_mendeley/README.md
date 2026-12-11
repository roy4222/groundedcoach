# X0_mendeley

Mendeley 七動作資料集 → 可重跑的評估資料（ROY-609）。結果與重跑方式見 `RESULT.md`。

- `raw/`：最後一次全量 build 的輸出（清單、切分、每支影片、每一下、summary），沒有影片、縮圖或絕對路徑。
- `raw/review.csv`：50 下抽查。**review.csv 由 Claude 判斷，Boss 12/11 決定不做人工複核**（每列 note 以「AI判斷」開頭）。這不是人工標註。
- `rep_phase_check.py`：從骨架快取核對抽查那 50 下起點／中點／終點的膝角、肘角與髖高。
