# eval/labels

`manual_counts.csv`：人工次數真值，由 Roy／組員填。**agent 不填真值**（brief §7、D10）；沒標註時 `scripts/eval_counts.py` 印 `MAE=TBD`。

| 欄位 | 說明 |
|---|---|
| video | 影片檔名（比對用 stem，需與 session `source.path_or_url` 的檔名 stem 相同） |
| exercise | `bicep_curl` / `squat` / `pushup` |
| t_start, t_end | 標註區間（秒），整支影片可留空 |
| true_reps | 人工數出的完整次數（整數；空白＝未標註，不計入） |
| annotator | 標註者 |
| notes | 備註 |

同影片多列（多段標註）→ `true_reps` 加總。
標註補上後一行重跑：`uv run python scripts/eval_counts.py`
