# X2：規則在公開資料集上的準確度基準（ROY-610）

> 狀態：**程式與做法完成，真的數字還沒跑**。要等 ROY-609（X0）合併後，在有骨架快取的桌機上跑。
> 下面「結果」那一段由 `run.py` 產生；現在寫的「還沒跑」不是 0。

## 怎麼跑

```bash
uv run python experiments/X2_rule_baseline/run.py \
  --x0 ~/gc-mendeley/runs/x0 --cache-dir ~/gc-mendeley/runs/pose_cache
```

- 不加參數時讀 `$GC_RUNS_DIR/x0_mendeley/`（X0 的預設輸出）和底下的 `pose_cache/`。
- 只讀 X0 的 `manifest.csv`、`summary.json`、關鍵點快取（`pose_cache/<姿勢模型>/*.npz`）。
  不載入姿勢模型。快取裡沒有的影片記成「沒有快取」，不重算，也不計入 P／R／F1。
- 用影片檔名對快取（快取的 `meta.video_name`）。同名不只一支、或找不到時，加 `--root <資料集>`
  會改算影片的 sha256 去對。
- 輸出三樣：`results.json`（全部數字）；本檔「結果」那一段（兩個標記中間）；各動作的
  `src/groundedcoach/exercises/<動作>/calibration.json`。
- 最後一行印 `x2: digest=<sha256>`，是 `results.json` 的雜湊。跑兩次一樣，就是數字相同。
- 離線測試：`uv run pytest experiments/X2_rule_baseline -q`（假的快取，不需要資料集）。

## 資料與切分

