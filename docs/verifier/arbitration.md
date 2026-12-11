# 規則 × 決策模型的交叉查核（C8）

ROY-683（D6b4）。同一下、同一條規則：規則有沒有旗標，決策模型選了什麼、機率多少；兩邊一致、機率夠高才講，對不上就寫「無法判斷」。

- 程式：`src/groundedcoach/verifier/checks/c8_cross_model.py`（查核項）、`verifier/arbitration.py`（裁定）、`verifier/settings.py`（門檻）。
- 表的正本是 `src/groundedcoach/verifier/arbitration_table.json`。下面「裁定表」一節由它產生，**不要手改**：改表後跑 `uv run python -m groundedcoach.verifier.arbitration --write`。`tests/verifier/test_cross_model.py` 會比對兩邊，只改文件不改表會紅。

## 兩邊各自怎麼看

**規則**（每一下的數據列）：

- 有 `rule_checks`（C1 合約）時看那條規則的 `status`：flagged＝有旗標、ok＝沒旗標、unobservable＝不適用。
- 沒有 `rule_checks`（期中格式）時：這一下的 `view` 不在規則的 `required_view` 裡＝不適用（期中 `counting/rep_table.py:111` 這時根本不評這條規則）；否則看 `flags` 有沒有這條規則。

**決策模型**（`CheckContext.judge_results`：Form Judge `judge_ask_rep` 回的結果；C1 合約範例的形狀也認）：

1. 找不到對到這條規則的題目結果（模型沒問這條，例「下放太快」）⇒ 沒有結果。
2. 有對到的題目時，同一下的可見性題沒過 ⇒ 看不到。可見性題的認法和 Form Judge 一樣：是非題、不對到規則（或結果寫 `kind` 是 visibility）。
3. 這題 `judgeable` 是 false：看 `reason`（表下「不可判的原因」）。看不到（`not_visible`）⇒ 看不到；逾時、出錯、回傳格式不對、這個角度沒問 ⇒ 沒有結果，只靠規則。合約範例的 `status` 不是 ok 也算沒有結果。
4. 選了「看不出來」的選項 ⇒ 看不到；選項不在對照表裡、被選項目沒有機率 ⇒ 沒有結果。
5. 只用**被選項目的機率**（`probabilities[choice]`），不用 `confidence` 欄。這是「模型回傳的選項機率」，不是校準過的機率。
   - 選「有」的選項：機率 ≥ 高門檻 ⇒ 有。
   - 選「沒有」的選項：機率 ≥ 1 − 低門檻 ⇒ 沒有（換成「有這個問題」的機率就是 ≤ 低門檻）。
   - 其他 ⇒ 沒把握。預設兩個門檻下，被選項目的機率都要 ≥ 0.7。

題目對到哪條規則：看題庫的 `maps_to_rule`。`judge_results` 可以是 `{"results": [...], "questions": [...]}`，直接帶題目清單；沒帶時用 D4 的 `load_standards` 讀 `<GC_EXERCISES_DIR>/<動作>/` 的題庫（不合格會報錯，和 Form Judge 一樣）；題庫沒列的題號，和規則 id 同名就算對到。一條規則對到多題時，取第一題讀得出說法的（沒有結果的往後找）。

選項怎麼當成有／沒有：彎舉題庫寫明規則觸發 ⇔ 模型答 `large`（`docs/standards/bicep_curl.md`），`slight` 在規則門檻以下，所以當成沒有。

## 怎麼定案

- 句子 evidence 引用到的每一下各查一次，取最嚴重的一下（順序見表下）。
- 能講（一致、或模型沒有結果只靠規則）⇒ C8 沒意見，繼續往下查。
- 不能講 ⇒ C8 回裁定、說明、原因代碼。說明裡有規則的值與模型的機率、門檻。
- 模型逾時或沒有結果 ⇒ 只靠規則（狀態 `no_model_result`，根據 `rule`），報告要標明沒有模型根據；不會因為模型掛掉就全部變無法判斷。
- 每一下的根據（`CrossCheck.basis()`）：`kind`（both／rule／none）、`rule`（rule_id、特徵、比較、門檻、值）、`model`（題號、選項、各選項機率、被選項目的機率、門檻）。給報告每句的 basis 與 D6b5 的檢查清單用。

## 門檻

`GC_XCHECK_HIGH`（預設 0.7）、`GC_XCHECK_LOW`（預設 0.3），見 `env.d/D6b4.env`。兩個都是 12/10 決定 3 的**提案值（proposed），還沒校正**；X1b、X2 有數字後改環境變數。高門檻小於低門檻、不是 0 到 1 的數字 ⇒ 啟動就報錯（c8 載入時讀一次）。

## 裁定表

