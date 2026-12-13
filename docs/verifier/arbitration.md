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
2. 有對到的題目時，同一下的可見性題沒過 ⇒ 看不到。可見性題的認法和 Form Judge 一樣：是非題、不對到規則（或結果寫 `kind` 是 visibility）。Form Judge 的結果（帶 `kind`）不再自己判可見性：Form Judge 已照 `GC_JUDGE_VISIBLE_MIN` 把判斷題標成 `not_visible`，C8 只看判斷題自己的標記；只有 C1 合約範例的形狀（沒有 `kind`）才看可見性題選了什麼。
3. 這題 `judgeable` 是 false：看 `reason`（表下「不可判的原因」）。看不到（`not_visible`）⇒ 看不到；逾時、出錯、回傳格式不對、這個角度沒問 ⇒ 沒有結果，只靠規則。合約範例的 `status` 不是 ok 也算沒有結果。
4. 選了「看不出來」的選項 ⇒ 看不到；選項不在對照表裡、被選項目沒有機率、機率裡沒有算「有」的選項 ⇒ 沒有結果。
5. 有、沒有、沒把握照 `arbitration.model_verdict`，和報告每一列的 `model.verdict`、C1 合約（`contracts/src/report.ts` 的 CheckRow）同一條規則。只用**模型回傳的選項機率**，不用 `confidence` 欄，也不是校準過的機率。
   - 是非題：`probabilities.true` ≥ 高門檻 ⇒ 有；≤ 低門檻 ⇒ 沒有；中間 ⇒ 沒把握。
   - 單選題：「有」「沒有」各是表下對照當成那一邊的選項機率**加總**（彎舉：`large` 算有，`none`＋`slight` 算沒有）。「有」≥ 高門檻 ⇒ 有；「沒有」≥ 1 − 低門檻、而且「有」≤ 低門檻 ⇒ 沒有；其他 ⇒ 沒把握（例：`cannot_tell` 佔太多，「有」很低、「沒有」也不到 0.7）。
   - ROY-759 前只看被選項目：12/13 彎舉選 `none` 0.52、`slight` 0.34、`large` 0.12，報告那一列寫「是」的機率 0.12、模型說沒有，查核卻是沒把握。現在 `none`＋`slight` 0.87 ⇒ 沒有。

題目對到哪條規則：看題庫的 `maps_to_rule`。`judge_results` 可以是 `{"results": [...], "questions": [...]}`，直接帶題目清單；沒帶時用 D4 的 `load_standards` 讀 `<GC_EXERCISES_DIR>/<動作>/` 的題庫（不合格會報錯，和 Form Judge 一樣）；題庫沒列的題號，和規則 id 同名就算對到。一條規則對到多題時，取第一題讀得出說法的（沒有結果的往後找）。

選項怎麼當成有／沒有：彎舉題庫寫明規則觸發 ⇔ 模型答 `large`（`docs/standards/bicep_curl.md`），`slight` 在規則門檻以下，所以當成沒有（PM 12/11 代 Boss 同意）。規則說有、模型答 `slight` 時就是對不上，寫無法判斷。

先查這一題自己的對照（表下「動作／題號」那張），沒有再查共用的對照。同一個代號在不同題意思可能相反：`upright` 在划船 `torso_upright` 是毛病，在高腳杯深蹲 `trunk_lean` 是沒毛病，所以划船、深蹲的選項按題列。兩個題庫都寫明第一個選項是沒毛病、最後一個（`cannot_tell` 前）是有毛病。中間的選項是提案（見「還沒定的」）：剛好落在規則門檻上的（划船 `about_45`、`level_with_back`）當成沒把握；在門檻以內的（划船 `slight`、深蹲 `level_with_knee`、`moderate`）當成沒有。選項本身當成沒把握時，C8 不看機率，直接是沒把握（`model_uncertain`）。

## 怎麼定案

