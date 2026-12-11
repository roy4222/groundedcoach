# How to add an exercise

Adding an exercise means adding one folder. You do not edit the counting engine,
the rep table, the session format or the metrics. This page lists every file to
add, who writes it (ticket type), and how to check that it loads.

Ticket types used below:

| Ticket type | Area | Writes |
| -- | -- | -- |
| A (exercise) | One ticket per new exercise, e.g. D12a goblet squat, D12b dumbbell shoulder press | The exercise folder, its standards section, its tests |
| A (rules / questions) | D4 rules and sources, X5 question bank, X2 accuracy baseline | Rule thresholds and sources, Form Judge questions, calibration |
| B (engine) | D2c plugin loader, D13 metrics, D2d framing | Engine code. Only needed when the interface itself must change |
| D (contract) | C1 contracts | `contracts/`. Only needed for a new enum value (e.g. a new counter direction or unit) |

## 1. Files to add

All paths are relative to the repo root. `<id>` is the exercise id in
snake_case, e.g. `shoulder_press`. It must equal the `exercise` field in
`rules.json`.

| File | Required | Ticket type | What it holds |
| -- | -- | -- | -- |
| `src/groundedcoach/exercises/<id>/rules.json` | yes | A (exercise); thresholds and sources by A (rules) | Counter settings, form checks, unobservable items |
| `src/groundedcoach/exercises/<id>/features.py` | yes | A (exercise) | Joints, lifting direction, per-frame and per-rep features |
| `src/groundedcoach/exercises/<id>/questions.json` | when the exercise has Form Judge questions | A (rules / questions) | Questions, each mapped to one rule and one source |
| `src/groundedcoach/exercises/<id>/calibration.json` | when thresholds are calibrated | A (rules / questions) | Calibrated thresholds and the data used |
| `docs/standards/form_standards.md` (new section) | yes | A (exercise) | The form standard in words, with sources |
| `docs/standards/SOURCES.md` (new rows) | when test videos are added | A (exercise) | Video source and license |
| `tests/exercises/test_<id>.py` | yes | A (exercise) | Counting and form-check tests on synthetic sequences |

Do not add a metric file for a new exercise. The metrics in
`src/groundedcoach/counting/rep_metrics/` and `counting/set_metrics/` read the
counter angle named in `rules.json` and the `CONCENTRIC` value in
`features.py`, so they work for every exercise. See section 4 if you need a new
number.

## 2. `rules.json`

Copy `src/groundedcoach/exercises/bicep_curl/rules.json` and change it. Every
key in `counter` is required (the list is `COUNTER_FIELDS` in
`src/groundedcoach/schema/exercise.py`).

- `counter.feature`: the base name of the counter angle, without the side.
  `features.py` must output `<feature>_left` and `<feature>_right` per frame
  (e.g. `elbow_angle_left`).
- `counter.direction`: `down_then_up` when the counter angle first gets smaller
  (curl, squat), `up_then_down` when it first gets larger (shoulder press,
  lateral raise).
- `counter.enter_threshold` and `counter.exit_threshold`: for `down_then_up`,
  enter is below exit; for `up_then_down`, enter is above exit.
- `form_checks[].feature`: a key returned by `rep_features` in `features.py`.
- `form_checks[].source`: an http(s) URL. `value_status`: `source`,
  `proposed` or `calibrated`.
- Thresholds do not change by user level. `value_by_level` is rejected.

## 3. `features.py`

The module must define:

| Name | Meaning |
| -- | -- |
| `JOINTS` | Joints that matter for this exercise, per side, e.g. `("shoulder", "elbow", "wrist", "hip")` |
| `COUNTER_JOINTS` | Joints used for counting, e.g. `("shoulder", "elbow", "wrist")` |
| `CONCENTRIC` | `"decreasing"` or `"increasing"`: how the counter angle moves in the lifting phase. Curl: `"decreasing"`. Squat and shoulder press: `"increasing"` |
| `frame_features(kp, px, helpers) -> dict` | Per-frame features. Put `None` for anything whose joints are not visible |
| `rep_features(window, side, rules) -> dict` | Per-rep summary. Keys must match `form_checks[].feature` |
| `SET_BOUNDARY` (optional) | Set boundary (D2d, `counting/set_bounds.py`): leave it out to use the default, which does not count a rep when the shoulders move a lot within the rep and the rep's shoulder height is far from the set's. Write `SET_BOUNDARY = None` to turn it off for exercises whose shoulders move a lot by design (squat, goblet squat) or that are done bent over (bent-over row) |

The tempo, range-of-motion and velocity metrics use `CONCENTRIC` to decide
which half of the rep is the lifting phase. A wrong value swaps
`tempo_concentric_sec` and `tempo_eccentric_sec`.

## 4. Adding a metric (optional)

Only do this when a ticket asks for a new number. One file per metric group.
Do not add fields to the rep row and do not edit other files.