<!-- arbitration:begin -->
| 規則 | 模型 | 狀態 | 裁定 | 原因代碼 | 能不能說 | 根據 |
| --- | --- | --- | --- | --- | --- | --- |
| 有旗標（`flagged`） | 有（`yes`） | `agree` | `supported（不擋，往下查）` | — | 能 | `both` |
| 有旗標（`flagged`） | 沒有（`no`） | `disagree` | `unsupported` | `rule_model_disagree` | 不能 | `none` |
| 有旗標（`flagged`） | 沒把握（`uncertain`） | `rule_only` | `unsupported` | `model_uncertain` | 不能 | `none` |
| 有旗標（`flagged`） | 看不到（`cannot_see`） | `not_visible` | `unobservable` | `model_cannot_see` | 不能 | `none` |
| 有旗標（`flagged`） | 沒有結果（`no_result`） | `no_model_result` | `supported（不擋，往下查）` | — | 能 | `rule` |
| 沒旗標（`not_flagged`） | 有（`yes`） | `disagree` | `unsupported` | `rule_model_disagree` | 不能 | `none` |
| 沒旗標（`not_flagged`） | 沒有（`no`） | `agree` | `supported（不擋，往下查）` | — | 能 | `both` |
| 沒旗標（`not_flagged`） | 沒把握（`uncertain`） | `rule_only` | `unsupported` | `model_uncertain` | 不能 | `none` |
| 沒旗標（`not_flagged`） | 看不到（`cannot_see`） | `not_visible` | `unobservable` | `model_cannot_see` | 不能 | `none` |
| 沒旗標（`not_flagged`） | 沒有結果（`no_result`） | `no_model_result` | `supported（不擋，往下查）` | — | 能 | `rule` |
| 不適用（`not_applicable`） | 有（`yes`） | `model_only` | `unobservable` | `rule_cannot_see` | 不能 | `none` |
| 不適用（`not_applicable`） | 沒有（`no`） | `model_only` | `unobservable` | `rule_cannot_see` | 不能 | `none` |
| 不適用（`not_applicable`） | 沒把握（`uncertain`） | `not_visible` | `unobservable` | `rule_cannot_see` | 不能 | `none` |
| 不適用（`not_applicable`） | 看不到（`cannot_see`） | `not_visible` | `unobservable` | `rule_cannot_see` | 不能 | `none` |
| 不適用（`not_applicable`） | 沒有結果（`no_result`） | `not_visible` | `unobservable` | `rule_cannot_see` | 不能 | `none` |

| 狀態 | 怎麼判 |
| --- | --- |
| 規則有旗標（`flagged`） | rule_checks 這條是 flagged；沒有 rule_checks 時看 flags 有沒有這條規則 |
| 規則沒旗標（`not_flagged`） | rule_checks 這條是 ok；沒有 rule_checks 時 flags 沒有這條規則 |
| 規則不適用（`not_applicable`） | rule_checks 這條是 unobservable，或這一下的 view 不在規則的 required_view 裡 |
| 模型有（`yes`） | 選了「有」的選項，被選項目的機率 ≥ 高門檻 |
| 模型沒有（`no`） | 選了「沒有」的選項，被選項目的機率 ≥ 1 − 低門檻 |
| 模型沒把握（`uncertain`） | 被選項目的機率沒到上面兩條的門檻 |
| 模型看不到（`cannot_see`） | 有對到的題目，但同一下的可見性題沒過、judgeable 是 false 且原因是看不到（見「不可判的原因」），或選了「看不出來」 |
| 模型沒有結果（`no_result`） | 沒有對到這條規則的題目結果；逾時、出錯、回傳格式不對、這個角度沒問（見「不可判的原因」），或合約欄位 status 不是 ok；選項或機率讀不出來 |

| 原因代碼 | 說明 |
| --- | --- |
| `rule_model_disagree` | 規則和決策模型對不上：一邊說有、一邊說沒有 |
| `model_uncertain` | 模型回傳的選項機率落在低門檻和高門檻之間（模型沒把握） |
| `model_cannot_see` | 可見性題沒過，或模型標這一下不可判、選了看不出來 |
| `rule_cannot_see` | 規則在這一下量不到（rule_checks 標 unobservable 或視角不合），只有模型一方的說法不講 |

| 選項代號 | 當成 |
| --- | --- |
| `true` | 有（`yes`） |
| `yes` | 有（`yes`） |
| `large` | 有（`yes`） |
| `false` | 沒有（`no`） |
| `no` | 沒有（`no`） |
| `none` | 沒有（`no`） |
| `slight` | 沒有（`no`） |
| `cannot_tell` | 看不到（`cannot_see`） |
| `unclear` | 看不到（`cannot_see`） |

| 不可判的原因（judgeable 是 false 時的 reason） | 當成 |
| --- | --- |
| `not_visible` | 看不到（`cannot_see`） |
| `timeout` | 沒有結果（`no_result`） |
| `provider_error` | 沒有結果（`no_result`） |
| `bad_response` | 沒有結果（`no_result`） |
| `view_not_supported` | 沒有結果（`no_result`） |
| 沒有 reason 或其他代碼 | 看不到（`cannot_see`） |

可見性題：結果的 kind 是 visibility，或題庫裡這題是是非題（noul）且 maps_to_rule 是 null。沒過＝選了 false 或看不出來，或 judgeable 是 false 且原因是看不到；可見性題自己逾時、出錯不算沒過。

多下時取最嚴重的一下：`rule_model_disagree` ＞ `rule_cannot_see` ＞ `model_cannot_see` ＞ `model_uncertain`

門檻（proposed，未校正）：`GC_XCHECK_HIGH` 預設 0.7、`GC_XCHECK_LOW` 預設 0.3。
<!-- arbitration:end -->

## 還沒定的

- `slight` 當成沒有是照題庫文件推的；要改成「沒把握」或「沒有結果」只改表的 `choice_stance`。
- 經 MCP 的 `verifier_check_claim` 目前沒有決策模型結果可讀（工具參數沒有這一欄，session 也不帶），所以經 MCP 查核時 C8 一律只靠規則；judge 結果存哪裡定了之後再接。
