import json
from datetime import UTC, datetime

import pytest
from math_pilot import allocate, report

NOW = datetime(2026, 12, 12, tzinfo=UTC)


def trial(n=10):
    roster = [
        dict(code=f"p{i:04d}", pre=40 + i, baseline=[dict(school=120, extra=60)] * 2)
        for i in range(n)
    ]
    scope = dict(
        purpose="math_pilot_v15",
        expires_at="2027-01-01T00:00:00Z",
        codes=[r["code"] for r in roster],
    )
    protocol = dict(
        start="2026-10-01",
        weeks=4,
        target=75,
        full=100,
        pre_form="A",
        post_form="B",
        delay_form="C",
        matched_unseen_reviewed=True,
        seed=42,
        roster=roster,
    )
    return scope, protocol


def records(plan):
    return [
        dict(
            code=r["code"],
            status="complete",
            weeks=[dict(school=120, extra=30)] * 4,
            goal_minutes=100 if r["arm"] == "usual" else 75,
            post=80,
            independent=[8, 10],
            day7=[7, 10],
            delay_date="2026-11-19",
        )
        for r in plan["assignments"]
    ]


@pytest.mark.parametrize("usual,new,below", [(40001, 32001, True), (100, 80, False)])
def test_savings_risk_uses_unrounded_interval(usual, new, below):
    scope, p = trial()
    plan = allocate(scope, p, datetime(2026, 10, 15, tzinfo=UTC))
    rows = records(plan)
    for row, assignment in zip(rows, plan["assignments"], strict=True):
        minutes = usual if assignment["arm"] == "usual" else new
        row["goal_minutes"] = minutes
        row["weeks"] = [dict(school=0, extra=(minutes + 3) // 4)] * 4
    result = report(scope, p, plan, rows, NOW)
    assert result["paired"]["minutes_saved_pct"]["interval"] == [20, 20]
    assert ("minutes_saved_pct" in result["risks"]) is below


def test_missing_reversal_survives_display_rounding():
    scope, p = trial(12)
    plan = allocate(scope, p, datetime(2026, 10, 15, tzinfo=UTC))
    rows = records(plan)
    for row, assignment in zip(rows, plan["assignments"], strict=True):
        row["independent"] = [99, 199] if assignment["arm"] == "usual" else [100, 201]
    for arm, counts in (("usual", [1, 7900]), ("new", None)):
        i = next(i for i, a in enumerate(plan["assignments"]) if a["arm"] == arm)
        rows[i]["independent"] = counts
    result = report(scope, p, plan, rows, NOW)
    assert result["paired"]["independent_pp"]["roster_bounds"][0] == 0
    assert "missing_can_reverse" in result["risks"]


def test_attempt_weighting_exposes_reversal_and_uses_complete_pairs_only():
    scope, p = trial(12)
    plan = allocate(scope, p, datetime(2026, 10, 15, tzinfo=UTC))
    rows = records(plan)
    new = [row for row, a in zip(rows, plan["assignments"], strict=True) if a["arm"] == "new"]
    for row in new:
        row["independent"] = [1, 1]
        row["day7"] = [0, 1]
    new[0]["day7"] = [9, 10]
    new[0]["independent"] = [50, 100]
    new[-1]["independent"] = None
    result = report(scope, p, plan, rows, NOW)
    assert result["paired"]["independent_pp"]["estimate"] == 10
    pooled = result["attempt_weighted"]["independent"]
    assert pooled["usual"] == {"correct": 40, "valid": 50, "pct": 80}
    assert pooled["new"] == {"correct": 54, "valid": 104, "pct": 51.923}
    assert pooled["difference_pp"] == -28.077
    assert "independent_weighting_reversal" in result["risks"]
    assert result["attempt_weighted"]["day7"]["pairs"] == 6
    assert result["attempt_weighted"]["day7"]["difference_pp"] == -10
    assert "day7_weighting_reversal" not in result["risks"]
    new[1]["day7"] = [9, 10]
    assert "day7_weighting_reversal" in report(scope, p, plan, rows, NOW)["risks"]
    new[-2]["independent"] = None
    assert report(scope, p, plan, rows, NOW)["attempt_weighted"]["independent"] is None


def test_joint_sensitivity_keeps_denominator_when_practice_volume_falls():
    scope, p = trial(12)
    plan = allocate(scope, p, datetime(2026, 10, 15, tzinfo=UTC))
    rows = records(plan)
    new = []
    for a, row in zip(plan["assignments"], rows, strict=True):
        row["post_date"] = "2026-11-12"
        if a["arm"] == "new":
            row.update(post=82, weeks=[dict(school=100, extra=30)] * 4)
            new.append(row)
    new[0]["independent"] = [1, 1]
    new[1]["independent"] = None
    new[2]["day7"] = [6, 10]
    result = report(scope, p, plan, rows, NOW)
    assert result["joint"]["met_pct"] == 80
    assert result["joint_same_or_more_attempts_pct"] == 60
    assert "joint_depends_on_fewer_attempts" in result["risks"]
    new[0]["independent"] = [9, 11]
    result = report(scope, p, plan, rows, NOW)
    assert result["joint_same_or_more_attempts_pct"] == 80
    assert "joint_depends_on_fewer_attempts" not in result["risks"]
    new[3]["independent"] = None
    assert report(scope, p, plan, rows, NOW)["joint_same_or_more_attempts_pct"] is None


def test_joint_result_requires_time_and_learning_in_the_same_pairs():
    scope, p = trial(20)
    plan = allocate(scope, p, datetime(2026, 10, 15, tzinfo=UTC))
    rows = records(plan)
    for assignment, row in zip(plan["assignments"], rows, strict=True):
        row["post_date"] = "2026-11-12"
        if assignment["arm"] == "new":
            row.update(post=82, weeks=[dict(school=100, extra=30)] * 4)
    result = report(scope, p, plan, rows, NOW)
    assert result["joint"]["met_pct"] == 100
    assert result["joint"]["assessed"] == 10
    assert "post_timing_unverified" not in result["risks"]
    for index, (assignment, row) in enumerate(zip(plan["assignments"], rows, strict=True)):
        if assignment["arm"] == "new":
            if index < 10:
                row["day7"] = [6, 10]
            else:
                row.update(day7=[8, 10], weeks=[dict(school=120, extra=30)] * 4)
    result = report(scope, p, plan, rows, NOW)
    assert result["paired"]["day7_pp"]["estimate"] == 0
    assert result["paired"]["total_weekly"]["estimate"] == -10
    assert result["joint"]["met_pct"] == 0
    assert "no_joint_match" in result["risks"]
    assert result["faster_transfer"] == dict(n=5, lower_pct=100, mean_difference_pp=-10)
    assert "faster_but_lower_transfer" in result["risks"]
    rows[0]["day7"] = None
    rows[0]["delay_date"] = None
    result = report(scope, p, plan, rows, NOW)
    assert result["faster_transfer"] is None
    assert "faster_but_lower_transfer" not in result["risks"]


def test_faster_transfer_includes_nonattainers_and_exposes_mixed_results():
    scope, p = trial()
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for assignment, row in zip(plan["assignments"], rows, strict=True):
        row["post_date"] = "2026-11-12"
        if assignment["arm"] == "new":
            row.update(post=70, goal_minutes=None, weeks=[dict(school=100, extra=30)] * 4)
            row["day7"] = [6 if row in rows[:2] else 8, 10]
    result = report(scope, p, plan, rows, NOW)
    assert result["faster_transfer"] == dict(n=5, lower_pct=20, mean_difference_pp=6)
    assert "faster_but_lower_transfer" in result["risks"]


def test_joint_missing_dates_small_sample_and_invalid_measurement():
    scope, p = trial()
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    result = report(scope, p, plan, rows, NOW)
    assert "post_timing_unverified" in result["risks"]
    assert result["joint"]["assessed"] == 0
    for row in rows:
        row["post_date"] = "2026-11-12"
    rows[0]["independent"] = None
    joint = report(scope, p, plan, rows, NOW)["joint"]
    assert joint == dict(assessed=4, unassessed=1, met_pct=None, bounds_pct=None)
    rows[1]["post_date"] = "2026-11-11"
    with pytest.raises(ValueError, match="后测日期"):
        report(scope, p, plan, rows, NOW)


def test_joint_boundary_and_full_roster_bounds():
    scope, p = trial(12)
    plan = allocate(scope, p, datetime(2026, 10, 15, tzinfo=UTC))
    rows = records(plan)
    for assignment, row in zip(plan["assignments"], rows, strict=True):
        row["post_date"] = "2026-11-12"
        if assignment["arm"] == "new":
            row.update(post=82, goal_minutes=80, weeks=[dict(school=115, extra=30)] * 4)
    rows[-1]["status"] = "exit"
    new = [r for a, r in zip(plan["assignments"], rows, strict=True) if a["arm"] == "new"]
    new[0]["goal_minutes"] = 81
    new[1]["independent"] = [7, 10]
    new[2]["post"] = 79
    joint = report(scope, p, plan, rows, NOW)["joint"]
    assert joint == dict(assessed=5, unassessed=1, met_pct=40, bounds_pct=[33.333, 50])


def test_local_command_round_trip_and_no_overwrite(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    scope, p = trial()
    scope["expires_at"] = "2099-01-01T00:00:00Z"
    p["start"] = "2020-10-01"
    script = Path(__file__).resolve().parents[2] / "tools" / "math_pilot.py"

    def run(action, output, *args):
        return subprocess.run(
            [sys.executable, str(script), action, "scope.json", "protocol.json", output, *args],
            cwd=tmp_path,
            capture_output=True,
        )

    (tmp_path / "scope.json").write_text(json.dumps(scope))
    (tmp_path / "protocol.json").write_text(json.dumps(p))
    assert run("allocate", "plan.json").returncode == 0
    plan = json.loads((tmp_path / "plan.json").read_text())
    rows = records(plan)
    for row in rows:
        row["delay_date"] = "2020-11-19"
        row["post_date"] = "2020-11-12"
    (tmp_path / "results.json").write_text(json.dumps(rows))
    args = ["report", "report.json", "--plan", "plan.json", "--results", "results.json"]
    assert run(*args).returncode == 0
    raw = (tmp_path / "report.json").read_text(encoding="utf-8")
    assert json.loads(raw)["paired"]["minutes_saved_pct"]["estimate"] == 25
    assert json.loads(raw)["joint"]["assessed"] == 5
    assert "p000" not in raw
    assert run(*args).returncode != 0
    assert (tmp_path / "report.json").read_text(encoding="utf-8") == raw
    for filename, field, conflict in [
        ("scope.json", "expires_at", '"2000-01-01T00:00:00Z"'),
        ("protocol.json", "target", "90"),
        ("plan.json", "arm", '"unknown"'),
        ("results.json", "day7", "[0,10]"),
    ]:
        path = tmp_path / filename
        original = path.read_text()
        key = json.dumps(field)
        path.write_text(original.replace(key, f"{key}: {conflict}, {key}", 1))
        assert run("report", "ambiguous.json", *args[2:]).returncode != 0
        assert not (tmp_path / "ambiguous.json").exists()
        path.write_text(original)


@pytest.mark.parametrize("change", ["target", "delay_form", "baseline"])
def test_report_rejects_revised_protocol_after_allocation(change):
    scope, p = documented_trial()
    plan = allocate(scope, p, NOW)
    if change == "target":
        p["target"] = 76
    elif change == "delay_form":
        p["forms"]["C"]["sha256"] = "a" * 64
    else:
        p["roster"][0]["baseline"][0]["extra"] = 61
    with pytest.raises(ValueError, match="分配记录不匹配"):
        report(scope, p, plan, [], NOW)


@pytest.mark.parametrize("school, expected", [(120, -10), (130, 0), (150, 20)])
def test_earlier_goal_may_only_shift_minutes_to_school(school, expected):
    scope, p = trial()
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for entry, row in zip(plan["assignments"], rows, strict=True):
        if entry["arm"] == "new":
            row["weeks"] = [dict(school=school, extra=20)] * 4
    result = report(scope, p, plan, rows, NOW)
    assert result["paired"]["minutes_saved_pct"]["estimate"] == 25
    assert result["paired"]["total_weekly"]["interval"] == [expected, expected]
    assert result["new"]["total_weekly"] == school + 20
    assert result["new"]["baseline_total_weekly"] == 180
    assert ("total_time_not_lower" in result["risks"]) == (expected >= 0)


def test_weekly_time_uses_own_baseline_and_keeps_missing_pairs_out():
    scope, p = trial(12)
    assignments = allocate(scope, p, NOW)["assignments"]
    new = {a["code"] for a in assignments if a["arm"] == "new"}
    for entry in p["roster"]:
        if entry["code"] in new:
            entry["baseline"] = [dict(school=80, extra=60)] * 2
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for row in rows:
        if row["code"] in new:
            row["weeks"] = [dict(school=100, extra=30)] * 4
    rows[0].update(status="exit", weeks=[], goal_minutes=None)
    result = report(scope, p, plan, rows, NOW)
    assert result["paired"]["total_weekly"]["estimate"] == -20
    change = result["paired"]["total_weekly_change"]
    assert change == dict(n=5, estimate=20, interval=[20, 20])
    assert "baseline_adjusted_time_not_lower" in result["risks"]
    result = report(scope, p, plan, rows[:-2], NOW)
    assert result["paired"]["total_weekly_change"]["interval"] is None
    assert "time_evidence_insufficient" in result["risks"]


def test_allocation_day_separates_prospective_from_retrospective_runs():
    scope, p = trial()
    start = datetime(2026, 10, 14, 16, tzinfo=UTC)
    plan = allocate(scope, p, start)
    assert plan["allocation_day"] == "2026-10-15"
    assert "allocation_timing_unverified" not in report(scope, p, plan, records(plan), NOW)["risks"]
    late = allocate(scope, p, NOW)
    assert "allocation_timing_unverified" in report(scope, p, late, records(late), NOW)["risks"]
    from hashlib import sha256

    legacy = dict(
        assignments=late["assignments"],
        digest=sha256(json.dumps(p, sort_keys=True).encode()).hexdigest(),
    )
    assert "allocation_timing_unverified" in report(scope, p, legacy, records(legacy), NOW)["risks"]
    for day in ("2026-10-14", "2026-10-16", "2026-12-13"):
        with pytest.raises(ValueError):
            report(scope, p, dict(plan, allocation_day=day), records(plan), NOW)


def test_faster_but_weaker_transfer_cannot_pass_guardrails():
    scope, p = trial()
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for entry, row in zip(plan["assignments"], rows, strict=True):
        if entry["arm"] == "new":
            row["day7"] = [5, 10]
    result = report(scope, p, plan, rows, NOW)
    assert result["paired"]["minutes_saved_pct"]["estimate"] == 25
    assert "day7_pp" in result["risks"]
    assert result["new"]["attainment_pct"] == 100
    assert result["paired"]["day7_pp"]["estimate"] == -20


def test_one_sided_missing_can_reverse_apparent_learning_gain():
    scope, p = trial(12)
    p["full"] = 150
    for entry in p["roster"]:
        entry["pre"] = 60
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for assignment, row in zip(plan["assignments"], rows, strict=True):
        row["post"] = 93 if assignment["arm"] == "new" else 90
    absent = next(a["code"] for a in plan["assignments"] if a["arm"] == "new")
    result = report(scope, p, plan, [r for r in rows if r["code"] != absent], NOW)
    assert result["paired"]["gain_pp"]["estimate"] == 2
    assert result["paired"]["gain_pp"]["roster_bounds"] == [-8.333, 8.333]
    assert result["paired"]["day7_pp"]["roster_bounds"] == [-11.667, 5]
    assert result["paired"]["independent_pp"]["roster_bounds"] == [-13.333, 3.333]
    assert "missing_can_reverse" in result["risks"]
    assert result["risks"].count("missing_can_reverse") == 1
    control = next(a["code"] for a in plan["assignments"] if a["arm"] == "usual")
    other = report(scope, p, plan, [r for r in rows if r["code"] != control], NOW)
    assert other["paired"]["gain_pp"]["roster_bounds"] == [-4.667, 12]
    assert other["paired"]["day7_pp"]["roster_bounds"] == [-5, 11.667]
    complete = report(scope, p, plan, rows, NOW)
    assert complete["paired"]["gain_pp"]["roster_bounds"] == [2, 2]
    assert "missing_can_reverse" not in complete["risks"]


def test_missing_outcomes_are_reported_as_bounds():
    scope, p = trial(12)
    plan = allocate(scope, p, NOW)
    result = report(scope, p, plan, records(plan)[:-2], NOW)
    assert result["new"]["attainment_bounds_pct"] == [83.333, 100]
    assert "incomplete" in result["risks"]
    assert result["new"]["post_observed"] == 5
    small = report(scope, p, plan, records(plan)[:-4], NOW)
    assert small["paired"]["gain_pp"]["roster_bounds"] is None


def test_balanced_reproducible_pilot_no_identifiers():
    scope, p = trial()
    plan = allocate(scope, p, NOW)
    assert allocate(scope, p, NOW) == plan
    for i in range(0, 10, 2):
        assert {r["arm"] for r in plan["assignments"][i : i + 2]} == {"usual", "new"}
    result = report(scope, p, plan, records(plan), NOW)
    assert result["pairs"] == 5 and result["new"]["attained"] == 5
    assert result["paired"]["minutes_saved_pct"]["estimate"] == 25
    assert result["paired"]["day7_pp"]["interval"] == [0, 0]
    assert result["new"]["baseline_extra_weekly"] == 60
    assert result["new"]["extra_weekly"] == 30
    assert "p000" not in json.dumps(result)


def test_missing_and_exit_are_not_success_or_zero_scores():
    scope, p = trial(14)
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    arm = plan["assignments"][0]["arm"]
    rows[0] = dict(code=rows[0]["code"], status="exit", weeks=[])
    rows[2]["day7"] = None
    rows[2]["delay_date"] = None
    rows[4].update(post=60, goal_minutes=None)
    result = report(scope, p, plan, rows, NOW)
    assert result[arm]["exit"] == 1 and result[arm]["enrolled"] == 7
    assert sum(result[a]["not_attained"] for a in ("new", "usual")) == 1
    assert result["paired"]["minutes_saved_pct"]["n"] == 5
    assert result["paired"]["day7_pp"]["n"] == 5
    assert result["incomplete"]
    assert report(scope, p, plan, rows[:-1], NOW)["incomplete"]


def test_suppress_small_and_refuse_changed_roster():
    scope, p = trial(8)
    plan = allocate(scope, p, NOW)
    assert report(scope, p, plan, records(plan), NOW) == {"suppressed": True}
    scope["codes"].pop()
    with pytest.raises(ValueError):
        report(scope, p, plan, records(plan), NOW)


@pytest.mark.parametrize(
    "case",
    [
        "expired",
        "not_reviewed",
        "same_form",
        "baseline",
        "tamper",
        "duplicate",
        "early",
        "invalid_rate",
        "impossible_time",
        "wrong_length",
    ],
)
def test_reject_invalid_evidence(case):
    scope, p = trial()
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    if case == "expired":
        scope["expires_at"] = "2020-01-01T00:00:00Z"
    if case == "not_reviewed":
        p["matched_unseen_reviewed"] = False
    if case == "same_form":
        p["post_form"] = "A"
    if case == "baseline":
        p["roster"][0]["baseline"] = []
    if case == "tamper":
        plan["assignments"][0]["arm"] = "bad"
    if case == "duplicate":
        rows.append(rows[0])
    if case == "early":
        p["start"] = "2026-11-20"
        plan = allocate(scope, p, NOW)
    if case == "invalid_rate":
        rows[0]["day7"] = [11, 10]
    if case == "impossible_time":
        rows[0]["goal_minutes"] = 999
    if case == "wrong_length":
        rows[0]["weeks"].pop()
    with pytest.raises(ValueError):
        report(scope, p, plan, rows, NOW)


def documented_trial(n=10):
    scope, p = trial(n)
    p["forms"] = {
        key: dict(
            sha256=str(i) * 64,
            rubric="math-v1",
            items=[
                dict(fingerprint=str(i + 3) * 64, topic="ineq", difficulty=1, points=40),
                dict(fingerprint=str(i + 6) * 64, topic="mono", difficulty=2, points=60),
            ],
        )
        for i, key in enumerate("ABC", 1)
    }
    for entry in p["roster"]:
        entry["pre_sha256"] = "1" * 64
    return scope, p


@pytest.mark.parametrize("draft_keys", ["ABC", "C"])
def test_draft_forms_cannot_enter_allocation_by_copying_manifest(tmp_path, draft_keys):
    from math_trial_forms import build

    build(tmp_path)
    forms = json.loads((tmp_path / "draft.json").read_text(encoding="utf8"))["forms"]
    scope, p = trial()
    p.update(forms=forms, target=3, full=4)
    for key, form in forms.items():
        if key not in draft_keys:
            form["rubric"] = "math-v1"
    for entry in p["roster"]:
        entry.update(pre=1, pre_sha256=forms["A"]["sha256"])
    with pytest.raises(ValueError, match="候审"):
        allocate(scope, p, NOW)


def test_command_verifies_actual_papers_before_writing(tmp_path, monkeypatch):
    import sys
    from hashlib import sha256

    from math_pilot import main

    scope, p = documented_trial()
    scope["expires_at"] = "2099-01-01T00:00:00Z"
    p["start"] = "2020-10-01"
    monkeypatch.chdir(tmp_path)
    for name, form in p["forms"].items():
        paper = tmp_path / name
        paper.write_bytes(name.encode())
        form["sha256"] = sha256(paper.read_bytes()).hexdigest()
    for entry in p["roster"]:
        entry["pre_sha256"] = p["forms"]["A"]["sha256"]
    (tmp_path / "scope").write_text(json.dumps(scope))
    (tmp_path / "protocol").write_text(json.dumps(p))
    args = ["pilot", "allocate", "scope", "protocol", "plan", "--papers", "A", "B", "C"]
    monkeypatch.setattr(sys, "argv", args)
    main()
    assert (tmp_path / "plan").is_file()
    rows = records(json.loads((tmp_path / "plan").read_text()))
    for row in rows:
        row.update(
            post_sha256=p["forms"]["B"]["sha256"],
            delay_sha256=p["forms"]["C"]["sha256"],
            day7=[1, 2],
            delay_date="2020-11-19",
        )
    (tmp_path / "results").write_text(json.dumps(rows))
    report_args = [
        "pilot",
        "report",
        "scope",
        "protocol",
        "report",
        *args[5:],
        "--plan",
        "plan",
        "--results",
        "results",
    ]
    monkeypatch.setattr(sys, "argv", report_args)
    main()
    checked = json.loads((tmp_path / "report").read_text(encoding="utf-8"))
    assert checked["paper_evidence"] == "files_matched"
    assert checked["delay_coverage"] == "complete"
    monkeypatch.setattr(sys, "argv", [*report_args[:4], "unchecked", *report_args[9:]])
    main()
    unchecked = json.loads((tmp_path / "unchecked").read_text(encoding="utf-8"))
    assert unchecked["paper_evidence"] == "manifest_only"
    report_args[4] = "invalid"
    args[4] = "invalid"
    (tmp_path / "C").write_bytes(b"changed")
    for command in (args, report_args):
        monkeypatch.setattr(sys, "argv", command)
        with pytest.raises(SystemExit):
            main()
        assert not (tmp_path / "invalid").exists()


@pytest.mark.parametrize("topic,shared,extra", [("ineq", 2, 0), ("mono", 1, 0), ("other", 1, 1)])
def test_delay_topic_coverage_is_separate_from_answer_coverage(topic, shared, extra):
    scope, p = documented_trial()
    delay = p["forms"]["C"]["items"]
    delay[0].update(topic=topic, difficulty=3, points=10)
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for row in rows:
        row.update(post_sha256="2" * 64, delay_sha256="3" * 64, day7=[2, 2])
    result = report(scope, p, plan, rows, NOW)
    assert result["delay_coverage"] == "complete"
    assert result["delay_topics"] == dict(reference=2, shared=shared, additional=extra)
    assert ("delay_topics_missing" in result["risks"]) == (shared < 2)
    assert ("delay_topics_added" in result["risks"]) == bool(extra)
    assert "other" not in json.dumps(result)


@pytest.mark.parametrize("change,expected", [("swap", 0), ("repeat", 100), ("skew", 83.333)])
def test_delay_mix_compares_topic_and_difficulty_together(change, expected):
    scope, p = documented_trial()
    items = p["forms"]["C"]["items"]
    if change == "swap":
        items[0]["difficulty"], items[1]["difficulty"] = 2, 1
    else:
        items.append(dict(items[0], fingerprint="a" * 64))
        if change == "repeat":
            items.append(dict(items[1], fingerprint="b" * 64))
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for row in rows:
        row.update(post_sha256="2" * 64, delay_sha256="3" * 64, day7=[2, len(items)])
    result = report(scope, p, plan, rows, NOW)
    assert result["delay_coverage"] == "complete"
    assert result["delay_topics"]["shared"] == 2
    assert result["delay_mix_overlap_pct"] == expected
    assert ("delay_mix_changed" in result["risks"]) == (expected < 100)
    assert "ineq" not in json.dumps(result)


@pytest.mark.parametrize("change", ["split", "redistribute", "reorder"])
def test_equal_total_points_do_not_hide_different_item_load(change):
    scope, p = documented_trial()
    pre, post = (p["forms"][key]["items"] for key in "AB")
    post[0]["points"] = 20
    post.append(dict(post[0], fingerprint="a" * 64))
    if change != "split":
        pre[0]["points"] = 10 if change == "redistribute" else 20
        pre.append(dict(pre[0], fingerprint="b" * 64, points=40 - pre[0]["points"]))
    post.reverse()
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for row in rows:
        row.update(post_sha256="2" * 64, delay_sha256="3" * 64, day7=[2, 2])
    result = report(scope, p, plan, rows, NOW)
    assert ("pre_post_item_load_changed" in result["risks"]) == (change != "reorder")
    assert "ineq" not in json.dumps(result)


def test_pilot_checks_delivered_forms_and_preserves_old_risk():
    scope, p = trial()
    plan = allocate(scope, p, NOW)
    unverified = report(scope, p, plan, records(plan), NOW)
    assert "forms_unverified" in unverified["risks"]
    assert unverified["delay_mix_overlap_pct"] is None
    scope, p = documented_trial()
    p["forms"]["B"]["items"].reverse()
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    with pytest.raises(ValueError):
        report(scope, p, plan, rows, NOW)
    for row in rows:
        row.update(post_sha256="2" * 64, delay_sha256="3" * 64)
    with pytest.raises(ValueError, match="延迟有效题数"):
        report(scope, p, plan, rows, NOW)
    for row in rows:
        row["day7"] = [1, 2]
    result = report(scope, p, plan, rows, NOW)
    assert "forms_unverified" not in result["risks"]
    assert "2" * 64 not in json.dumps(result)
    for key in ("post_sha256", "delay_sha256"):
        with pytest.raises(ValueError):
            report(scope, p, plan, [dict(rows[0], **{key: "1" * 64}), *rows[1:]], NOW)


@pytest.mark.parametrize(
    "issue", ["difficulty", "points", "topic", "reuse", "rubric", "pre", "copy"]
)
def test_pilot_rejects_incomparable_math_forms(issue):
    scope, p = documented_trial()
    post = p["forms"]["B"]
    if issue == "reuse":
        p["forms"]["C"]["items"][0]["fingerprint"] = "4" * 64
    elif issue == "copy":
        post["sha256"] = "1" * 64
    elif issue == "pre":
        p["roster"][0]["pre_sha256"] = "2" * 64
    elif issue == "rubric":
        post["rubric"] = "other"
    elif issue == "points":
        post["items"][0]["points"], post["items"][1]["points"] = 50, 50
    else:
        post["items"][0][issue] = "mono" if issue == "topic" else 2
    with pytest.raises(ValueError):
        allocate(scope, p, NOW)


def test_partial_delay_does_not_establish_joint_success():
    scope, protocol = documented_trial()
    plan = allocate(scope, protocol, NOW)
    rows = records(plan)
    for a, row in zip(plan["assignments"], rows, strict=True):
        row.update(post_date="2026-11-12", post_sha256="2" * 64, delay_sha256="3" * 64, day7=[2, 2])
        if a["arm"] == "new":
            row.update(day7=[1, 1], weeks=[dict(school=100, extra=30)] * 4)
    result = report(scope, protocol, plan, rows, NOW)
    assert result["joint"]["assessed"] == 0
    assert result["incomplete"] and "partial_delay" in result["risks"]
    assert result["delay_coverage"] == "incomplete"
    assert result["new"]["day7_coverage_pct"] == 50
    assert result["usual"]["day7_coverage_pct"] == 100
    metric = result["paired"]["day7_pp"]
    assert metric["estimate"] == 0 and metric["roster_bounds"] == [0, 0]
    assert metric["item_bounds"] == [-50, 0]
    assert "missing_can_reverse" in result["risks"]
    for row in rows:
        row["day7"] = [2, 2]
    complete = report(scope, protocol, plan, rows, NOW)
    assert complete["joint"]["assessed"] == len(rows) // 2
    assert "partial_delay" not in complete["risks"]
    assert complete["paired"]["day7_pp"]["item_bounds"] == [0, 0]


def test_delay_bounds_suppress_small_samples_and_unknown_forms():
    scope, protocol = trial()
    plan = allocate(scope, protocol, NOW)
    legacy = report(scope, protocol, plan, records(plan), NOW)
    assert legacy["new"]["day7_coverage_pct"] is None
    assert legacy["paper_evidence"] == "no_manifest"
    assert legacy["delay_coverage"] == "unknown"
    assert legacy["paired"]["day7_pp"]["item_bounds"] is None
    scope, protocol = documented_trial()
    plan = allocate(scope, protocol, NOW)
    rows = records(plan)
    for row in rows:
        row.update(day7=[1, 2], post_sha256="2" * 64, delay_sha256="3" * 64)
    for row in rows[4:]:
        row.update(day7=None, delay_date=None)
    result = report(scope, protocol, plan, rows, NOW)
    assert result["paired"]["day7_pp"]["item_bounds"] is None
    assert result["new"]["day7_coverage_pct"] is None
    assert result["delay_coverage"] == "incomplete"


def test_delay_item_bounds_include_absent_and_partly_observed_students():
    scope, protocol = documented_trial(12)
    plan = allocate(scope, protocol, NOW)
    rows = records(plan)
    for row in rows:
        row.update(day7=[1, 2], post_sha256="2" * 64, delay_sha256="3" * 64)
    absent = next(i for i, a in enumerate(plan["assignments"]) if a["arm"] == "new")
    partial = next(i for i, a in enumerate(plan["assignments"]) if a["arm"] == "usual")
    rows[partial]["day7"] = [1, 1]
    del rows[absent]
    result = report(scope, protocol, plan, rows, NOW)
    assert result["new"]["day7_coverage_pct"] == 83.333
    assert result["usual"]["day7_coverage_pct"] == 91.667
    assert result["paired"]["day7_pp"]["item_bounds"] == [-16.667, 8.333]
    assert result["paired"]["day7_pp"]["n"] == 5


@pytest.mark.parametrize("field", ["school", "extra"])
def test_unknown_weekly_minutes_keep_scores_without_false_saving(field):
    scope, protocol = trial(12)
    plan = allocate(scope, protocol, NOW)
    rows = records(plan)
    for assignment, row in zip(plan["assignments"], rows, strict=True):
        row["post_date"] = "2026-11-12"
        if assignment["arm"] == "new":
            row["weeks"] = [dict(school=100, extra=30) for _ in range(4)]
    row = next(row for row in rows if row["goal_minutes"] == 75)
    row["weeks"][1][field] = None
    result = report(scope, protocol, plan, rows, NOW)
    assert result["incomplete"] and "weekly_time_missing" in result["risks"]
    paired = result["paired"]
    assert paired["gain_pp"]["n"] == paired["day7_pp"]["n"] == 6
    assert paired["total_weekly"]["n"] == paired["total_weekly_change"]["n"] == 5
    assert paired["total_weekly"]["estimate"] == -20
    assert paired[field + "_weekly"]["n"] == 5
    assert paired["extra_weekly" if field == "school" else "school_weekly"]["n"] == 6
    assert paired["minutes_saved_pct"]["n"] == (6 if field == "school" else 5)
    assert result["joint"]["assessed"] == 5
    assert result["new"]["time_complete_pct"] == 83.333
    assert result["usual"]["time_complete_pct"] == 100
    row["weeks"][1][field] = 0
    complete = report(scope, protocol, plan, rows, NOW)
    assert "weekly_time_missing" not in complete["risks"]
    assert complete["joint"]["assessed"] == 6
    assert complete["paired"]["total_weekly"]["n"] == 6


def test_missing_baseline_minutes_still_prevent_allocation():
    scope, protocol = trial()
    protocol["roster"][0]["baseline"][0]["extra"] = None
    with pytest.raises(ValueError):
        allocate(scope, protocol, NOW)


def test_missing_time_tipping_point_uses_whole_pairs_and_respects_minimum():
    scope, protocol = trial(14)
    plan = allocate(scope, protocol, NOW)
    rows = records(plan)
    for assignment, row in zip(plan["assignments"], rows, strict=True):
        if assignment["arm"] == "new":
            row["weeks"] = [dict(school=100, extra=30)] * 4
    assert report(scope, protocol, plan, rows, NOW)["time_tipping_point"] is None
    for row in rows[:4]:
        row["weeks"][0] = dict(school=None, extra=30)
    result = report(scope, protocol, plan, rows, NOW)
    assert result["time_tipping_point"] == {"missing_pairs": 2, "weekly_difference_minutes": 50}
    rows[4]["weeks"][0] = dict(school=None, extra=30)
    assert report(scope, protocol, plan, rows, NOW)["time_tipping_point"] is None


@pytest.mark.parametrize("n", [10, 12])
def test_unobserved_post_is_not_a_failed_observed_pair(n):
    scope, protocol = trial(n)
    plan = allocate(scope, protocol, NOW)
    rows = records(plan)
    usual = next(i for i, a in enumerate(plan["assignments"]) if a["arm"] == "usual")
    rows[usual] = dict(code=rows[usual]["code"], status="missing", weeks=[])
    rows[usual ^ 1].update(post=70, goal_minutes=None)
    result = report(scope, protocol, plan, rows, NOW)
    assert result["paired"]["attainment_pp"]["n"] == n // 2
    observed = result["paired"]["observed_attainment_pp"]
    assert observed["n"] == n // 2 - 1
    if n == 10:
        assert observed["estimate"] is observed["interval"] is observed["roster_bounds"] is None
        assert "observed_attainment_pp" in result["risks"]
    else:
        assert observed["estimate"] == 0
        assert observed["roster_bounds"] == [-16.667, 0]
        assert "missing_can_reverse" in result["risks"]


def test_lower_post_despite_larger_gain_is_visible_on_same_pairs():
    scope, p = trial(12)
    p.update(full=200, target=150)
    for i, entry in enumerate(p["roster"]):
        entry["pre"] = 0 if i == 0 else 80
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for assignment, row in zip(plan["assignments"], rows, strict=True):
        row["post"] = 158 if assignment["arm"] == "new" else 160
    rows.pop(-1 if plan["assignments"][-1]["arm"] == "new" else -2)
    result = report(scope, p, plan, rows, NOW)
    paired = result["paired"]
    assert paired["gain_pp"]["estimate"] == 7
    assert paired["matched_pre_pp"]["estimate"] == -8
    assert paired["post_pp"]["n"] == paired["matched_pre_pp"]["n"] == 5
    assert paired["post_pp"]["estimate"] == -1
    # 五对共 -5，第六对新计划缺考，对照 80%，因此总差范围为 -85 至 15。
    assert paired["post_pp"]["roster_bounds"] == [-14.167, 2.5]
    assert "post_pp" in result["risks"]
    del rows[-2:]
    small = report(scope, p, plan, rows, NOW)["paired"]
    assert small["matched_pre_pp"]["estimate"] is None
    assert small["post_pp"]["roster_bounds"] is None


@pytest.mark.parametrize("timed", [4, 5])
def test_time_saving_reports_scores_for_exactly_the_timed_pairs(timed):
    scope, p = trial(12)
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for i, (row, assignment) in enumerate(zip(rows, plan["assignments"], strict=True)):
        if assignment["arm"] == "new":
            if i // 2 < timed:
                row["post"] = 79
            else:
                row.update(post=100, goal_minutes=None)
    result = report(scope, p, plan, rows, NOW)
    paired = result["paired"]
    assert paired["post_pp"]["estimate"] > 0
    for field in ("timed_post_pp", "timed_gain_pp"):
        stat = paired[field]
        assert stat["n"] == paired["goal_minutes_saved"]["n"] == timed
        if timed < 5:
            assert stat["estimate"] is None and stat["interval"] is None
        else:
            assert stat["estimate"] < 0
    assert ("timed_scores_lower" in result["risks"]) == (timed >= 5)


def test_time_to_target_shows_absolute_minutes_saved_for_same_pairs():
    scope, p = trial(12)
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    rows[0]["goal_minutes"] = None
    paired = report(scope, p, plan, rows, NOW)["paired"]
    saved = paired["goal_minutes_saved"]
    assert saved["n"] == paired["minutes_saved_pct"]["n"] == 5
    assert saved["estimate"] == 25
    assert saved["interval"] == [25, 25]
    assert "goal_minutes_saved" not in report(scope, p, plan, rows, NOW)["risks"]


def test_average_percent_saved_can_hide_more_minutes_to_target():
    scope, p = trial(40)
    p["target"] = 80
    plan = allocate(scope, p, NOW)
    rows = records(plan)
    for i, (assignment, row) in enumerate(zip(plan["assignments"], rows, strict=True)):
        usual, new = (2, 1) if i < 36 else (80, 120)
        row["goal_minutes"] = usual if assignment["arm"] == "usual" else new
    result = report(scope, p, plan, rows, NOW)
    assert result["paired"]["minutes_saved_pct"]["estimate"] == 40
    assert result["paired"]["goal_minutes_saved"]["estimate"] == -3.1
    assert "minutes_saved_pct" not in result["risks"]
    assert "goal_minutes_saved" in result["risks"]
