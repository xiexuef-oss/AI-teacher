from tools.review_replay import Due, compare


def test_replay_preserves_oldest_and_only_moves_when_it_reduces_backlog():
    rows = [Due(0, 4), Due(0, 7), Due(0, 4), Due(0, 4)]
    fixed, adaptive = compare(rows, [12, 7])
    assert fixed.backlog == [2, 1]
    assert adaptive.backlog == [1, 0]
    assert adaptive.scheduled == [0, 1, 0, 0]
    assert adaptive.late_days == 1
    assert [row.day for row in rows] == [0] * 4
    assert compare([Due(0, 7), Due(0, 4), Due(0, 4)], [8])[1].scheduled == [0, None, None]


def test_replay_keeps_unfinished_and_future_separate_and_respects_limits():
    fixed, adaptive = compare([Due(2, 4), Due(0, 8)] + [Due(0, 4)] * 4, [0, 16])
    assert fixed == adaptive
    assert adaptive.backlog == [5, 2]
    assert adaptive.scheduled == [None, 1, 1, 1, None, None]
    assert adaptive.late_days == 7


def test_short_first_must_not_strand_long_reviews():
    fixed, adaptive = compare([Due(0, m) for m in [4, 7] * 3], [12] * 3)
    assert fixed.backlog == [4, 2, 0]
    assert adaptive == fixed


def test_shorter_interval_only_after_recovery_and_only_when_it_saves_waiting():
    from tools.review_replay import Recovery, compare_intervals

    rows = [Due(2, 4), Due(2, 5)]
    history = {1: Recovery(last_pass=-1, previous_failure=-2)}
    fixed, adaptive = compare_intervals(rows, [0, 5, 4], history, intervals=(1, 3, 7))
    assert fixed.scheduled == [2, None]
    assert adaptive.scheduled == [2, 1]
    assert adaptive.backlog == [0, 0, 0]
    assert [r.day for r in rows] == [2, 2]
    # 原日有余量时不缩短间隔。缺少失败后独立通过的证据也不得提前。
    assert compare_intervals(rows, [0, 5, 9], history, intervals=(1, 3, 7))[1].scheduled == [2, 2]
    assert compare_intervals(rows, [0, 5, 4], {}, intervals=(1, 3, 7))[1] == fixed


def test_interval_never_uses_future_evidence_or_borrows_from_due_or_future_window():
    from tools.review_replay import Recovery, compare_intervals

    rows = [Due(1, 4), Due(2, 4), Due(3, 4), Due(4, 4)]
    history = {
        i: Recovery(last_pass=r.day - 3, previous_failure=r.day - 4) for i, r in enumerate(rows)
    }
    fixed, adaptive = compare_intervals(rows, [4, 4, 0], history, intervals=(1, 3, 7))
    assert fixed == adaptive
    assert fixed.scheduled == [1, None, None, None]


def test_adaptive_never_hides_backlog_or_advances_first_retest():
    from tools.review_replay import Recovery, compare_intervals

    rows = [Due(0, 7), Due(1, 4), Due(2, 4)]
    history = {
        1: Recovery(last_pass=0, previous_failure=-1),
        2: Recovery(last_pass=-1, previous_failure=-2),
    }
    fixed, adaptive = compare_intervals(rows, [4, 4, 0], history, intervals=(1, 3, 7))
    assert fixed == adaptive
    assert adaptive.backlog == [1, 1, 2]
    fixed, adaptive = compare_intervals(
        [Due(1, 4)], [4, 0], {0: Recovery(last_pass=0, previous_failure=-1)}, intervals=(1, 3, 7)
    )
    assert adaptive == fixed
    assert adaptive.scheduled == [None]