- 句子 evidence 引用到的每一下各查一次，取最嚴重的一下（順序見表下）。
- 能講（一致、或模型沒有結果只靠規則）⇒ 再看句子的方向，對得上才沒意見、繼續往下查。
- 句子的方向（表下「句子的方向」）：要改的那段（`to_fix`／`fix`）講「有這個問題」，做得好的那段（`did_well`／`good`）講「沒有」；section 的分法和 C7 同一份。和那一下的說法相反 ⇒ `contradicted`、`claim_against_sources`。例：規則有旗標、模型答 `large`，句子卻放在做得好說「身體很穩」。
  - 只靠規則時按下算：這一下引用了規則的特徵 ⇒ 方向交給 C7（C7 看引用到的值有沒有過門檻；D6b1 的 12/10 測試定了「引用沒過門檻的 7.2 度、放在做得好」算成立）。這一下沒引用規則的特徵（例 `view`、`metrics.*`、對不到規則的 `judge.*`）⇒ C8 照規則的方向擋。C7 只看有引用特徵的那幾下，所以多引用一下沒過門檻的值，不會讓別一下逃過。
  - 沒有 section 的期中句子不看方向。
- 不能講 ⇒ C8 回裁定、說明、原因代碼。說明裡有規則的值與模型的機率、門檻。
- 模型逾時或沒有結果 ⇒ 只靠規則（狀態 `no_model_result`，根據 `rule`），報告要標明沒有模型根據；不會因為模型掛掉就全部變無法判斷。
- 每一下的根據（`CrossCheck.basis()`）：`kind`（both／rule／none）、`rule`（rule_id、特徵、比較、門檻、值）、`model`（題號、選項、各選項機率、被選項目的機率 `chosen_probability`、比門檻的那一邊 `side` 與它的加總 `side_probability`、「有」的機率 `p_yes`、門檻）。給報告每句的 basis 與 D6b5 的檢查清單用。
- `basis()` 是 C8 內部的形狀，不是 C1 合約的 Sentence.basis 或 CheckRow：放進報告前要換算。合約的 `model.probability` 是「有這個問題」的機率（是非題就是 `probabilities.true`），就是 `p_yes`，不是 `chosen_probability`；選 `false` 0.8 時合約要 0.2。合約還要 `provider`、`question_text`、`confidence`、`triggered_by`、`value_status`、`source_url` 這些欄，`basis()` 沒有。

## 門檻

`GC_XCHECK_HIGH`（預設 0.7）、`GC_XCHECK_LOW`（預設 0.3），見 `env.d/D6b4.env`。兩個都是 12/10 決定 3 的**提案值（proposed），還沒校正**；X1b、X2 有數字後改環境變數。高門檻小於低門檻、不是 0 到 1 的數字 ⇒ 啟動就報錯（c8 載入時讀一次）。

Form Judge 自己另有一組：`GC_JUDGE_YES_MIN`／`GC_JUDGE_NO_MAX`（它寫的 verdict 用）和 `GC_JUDGE_VISIBLE_MIN`（可見性）。兩組各自設定：C8 不讀 Form Judge 寫的 verdict，自己照 `GC_XCHECK_*` 判；可見性則照 Form Judge 標的 `not_visible`。只改其中一組，兩邊的「有／沒有」可能不同。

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
| 模型有（`yes`） | 「有」的機率 ≥ 高門檻：是非題看 true；單選題把當成「有」的選項機率加總 |
| 模型沒有（`no`） | 「有」的機率 ≤ 低門檻；單選題還要當成「沒有」的選項機率加總 ≥ 1 − 低門檻（彎舉 none＋slight） |
| 模型沒把握（`uncertain`） | 上面兩條都不成立：「有」落在兩個門檻中間，或「看不出來」佔太多、「沒有」的加總不到門檻；或選了剛好在門檻上的選項 |
| 模型看不到（`cannot_see`） | 有對到的題目，但同一下的可見性題沒過、judgeable 是 false 且原因是看不到（見「不可判的原因」），或選了「看不出來」 |
| 模型沒有結果（`no_result`） | 沒有對到這條規則的題目結果；逾時、出錯、回傳格式不對、這個角度沒問（見「不可判的原因」），或合約欄位 status 不是 ok；選項或機率讀不出來 |

| 原因代碼 | 說明 |
| --- | --- |
| `rule_model_disagree` | 規則和決策模型對不上：一邊說有、一邊說沒有 |
| `model_uncertain` | 模型沒把握：「有」的機率落在低門檻和高門檻之間，或「沒有」的選項加總也不到門檻 |
| `model_cannot_see` | 可見性題沒過，或模型標這一下不可判、選了看不出來 |
| `rule_cannot_see` | 規則在這一下量不到（rule_checks 標 unobservable 或視角不合），只有模型一方的說法不講 |
| `claim_against_sources` | 句子講的方向和根據相反：根據說有這個問題，句子放在做得好；或根據說沒有，句子放在要改的 |