- Per rep: add `src/groundedcoach/counting/rep_metrics/<name>.py`.
- Per set: add `src/groundedcoach/counting/set_metrics/<name>.py`.

A per-rep metric file:

```python
# NAME: unique across all per-rep and per-set metrics.
# UNIT: deg, sec, deg_per_sec, pct, pct_of_first_rep, torso_len, count or ratio
# (the contract Unit list; there are no length units).
NAME = "my_metric_deg"
UNIT = "deg"
DESCRIPTION = "What it measures and how, in English."


def compute(window, side, rules, plugin, view):
    # window: [(t_sec, per-frame features)] of this rep
    # return a number, or (None, "<reason_code>") when it cannot be measured.
    # Reason codes (contract MetricMeta.null_reason): "low_confidence",
    # "view_not_front", "too_few_reps". Any other code is stored as "compute_error".
    ...
```

A per-set metric file has the same names, with `compute(rows, rules)`. `rows`
are the rep rows (dicts) of the set, in order, including `metrics`.

To define several metrics in one file, use
`METRICS = [Metric(name=..., unit=..., description=..., compute=...)]` with
`from groundedcoach.counting.rep_metrics import Metric`. For a "percent of the
first rep" metric, use `Metric(..., unit="pct_of_first_rep",
relative_to="<per-rep metric name>")` with no `compute`. For a left-right
difference, use `Metric(..., compute=..., other_side_of="<per-rep metric
name>")`: `compute` compares both sides inside the rep window and returns
`(None, "too_few_reps")` when the other side did not do the rep in that window
(alternating reps). When the analysis core builds the rep row, it then compares
this rep with the latest counted front-view rep of the other side (the same in
uploads and live mode). Its `UNIT` must be the same as the
unit of the metric it names; otherwise the analysis stops at start-up with an
error.

What happens on bad input:

- Two files with the same `NAME`, a `UNIT` outside the list, a missing name, or
  a file that fails to import: the analysis stops at start-up with an error
  that names the file.
- `compute` raises, or returns a string, NaN, infinity or a bare `None`: that
  value is stored as `null`, the rep is kept, and `metrics_meta` records
  `null_reason: "compute_error"`.

The values appear in each rep row under `metrics.<NAME>`, in the CSV as
`metrics.<NAME>` columns, and the unit and description in the session's
`metrics_meta`. Metrics only measure. Thresholds and judgements belong in
`rules.json`.

### Known limit: range of motion and tempo are short

A rep window starts at the last frame before the counter angle crosses
`counter.exit_threshold`, and ends a few frames after the angle comes back past
it (the counter uses those frames to confirm the rep). `rom_deg`,
`tempo_concentric_sec` and `tempo_eccentric_sec` all measure the same span:
from the angle at the start of the window to the turning point, and back to
that same angle. The confirmation frames at the end are cut off, so lowering
faster or slower does not change `rom_deg`.

Motion beyond the threshold (for a curl: the last part of straightening the
arm, above 150 degrees) is not in that span, so these three numbers are lower
than the full movement. Example, the fake pose used by the tests (curl from 40
to 170 degrees, 1 second down and 1 second up): `rom_deg` is 112.9 (from 153.3
down to 40.4), not 130, and each tempo phase is 0.77 seconds, not 1. Both
phases lose the same part, so their ratio is still right.

The start of the window is the last frame above the threshold, so its angle is
somewhere between the threshold and one frame of motion past it. `rom_deg` can
therefore move by a few degrees with frame timing and lifting speed (about 3
degrees either way on synthetic reps).

Use these three numbers to compare reps within a set (`rom_pct_of_first`,
`lr_diff_deg`, `velocity_loss_pct`), not as the full range or full duration.
Measuring the missing part needs a change in the counting engine and is a
separate ticket. `peak_velocity_deg_s` is not affected: the fastest part of the
movement is inside the window.

## 5. Check that it loads

Try a new exercise in a scratch folder first. `GC_EXERCISES_DIR` replaces the
whole exercises folder, so copy the folder you are writing into a temporary
one:

```bash
tmp=$(mktemp -d)
mkdir -p "$tmp/<id>"
cp src/groundedcoach/exercises/<id>/rules.json src/groundedcoach/exercises/<id>/features.py "$tmp/<id>/"
GC_EXERCISES_DIR="$tmp" uv run python -c "
from groundedcoach.exercises import load_plugin
p = load_plugin('<id>')
print(p.rules.counter['direction'], p.concentric, p.joints, p.counter_joints)
"
rm -r "$tmp"
```

Expected: one line with the counter direction and the plugin values, and exit
code 0. A missing `rules.json`, `features.py`, `JOINTS`, `CONCENTRIC` or
`frame_features` fails with a `GCError` that names the folder and what is
missing.

Then run the tests:

```bash
uv run pytest tests/exercises tests/counting -q
scripts/verify
```
