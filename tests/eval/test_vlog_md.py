"""D1i 步驟 2（ROY-681）案例檔排版與寫入前守門（eval/vlog_md.py）。"""

from __future__ import annotations

import pytest

from groundedcoach.eval.vlog_md import (
    CaseView,
    RunView,
    UnsafeContent,
    assert_publishable,
    render_case,
    write_case,
)


def run(n: int, reproduced: bool = True, **kw) -> RunView:
    base = dict(
        n=n,
        reproduced=reproduced,
        session_id=f"s{n}",
        job_id=f"j{n}",
        before="You did 15 reps.",
        before_source="System 1 (report system1.text)",
        blocked=[
            {
                "sentence": "You did 15 reps.",
                "check": "count",
                "reason_code": "count_contradicted",
                "status": "needs_action",
            }
        ]
        if reproduced
        else [],
        system2=[{"id": "s1", "section": "overview", "status": "verified", "text": "6 reps."}],
        llm=["system1: some/model @ SomeProvider"],
        judge=["openrouter/gemini"],
        raw_dir=f"docs/verification/cases/L2/run{n}",
    )
    base.update(kw)
    return RunView(**base)


def view(runs: list[RunView], fake: bool = False, **kw) -> CaseView:
    base = dict(
        case_id="L2",
        title="System 1 states a rep count that differs from the counted reps",
        category="logic",
        midterm="F3, F5",
        checks=("count",),
        reasons=("count_contradicted",),
        fake=fake,
        runs=runs,
        commit="abc1234",
        date="2026-12-11",
        machine="Darwin arm64",
        rerun="uv run python scripts/flaw_run.py --case L2 --repeat 3 --lang en",
        needs="Needs GC_VIDEO_DIR.",
    )
    base.update(kw)
    return CaseView(**base)


@pytest.mark.parametrize(
    "value",
    [
        "/Users" + "/someone/clip.mp4",  # 拆開：別讓公開前掃描抓到
        "saved at /Volumes" + "/Data/x",
        "cd /home" + "/someone/repo",
        "C:\\Users\\x",
        "/var/folders/ab/cd",
    ],
)
def test_host_paths_refused_and_field_named(value):
    with pytest.raises(UnsafeContent) as e:
        assert_publishable({"ok": "fine", "before": value})
    assert "field 'before'" in str(e.value) and "absolute host path" in str(e.value)
    assert value not in str(e.value)


@pytest.mark.parametrize(
    ("value", "label"),
    [
        ("key sk-or-v1-" + "a1" * 16, "OpenRouter key"),
        ("AIza" + "B" * 35, "Google API key"),
        ("ghp_" + "c" * 36, "GitHub token"),
        ("-----BEGIN RSA " + "PRIVATE KEY-----", "private key block"),
    ],
)
def test_key_patterns_refused(value, label):
    with pytest.raises(UnsafeContent, match=f"field 'llm' looks like a {label}"):
        assert_publishable({"llm": value})


def test_actual_secret_refused_without_echo():
    with pytest.raises(UnsafeContent, match="field 'note' contains the API key") as e:
        assert_publishable({"note": "x my-real-secret-value y"}, ["my-real-secret-value"])
    assert "my-real-secret-value" not in str(e.value)


def test_relative_paths_and_urls_pass():
    assert_publishable(
        {
            "raw": "docs/verification/cases/L2/run1",
            "url": "https://www.youtube.com/watch?v=P8MNX2ocp2U",
            "cmd": "uv run python scripts/flaw_run.py --case L2",
            "angle": "trunk_swing 7.2 > 10 (deg/s)",
        },
        [None, ""],
    )


def test_render_has_every_required_part():
    md = render_case(view([run(1), run(2, False), run(3)]))
    for part in (
        "# L2: System 1 states",
        "| Reproduced | 2 / 3 runs |",
        "| Counts toward the 3-case minimum | yes |",
        "| Mode | real models |",
        "## Before: what the unchecked output said (verbatim)",
        "```text\nYou did 15 reps.\n```",
        "| 1 | You did 15 reps. | count | count_contradicted | needs_action |",
        "## After: System 2 output",
        "| s1 | overview | verified |",
        "session `s1`",
        "system1: some/model @ SomeProvider",
        "openrouter/gemini",
        "Commit `abc1234`",
        "uv run python scripts/flaw_run.py --case L2 --repeat 3 --lang en",
        "- Run 3: `docs/verification/cases/L2/run3`",
    ):
        assert part in md, part


def test_counted_rules():
    assert not view([run(1), run(2, False), run(3, False)]).counted  # 1/3
    assert not view([run(1), run(2)]).counted  # 只跑 2 次
    assert not view([run(1), run(2), run(3)], fake=True).counted  # fake 不算
    assert view([run(1), run(2), run(3)]).counted


def test_cells_escape_pipes_and_newlines_and_fence_backticks():
    r = run(1, before="a ``` b", blocked=[{"sentence": "x | y\nz", "check": "c"}])
    md = render_case(view([r]))
    assert "x \\| y z" in md
    assert "~~~~text\na ``` b\n~~~~" in md


def test_write_case_refuses_and_leaves_no_file(tmp_path):
    p = tmp_path / "cases" / "L2.md"
    with pytest.raises(UnsafeContent, match="field 'run1.raw_dir'"):
        write_case(p, view([run(1, raw_dir="/home" + "/someone/runs/flaws/L2")]))
    assert not p.exists()
    out = write_case(p, view([run(1)]))
    assert out == p and p.read_text(encoding="utf-8").startswith("# L2:")