- 資料：Mendeley「A Multi-View Raw Video Dataset of Seven Fitness Exercises with Good/Bad Form Labels」v3，
  CC BY 4.0，DOI [10.17632/kgbb3yn47p.3](https://doi.org/10.17632/kgbb3yn47p.3)。整理方式見
  `experiments/X0_mendeley/RESULT.md`。
- 標籤只有「整支影片好／壞」，沒有「哪一下、哪裡錯」。所以只量影片層級；**逐下的準確度：TBD**。
- train／test：直接用 X0 `manifest.csv` 的 `split` 欄。依受試者切（seed 609、test 30%），
  同一個人只在一邊。程式會檢查：同一人出現在兩邊就停。
- 動作：彎舉、深蹲有規則，照跑。**肩推、划船：TBD**，等 D12b、D12c 的規則做完再補跑
  （`run.py` 的 `PLUGIN` 改成對應的動作資料夾名即可）。

## 一支影片怎樣算壞（判定方式）

1. 重播期中的計次：快取的每一幀 → `frame_features` → `counter_feature` → `RepCounter`（hysteresis）。
   和 `pipeline.analyze_video` 是同一串函式，只差在姿勢來自快取。
2. 每一下用 `classify_view` 判視角，和產品一樣。規則的 `required_view` 不含這個視角，就不判這一下。
3. 只看「計入」的下。被狀態機退掉的下（`partial_range`、`too_fast` 等）不是動作錯誤，不進判定。
4. 一下裡任一條規則觸發，這一下就算「有問題」。觸發條件和 `rep_table.check_triggered` 一樣，含「或」條件。
5. **一支影片判壞**：至少數到 1 下，而且計入的下裡**至少一半**有問題。
   一半是事先定的，不校正。
6. 數不到任何一下的影片算「判好」，因為規則沒有說它壞。這種影片的支數另外列出來。
7. 壞是正類：P＝判壞的影片裡真的壞的比例；R＝真的壞的影片裡被判壞的比例。
8. 表上的「全判壞 F1」是不看影片、全部判壞時的 F1，當作基準線。資料集好、壞各半，所以這個值約 0.67。
   KPI 的 F1 ≥0.7 只比它高一點，**規則的 F1 要和這一欄比**，不能只看有沒有過 0.7。

## 校正怎麼做（只用 train）

- 可以調的門檻：每條規則的 `value`，加上「或」條件的 `value`（目前只有彎舉 `trunk_swing` 有）。
  不新增規則，也不改比較方向。
- 候選值：這個門檻的特徵在 train 計入的下裡的 0、5、10…100 百分位數，再加原值。
- 目標：train 受試者影片層級的 F1（全部視角合在一起，一條規則一個門檻）。
- 方法：每次只動一個門檻，挑 F1 最高的候選值；同分時挑離原值近的，再同分挑小的。
  照規則順序輪流調，最多 3 輪，沒有變動就停。沒有亂數，所以重跑結果一樣。
- 不校正的情況，保留原值和原狀態，理由寫在 `calibration.json` 的 `not_calibrated_reason`：
  - train 只有一種標籤。
  - 這個門檻在 train 有特徵值的下少於 10 下。
  - 調完之後，這個門檻怎麼調，train 的 F1 都一樣。這表示資料沒有提供這個門檻的資訊，
    不能把原值說成「校正過」。
- test 受試者的資料不進校正。離線測試 `test_test_split_does_not_change_calibration` 會檢查：
  只改 test 的資料時，`calibration.json` 一個位元都不變。

### `calibration.json` 長什麼樣子

每條規則一筆，欄位有：

- `value`：校正後的值。`value_before`：原值。
- `value_status`：有校正就是 `calibrated`，沒校正就維持原狀態。`value_status_before`：原狀態。
- `n_train_reps`。

有「或」條件的規則多一個 `or` 陣列，每一項的欄位相同，各自記狀態。
`rules.json` 不動，分析時也還不讀 `calibration.json`。這是 PM 12/11 定的（代 Boss）。
分析要改用校正值的話，另開票處理。

## 結果（run.py 產生）

<!-- X2:BEGIN run.py 產生，不要手改 -->

還沒跑。要等 ROY-609 合併，在有 X0 快取的機器上跑。

<!-- X2:END -->

## 「身體晃動」疑點：查到的原因

12/10 的情況：期中規則在 Boss 的彎舉影片上，每一下都標 `trunk_swing`（身體晃動）。
但有 4 下的角度只有 6.8–8.0 度，沒有超過 10 度的門檻。

**原因一：「或」條件觸發的，不是角度。**
`bicep_curl/rules.json` 的 `trunk_swing` 有兩個條件，任一個成立就觸發：

- 主條件：`trunk_swing_deg > 10`，軀幹角度的擺幅。
- 「或」條件：`shoulder_shift_norm > 0.10`，肩膀中點的水平移動。

判斷在 `counting/rep_table.py` 的 `check_triggered`：主條件不成立時，再看 `or` 裡的條件。
12/10 第 1 下的角度是 7.2 度，但 `shoulder_shift_norm` 是 0.12，超過 0.10，所以觸發
（`tests/fixtures/verifier/real_1210/`）。旗標本身照規則是對的。
錯的是說法：教練拿「7.2 度」當證據，但真正觸發的是肩膀位移。
這已經由 ROY-644（C7 門檻查核）擋下。

**原因二：身體沒動，`shoulder_shift_norm` 也會超過 0.10。** 它的算法
（`exercises/bicep_curl/features.py`）是先算每一幀的「肩中點 x ÷ 軀幹長」，再取這一下裡的最大減最小。
這樣算有兩個問題，離線測試在身體完全不動的合成姿勢上重現了：

| 情況（身體完全不動） | `trunk_swing_deg` | `shoulder_shift_norm` | 會不會觸發 |
|---|---:|---:|---|
| 都看得清楚 | 0.0 | 0.000 | 不會 |
| 遠側肩膀信心在 0.3 上下跳 | 2.9 | 0.247 | 會（靠「或」條件） |
| 髖的位置上下抖 ±4%，軀幹長跟著變 | 0.0 | 0.195 | 會（靠「或」條件） |

1. **肩膀一下看得到、一下看不到。** `FrameHelpers.point` 在兩邊肩膀都看得到時用中點，
   只看得到一邊時就用那一邊。斜角時兩肩差約半個軀幹長，所以肩中點會一下跳四分之一個軀幹長。
   側面和斜角正好最常擋住遠側肩膀，而 `trunk_swing` 只在這兩個視角判。
2. **除以的是軀幹長，不是位移。** 量的是「肩膀絕對位置 ÷ 軀幹長」的變化，所以軀幹長抖一點，
   數值就跟著變。變化量大約是「肩膀 x ÷ 軀幹長」× 軀幹長的相對變化，人站得越靠畫面右邊越敏感。
   姿勢模型抓髖的位置本來就會抖。

測試：`test_run.py` 的 `test_trunk_swing_or_fires_on_still_body_*`。

**在資料集上的佐證**：「結果」一段的 `trunk_swing` 拆解表，會在真的數字跑完後填上：
- 有多少下只靠「或」條件觸發，好、壞影片分開算。
- 這些下裡，有幾下肩膀可見性有跳。
- 有幾下改用「像素位移 ÷ 軀幹長中位數」就不會超過 0.10。

12/10 那支影片不在這台機器上，所以沒辦法逐幀確認是哪一個原因。這裡寫的是機制，加上資料集上的比例。

**這張票不改規則**（不新增規則、不改算法）。修正方向留給之後的票：
- 每一下記下實際觸發的是哪個條件（ROY-644 README 提到的 D2d）。
- 位移改成「像素位移 ÷ 軀幹長」。
- 肩中點固定用同一邊。

## 沒量到的（TBD）

- 逐下的準確度：資料集沒有逐下標籤。
- 肩推、划船：等 D12b、D12c。
- 上面表格裡 test 的好或壞影片少於 5 支的格子。

## 重跑兩次數字相同

**待補**（真的數字跑完後，貼兩次的 `x2: digest=` 那一行）。離線測試 `test_rerun_is_identical`
已經確認：同樣的輸入跑兩次，`results.json`、本檔、`calibration.json` 都一個位元不差。

## 機器、日期、commit

**待補**（真的數字跑完後填）。程式在 fenris-isaac 上寫，只跑了離線測試，slow 測試沒跑（這台沒有影片和模型）。
