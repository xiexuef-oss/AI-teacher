"""数学复测离线排期对照。以相对到期日和预计分钟排期，不导出学生资料。

只模拟到期窗口内的容量，不模拟答题结果或推断记忆效果。
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from heapq import nsmallest
from itertools import pairwise

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutor_api.models import Attempt, Question, ReviewCompletionRecord, ReviewItem, StudySession
from tutor_api.services import grading
from tutor_api.services.task_planner import MAX_REVIEWS, estimated_minutes


@dataclass(frozen=True)
class Due:
    day: int
    minutes: int


@dataclass
class Replay:
    scheduled: list[int | None]
    backlog: list[int]

    @property
    def late_days(self) -> int:
        """窗口内每日未排入的到期题数之和，含窗口结束时仍积压的题。"""
        return sum(self.backlog)


def _replay(rows: list[Due], budgets: list[int], adaptive: bool) -> Replay:
    result = Replay([None] * len(rows), [])
    pending = sorted(range(len(rows)), key=lambda i: rows[i].day)
    for day, budget in enumerate(budgets):
        due = [i for i in pending if rows[i].day <= day]
        chosen = []
        remaining = budget
        for i in due:
            if rows[i].minutes <= remaining:
                chosen.append(i)
                remaining -= rows[i].minutes
                if len(chosen) == MAX_REVIEWS:
                    break
        if adaptive and chosen and len(chosen) < MAX_REVIEWS:
            # 保护最早可排的一题。只有能多安排题目时才改变先到先排的顺序。
            first = chosen[0]
            alternative = [first]
            remaining = budget - rows[first].minutes
            for i in nsmallest(
                MAX_REVIEWS - 1, (i for i in due if i != first), key=lambda i: rows[i].minutes
            ):
                if rows[i].minutes > remaining:
                    break
                alternative.append(i)
                remaining -= rows[i].minutes
            if len(alternative) > len(chosen):
                chosen = alternative
        for i in chosen:
            result.scheduled[i] = day
            pending.remove(i)
        result.backlog.append(len(due) - len(chosen))
    return result


def compare(rows: list[Due], budgets: list[int]) -> tuple[Replay, Replay]:
    if any(row.minutes <= 0 for row in rows) or any(b < 0 for b in budgets):
        raise ValueError("预计用时必须为正，预算不能为负")
    fixed = _replay(rows, budgets, False)
    candidate = _replay(rows, budgets, True)
    if (
        not budgets
        or candidate.backlog[-1] > fixed.backlog[-1]
        or candidate.late_days > fixed.late_days
    ):
        return fixed, fixed
    if candidate.backlog[-1] == fixed.backlog[-1] and candidate.late_days == fixed.late_days:
        return fixed, fixed
    return fixed, candidate


@dataclass(frozen=True)
class Recovery:
    """同题已核实的失败日与随后无辅助首答通过日，相对回放首日。"""

    last_pass: int
    previous_failure: int


def compare_intervals(
    rows: list[Due],
    budgets: list[int],
    history: dict[int, Recovery],
    *,
    intervals: tuple[int, ...],
) -> tuple[Replay, Replay]:
    """只对照间隔差异。固定组与候选组共用同一个容量排期，预算须事先给定。

    失败重置到首阶段，首次重新通过后才可试缩短第二段一天。
    保留已排题的时间，且不把未到窗口的题提前算作完成。
    """
    if not intervals or intervals[0] <= 0 or any(a >= b for a, b in pairwise(intervals)):
        raise ValueError("间隔必须为递增的正天数")
    if any(i < 0 or i >= len(rows) for i in history):
        raise ValueError("找不到对应复测题")
    _, fixed = compare(rows, budgets)
    if len(intervals) < 2 or intervals[1] - 1 <= intervals[0]:
        return fixed, fixed
    result = Replay(fixed.scheduled.copy(), fixed.backlog.copy())
    spare = budgets.copy()
    slots = [MAX_REVIEWS] * len(budgets)
    for row, day in zip(rows, fixed.scheduled, strict=True):
        if day is not None:
            spare[day] -= row.minutes
            slots[day] -= 1
    for i in sorted(history, key=lambda j: (rows[j].day, rows[j].minutes, j)):
        row, record = rows[i], history[i]
        earlier = row.day - 1
        scheduled = fixed.scheduled[i]
        if (
            not 0 < row.day < len(budgets)
            or record.last_pass - record.previous_failure < intervals[0]
            or row.day - record.last_pass != intervals[1]
            or (scheduled is not None and scheduled <= row.day)
            or slots[earlier] == 0
            or spare[earlier] < row.minutes
        ):
            continue
        result.scheduled[i] = earlier
        slots[earlier] -= 1
        spare[earlier] -= row.minutes
        for day in range(row.day, scheduled if scheduled is not None else len(budgets)):
            result.backlog[day] -= 1
    return fixed, result


def replay_math(
    db: Session, student_id: str, now: datetime, budgets: list[int], intervals: list[timedelta]
) -> tuple[Replay, Replay]:
    """仅供已授权的离线试点读取个人排期快照，不写回到期日。"""
    if any(delay != timedelta(days=delay.days) for delay in intervals):
        raise ValueError("按日回放不能使用分钟级调试间隔")
    today = now.astimezone(UTC).date()
    items = db.execute(
        select(ReviewItem, Question)
        .join(Question, Question.id == ReviewItem.question_id)
        .where(
            ReviewItem.student_id == student_id,
            ReviewItem.status == "scheduled",
            ReviewItem.updated_at <= now,
            Question.subject == "math",
            Question.status == "published",
            Question.answer_mode.not_in(grading.SUBJECTIVE_MODES),
        )
        .order_by(ReviewItem.due_at, ReviewItem.id)
    )
    rows, history = [], {}
    for i, (item, question) in enumerate(items):
        rows.append(Due((item.due_at.date() - today).days, estimated_minutes(question)))
        if item.stage != 1 or item.last_result != "passed" or len(intervals) < 2:
            continue
        record = ReviewCompletionRecord
        recent = db.execute(
            select(
                record,
                Attempt.evaluation_state,
                Attempt.is_correct,
                Attempt.independent,
                StudySession.question_version,
            )
            .join(Attempt, Attempt.id == record.first_attempt_id)
            .join(StudySession, StudySession.id == Attempt.session_id)
            .where(
                record.review_id == item.id,
                record.student_id == student_id,
                record.question_id == question.id,
                StudySession.student_id == student_id,
                StudySession.question_id == question.id,
                record.completed_at <= now,
            )
            .order_by(record.completed_at.desc())
            .limit(2)
        ).all()
        if len(recent) != 2 or any(
            r.state != "completed"
            or state != "verified"
            or version != question.version
            or not independent
            for r, state, _, independent, version in recent
        ):
            continue
        passed, failed = recent[0][0], recent[1][0]
        if (
            passed.first_attempt_id == item.last_attempt_id
            and passed.result == "passed"
            and recent[0].is_correct
            and failed.result == "failed"
            and recent[1].is_correct is False
            and passed.completed_at - failed.completed_at >= intervals[0]
            and passed.completed_at + intervals[1] == item.due_at
        ):
            history[i] = Recovery(
                (passed.completed_at.date() - today).days, (failed.completed_at.date() - today).days
            )
    return compare_intervals(rows, budgets, history, intervals=tuple(d.days for d in intervals))