句子的方向（只看能說的 `agree`、`no_model_result`）：句子在要改的那段（to_fix／fix），引用的某一下規則沒旗標（兩邊都說沒有，或沒有模型結果時規則說沒有）；或句子在做得好的那段（did_well／good），引用的某一下規則有旗標。沒有模型結果、只靠規則時按下算：這一下的 evidence 引用了規則的特徵就交給 C7 判方向（C7 只看引用到的值），這一下沒引用（例 view、metrics.*、對不到規則的 judge.*）才照規則的方向擋。裁定 `contradicted`，原因代碼 `claim_against_sources`。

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

| 動作 | 題號 | 選項代號 | 當成 |
| --- | --- | --- | --- |
| `bent_over_row` | `torso_upright` | `near_parallel` | 沒有（`no`） |
| `bent_over_row` | `torso_upright` | `about_45` | 沒把握（`uncertain`） |
| `bent_over_row` | `torso_upright` | `upright` | 有（`yes`） |
| `bent_over_row` | `trunk_swing` | `still` | 沒有（`no`） |
| `bent_over_row` | `trunk_swing` | `slight` | 沒有（`no`） |
| `bent_over_row` | `trunk_swing` | `swings` | 有（`yes`） |
| `bent_over_row` | `short_pull` | `above_back` | 沒有（`no`） |
| `bent_over_row` | `short_pull` | `level_with_back` | 沒把握（`uncertain`） |
| `bent_over_row` | `short_pull` | `below_back` | 有（`yes`） |
| `bent_over_row` | `shrug` | `stays_down` | 沒有（`no`） |
| `bent_over_row` | `shrug` | `toward_ear` | 有（`yes`） |
| `goblet_squat` | `depth_shallow` | `below_knee` | 沒有（`no`） |
| `goblet_squat` | `depth_shallow` | `level_with_knee` | 沒有（`no`） |
| `goblet_squat` | `depth_shallow` | `above_knee` | 有（`yes`） |
| `goblet_squat` | `trunk_lean` | `upright` | 沒有（`no`） |
| `goblet_squat` | `trunk_lean` | `moderate` | 沒有（`no`） |
| `goblet_squat` | `trunk_lean` | `excessive` | 有（`yes`） |
| `goblet_squat` | `hip_rise_first` | `together` | 沒有（`no`） |
| `goblet_squat` | `hip_rise_first` | `hips_first` | 有（`yes`） |

| 不可判的原因（judgeable 是 false 時的 reason） | 當成 |
| --- | --- |
| `not_visible` | 看不到（`cannot_see`） |
| `timeout` | 沒有結果（`no_result`） |
| `provider_error` | 沒有結果（`no_result`） |
| `bad_response` | 沒有結果（`no_result`） |
| `view_not_supported` | 沒有結果（`no_result`） |
| 沒有 reason 或其他代碼 | 看不到（`cannot_see`） |

可見性題：結果的 kind 是 visibility，或題庫裡這題是是非題（noul）且 maps_to_rule 是 null。沒過＝選了 false 或看不出來，或 judgeable 是 false 且原因是看不到；可見性題自己逾時、出錯不算沒過。

多下時取最嚴重的一下：`claim_against_sources` ＞ `rule_model_disagree` ＞ `rule_cannot_see` ＞ `model_cannot_see` ＞ `model_uncertain`

門檻（proposed，未校正）：`GC_XCHECK_HIGH` 預設 0.7、`GC_XCHECK_LOW` 預設 0.3。
<!-- arbitration:end -->

## 還沒定的

- 划船 `about_45`、`level_with_back`、`slight` 與深蹲 `level_with_knee`、`moderate` 怎麼算，等 PM 確認；要改只改表的 `choice_stance.by_question`。
- 「報告標明沒有模型根據」還沒人接：C8 能講時回 None，`basis()` 的 `kind=rule` 與 `note` 目前只有測試在讀。要由 D6b5（檢查清單）、D6a（報告句子）接上，C8 這邊已備好。
- 一條規則對到多題時取第一題讀得出說法的；兩題一個說有、一個說沒有，結果看排序。現在每條規則只對一題，有第二題時再定。
- 經 MCP 的 `verifier_check_claim` 收選填的 `judge_results`（ROY-788）：上傳分析的 60 Verifier 逐句經它查核時帶決策模型的結果，C8 和程序內直接呼叫的一樣。別的呼叫端不給這一欄時，C8 一律只靠規則（session 不帶模型結果）。
