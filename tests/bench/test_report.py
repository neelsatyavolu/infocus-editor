from __future__ import annotations

from bench import report


def row(show, quality=90.0, airable=True, minutes=20.0, cost=1.5, **kw):
    return {"show": show, "setup": "sol-medium", "n": 1, "status": "REVIEW", "airable": airable,
            "quality": quality, "cuts": 38.0, "cards": 40.0, "covers": 10.0, "flags": 2, "minutes": minutes,
            "cost_usd": cost, "problems": "", "notes": "", **kw}


def test_held_out_rows_show_only_pass_fail():
    rows = [row("2026-12-04", quality=77.7, problems="verify: secret detail"),
            row("2026-11-20", quality=55.5, status="CRASHED", airable=False,
                problems="status CRASHED: Traceback mentions Sumedh", notes="card note")]
    text = report.table(rows, held_out={"2026-11-20"})
    assert "77.7" in text and "secret detail" in text
    held = next(line for line in text.splitlines() if "2026-11-20" in line)
    assert "CRASHED" in held and "no" in held
    for leak in ("55.5", "Sumedh", "card note", "38.0"):
        assert leak not in held


def test_gate_fails_when_a_show_stops_airing():
    ok, reasons = report.gate({"a": row("a"), "b": row("b")}, {"a": row("a", quality=99), "b": row("b", airable=False)})
    assert not ok and any("b" in r and "air" in r for r in reasons)


def test_gate_fails_on_a_drop_over_1_5_points():
    ok, reasons = report.gate({"a": row("a"), "b": row("b")}, {"a": row("a", quality=94), "b": row("b", quality=88.4)})
    assert not ok and any("b" in r and "1.6" in r for r in reasons)


def test_gate_fails_when_the_mean_drops():
    ok, _ = report.gate({"a": row("a"), "b": row("b")}, {"a": row("a", quality=89.5), "b": row("b", quality=89.6)})
    assert not ok


def test_gate_passes_on_a_higher_mean_or_an_equal_one_that_is_faster():
    assert report.gate({"a": row("a")}, {"a": row("a", quality=91)})[0]
    assert report.gate({"a": row("a")}, {"a": row("a", minutes=15)})[0]
    assert report.gate({"a": row("a")}, {"a": row("a", cost=1.0)})[0]
    assert not report.gate({"a": row("a")}, {"a": row("a")})[0]  # no better on anything


def test_gate_counts_a_baseline_show_that_was_not_run():
    ok, reasons = report.gate({"a": row("a"), "b": row("b")}, {"a": row("a", quality=95)})
    assert not ok and any("b" in r and "not run" in r for r in reasons)


def test_gate_rows_keep_one_setup_and_the_latest_repeat():
    rows = [row("a", 80, setup="sol-medium", n=1), row("a", 85, setup="sol-medium", n=2),
            row("a", 99, setup="sol-low", n=1)] + [row("a", 70, setup="sol-medium", n=k) for k in range(3, 11)]
    picked = report.gate_rows(rows, "sol-medium")
    assert list(picked) == ["a"] and picked["a"]["n"] == 10 and picked["a"]["setup"] == "sol-medium"


def test_the_saved_baseline_has_no_held_out_rows():
    rows = [row("a", setup="sol-medium", n=1), row("h", setup="sol-medium", n=1), row("a", setup="sol-low", n=1)]
    base = report.baseline_rows(rows, held_out={"h"}, setup="sol-medium")
    assert list(base) == ["a"] and base["a"]["setup"] == "sol-medium"


def test_gate_refuses_a_baseline_of_another_setup():
    ok, reasons = report.gate({"a": row("a", setup="sol-low", n=1)}, {"a": row("a", setup="sol-medium", n=1)})
    assert not ok and any("setup" in r for r in reasons)
