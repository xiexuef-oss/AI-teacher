"""V15-038. Offline paired mathematics pilot. No access to user databases or models."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import file_digest, sha256
from pathlib import Path
from random import Random
from statistics import mean
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, model_validator

Code = Annotated[str, Field(pattern=r"^p[0-9]{4,8}$")]
Minutes = Annotated[int, Field(ge=0, le=10080)]
Count = Annotated[int, Field(ge=0)]
Score = Annotated[float, Field(ge=0, allow_inf_nan=False)]
MIN = 5
SAVING_TARGET = 20
DRAFT_RUBRIC = "draft-numeric-v1"
ZONE = timezone(timedelta(hours=8))


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Scope(Record):
    purpose: Literal["math_pilot_v15"]
    expires_at: AwareDatetime
    codes: list[Code]


class Week(Record):
    school: Minutes | None
    extra: Minutes | None

    @model_validator(mode="after")
    def valid(self):
        if self.school is not None and self.extra is not None and self.school + self.extra > 10080:
            raise ValueError("周时间超限")
        return self


Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Label = Annotated[str, Field(pattern=r"^\S+$")]


class FormItem(Record):
    fingerprint: Digest
    topic: Label
    difficulty: int = Field(gt=0)
    points: Score = Field(gt=0)


class Form(Record):
    sha256: Digest
    rubric: Label
    items: list[FormItem] = Field(min_length=1)

    def distribution(self):
        weights = defaultdict(Decimal)
        for item in self.items:
            weights[item.topic, item.difficulty] += Decimal(str(item.points))
        return weights

    def item_load(self):
        return Counter((i.topic, i.difficulty, i.points) for i in self.items)


class BaselineWeek(Week):
    school: Minutes
    extra: Minutes


class Entry(Record):
    pre_sha256: Digest | None = None
    code: Code
    pre: Score
    baseline: tuple[BaselineWeek, BaselineWeek]


class Protocol(Record):
    start: date
    weeks: int = Field(ge=4, le=6)
    target: Score
    full: Score
    pre_form: str = Field(min_length=1)
    post_form: str = Field(min_length=1)
    delay_form: str = Field(min_length=1)
    matched_unseen_reviewed: Literal[True]
    forms: dict[str, Form] | None = None
    seed: int
    roster: list[Entry] = Field(min_length=2)


class Result(Record):
    code: Code
    status: Literal["complete", "exit", "missing"]
    weeks: list[Week]
    goal_minutes: int | None = Field(default=None, gt=0)
    post_sha256: Digest | None = None
    delay_sha256: Digest | None = None
    post: Score | None = None
    post_date: date | None = None
    independent: tuple[Count, Count] | None = None
    day7: tuple[Count, Count] | None = None
    delay_date: date | None = None


def parse(model, data):
    return TypeAdapter(model).validate_json(json.dumps(data, allow_nan=False))


def _check_forms(p):
    if p.forms is None:
        if any(e.pre_sha256 for e in p.roster):
            raise ValueError("缺少试卷清单")
        return
    if set(p.forms) != {p.pre_form, p.post_form, p.delay_form}:
        raise ValueError("试卷清单与方案编号不符")
    if any(form.rubric.casefold() == DRAFT_RUBRIC for form in p.forms.values()):
        raise ValueError("试卷仍使用候审评分规则，请核对独立审校后的正式版本")
    prints = [item.fingerprint for form in p.forms.values() for item in form.items]
    if len({form.sha256 for form in p.forms.values()}) != 3 or len(set(prints)) != len(prints):
        raise ValueError("试卷或试题重复")
    pre, post = p.forms[p.pre_form], p.forms[p.post_form]
    weights = pre.distribution()
    if (
        pre.rubric != post.rubric
        or sum(weights.values()) != Decimal(str(p.full))
        or weights != post.distribution()
        or any(e.pre_sha256 != pre.sha256 for e in p.roster)
    ):
        raise ValueError("前后测满分、知识点难度分布、评分口径或实发前测不符")


def _plan(scope, protocol, now):
    s = parse(Scope, scope)
    p = parse(Protocol, protocol)
    codes = {e.code for e in p.roster}
    if (
        s.expires_at <= now
        or codes != set(s.codes)
        or len(codes) != len(p.roster)
        or len(s.codes) != len(codes)
    ):
        raise ValueError("授权过期、名单不匹配或编号重复")
    if len(codes) % 2 or now.astimezone(ZONE).date() < p.start + timedelta(weeks=2):
        raise ValueError("需偶数名参与者且两周基线已结束")
    forms = {v.strip().casefold() for v in (p.pre_form, p.post_form, p.delay_form)}
    if (
        "" in forms
        or len(forms) != 3
        or not 0 < p.target <= p.full
        or any(e.pre >= p.target for e in p.roster)
    ):
        raise ValueError("须用不同的审校卷，入组前测须低于预设目标")
    _check_forms(p)
    rng = Random(p.seed)
    pair = []
    for i, e in enumerate(sorted(p.roster, key=lambda e: (e.pre, e.code))):
        if not i % 2:
            arms = ["usual", "new"]
            rng.shuffle(arms)
        pair.append(dict(code=e.code, arm=arms[i % 2]))
    digest = sha256(json.dumps(protocol, sort_keys=True).encode()).hexdigest()
    return p, dict(digest=digest, assignments=pair)


def _dated_plan(plan, day):
    stamp = day.isoformat()
    digest = sha256(f"{plan['digest']}:{stamp}".encode()).hexdigest()
    return dict(plan, allocation_day=stamp, digest=digest)


def allocate(scope, protocol, now):
    return _dated_plan(_plan(scope, protocol, now)[1], now.astimezone(ZONE).date())


def _avg(values):
    values = [v for v in values if v is not None]
    return round(mean(values), 3) if len(values) >= MIN else None


def _summary(group):
    result = dict(
        enrolled=len(group),
        attained=sum(r["attained"] for r in group),
        not_attained=sum(r["below"] for r in group),
    )
    for status in ("exit", "missing"):
        result[status] = sum(r["status"] == status for r in group)
    result["time_complete_pct"] = round(
        100 * sum(r["total_weekly"] is not None for r in group) / len(group), 3
    )
    result["attainment_pct"] = round(100 * result["attained"] / len(group), 3)
    result["attainment_bounds_pct"] = [
        result["attainment_pct"],
        round(100 * (len(group) - result["not_attained"]) / len(group), 3),
    ]
    for field in (
        "baseline_school_weekly",
        "baseline_extra_weekly",
        "baseline_total_weekly",
        "total_weekly",
        "total_weekly_change",
        "school_weekly",
        "extra_weekly",
        "pre",
        "post",
        "gain_pp",
        "independent_pp",
        "day7_pp",
        "goal_minutes",
    ):
        values = [r[field] for r in group]
        result[field] = _avg(values)
        result[field + "_observed"] = sum(v is not None for v in values)
    # 分母是全组分配的延迟卷题数，缺考者仍占名额。没有清单时不能推算覆盖。
    result["day7_coverage_pct"] = (
        _avg(r["day7_coverage_pct"] for r in group) if result["day7_pp_observed"] >= MIN else None
    )
    return result


def _interval(diffs):
    n = len(diffs)
    if n < MIN:
        return dict(n=n, estimate=None, interval=None)
    rng = Random(38)
    estimates = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(2000))
    return dict(n=n, estimate=mean(diffs), interval=[estimates[49], estimates[1949]])


def _measure(e, r, p, due):
    if len(r.weeks) > p.weeks or (
        r.status == "complete" and (len(r.weeks) != p.weeks or r.post is None)
    ):
        raise ValueError("干预记录或后测不完整")
    for form, outcome, digest in (
        (p.post_form, r.post, r.post_sha256),
        (p.delay_form, r.day7, r.delay_sha256),
    ):
        if p.forms is None:
            if digest:
                raise ValueError("缺少试卷清单")
        elif (outcome is not None or digest) and digest != p.forms[form].sha256:
            raise ValueError("实发卷摘要缺失或不符")
    size = len(p.forms[p.delay_form].items) if p.forms else None
    hits, valid = r.day7 or (0, 0)
    if size and valid > size:
        raise ValueError("延迟有效题数超出试卷")
    if r.post is not None and r.post > p.full:
        raise ValueError("后测超出满分")
    if r.post_date is not None and (r.post is None or r.post_date != due - timedelta(days=7)):
        raise ValueError("后测日期与试点方案或后测成绩不符")
    if (r.day7 is None) != (r.delay_date is None) or (r.delay_date and r.delay_date != due):
        raise ValueError("延迟测验日期不符")
    for counts in (r.independent, r.day7):
        if counts and (counts[0] > counts[1] or not counts[1]):
            raise ValueError("有效作答计数错误")
    attained = r.post is not None and r.post >= p.target
    # 缺测周只用于校验物理上限，不给实际用时插值。
    extra_limit = sum(w.extra if w.extra is not None else 10080 - (w.school or 0) for w in r.weeks)
    if r.goal_minutes is not None and (not attained or r.goal_minutes > extra_limit):
        raise ValueError("达标额外分钟超限或未达标")

    def pct(counts):
        return 100 * counts[0] / counts[1] if counts else None

    baseline = mean(w.school + w.extra for w in e.baseline)

    def weekly(values):
        measured = [v for v in values if v is not None]
        return mean(measured) if len(measured) == p.weeks else None

    school = weekly(w.school for w in r.weeks)
    extra = weekly(w.extra for w in r.weeks)
    total = (
        mean(w.school + w.extra for w in r.weeks)
        if school is not None and extra is not None
        else None
    )
    return dict(
        status=r.status,
        attained=attained,
        below=r.post is not None and not attained,
        attainment_pp=100 * int(attained),
        observed_attainment_pp=100 * int(attained) if r.post is not None else None,
        pre=e.pre,
        post=r.post,
        dated=r.post_date is not None,
        matched_pre_pp=100 * e.pre / p.full if r.post is not None else None,
        post_pp=100 * r.post / p.full if r.post is not None else None,
        gain_pp=100 * (r.post - e.pre) / p.full if r.post is not None else None,
        baseline_school_weekly=mean(w.school for w in e.baseline),
        baseline_extra_weekly=mean(w.extra for w in e.baseline),
        baseline_total_weekly=baseline,
        total_weekly=total,
        total_weekly_change=total - baseline if total is not None else None,
        school_weekly=school,
        extra_weekly=extra,
        goal_minutes=r.goal_minutes if extra is not None else None,
        independent_pp=pct(r.independent),
        independent=r.independent,
        day7=r.day7,
        day7_pp=pct(r.day7),
        day7_coverage_pct=100 * valid / size if size else None,
        partial_delay=bool(size and 0 < valid < size),
        day7_range=(hits, hits + size - valid) if size else None,
    )


def _roster_bounds(pairs, field, full):
    """固定已观测值，对缺测双方取相反极端，保留全部基线和配对。"""

    def value(row, upper):
        if row[field] is not None:
            return row[field]
        score = 100 if upper else 0
        return score - 100 * row["pre"] / full if field == "gain_pp" else score

    return [
        mean(value(b, upper) - value(a, not upper) for a, b in pairs) for upper in (False, True)
    ]


def _faster_transfer(pairs):
    """观察周总用时和相对基线用时都更低的配对，保留未达标者。"""
    differences = [
        new["day7_pp"] - usual["day7_pp"]
        for usual, new in pairs
        if all(
            r["status"] == "complete"
            and r["dated"]
            and r["total_weekly"] is not None
            and r["day7_pp"] is not None
            and not r["partial_delay"]
            for r in (usual, new)
        )
        and new["total_weekly"] < usual["total_weekly"]
        and new["total_weekly_change"] < usual["total_weekly_change"]
    ]
    if len(differences) < MIN:
        return None
    return dict(
        n=len(differences),
        lower_pct=round(100 * sum(d < 0 for d in differences) / len(differences), 3),
        mean_difference_pp=round(mean(differences), 3),
    )


def _joint(pairs):
    """同一配对同时满足时间和学习条件的描述性比例，缺测不推断。"""
    assessed = met = comparable = 0
    for usual, new in pairs:
        if not all(
            r["status"] == "complete"
            and r["dated"]
            and r["total_weekly"] is not None
            and r["goal_minutes"] is not None
            and r["independent_pp"] is not None
            and r["day7_pp"] is not None
            and not r["partial_delay"]
            for r in (usual, new)
        ):
            continue
        assessed += 1
        meets_goal = (
            100 * new["goal_minutes"] <= (100 - SAVING_TARGET) * usual["goal_minutes"]
            and new["total_weekly"] < usual["total_weekly"]
            and new["total_weekly_change"] < usual["total_weekly_change"]
            and all(new[k] >= usual[k] for k in ("post", "gain_pp", "independent_pp", "day7_pp"))
        )
        met += meets_goal
        comparable += meets_goal and new["independent"][1] >= usual["independent"][1]
    missing = len(pairs) - assessed
    result = dict(assessed=assessed, unassessed=missing, met_pct=None, bounds_pct=None)
    if assessed >= MIN:
        result["met_pct"] = round(100 * met / assessed, 3)
        result["bounds_pct"] = [round(100 * n / len(pairs), 3) for n in (met, met + missing)]
    return result, comparable, comparable < met


def _attempt_weighted(pairs, field, risks):
    """与按人平均使用同一批配对，检查作答量不均是否改变比较方向。"""
    from fractions import Fraction

    observed = [(a[field], b[field]) for a, b in pairs if a[field] and b[field]]
    if len(observed) < MIN:
        return None
    result = {}
    rates = []
    for index, arm in enumerate(("usual", "new")):
        correct = sum(pair[index][0] for pair in observed)
        valid = sum(pair[index][1] for pair in observed)
        rates.append(Fraction(correct, valid))
        result[arm] = dict(correct=correct, valid=valid, pct=round(100 * correct / valid, 3))
    delta = rates[1] - rates[0]
    by_person = sum(Fraction(*b) - Fraction(*a) for a, b in observed)
    if (delta < 0) != (by_person < 0):
        risks.append(f"{field}_weighting_reversal")
    return dict(pairs=len(observed), difference_pp=round(float(100 * delta), 3), **result)


def _item_mix_overlap(reference: Form, delayed: Form):
    """按题数比较联合占比。先通分，风险判断不受百分比舍入影响。"""
    a = Counter((item.topic, item.difficulty) for item in reference.items)
    b = Counter((item.topic, item.difficulty) for item in delayed.items)
    n, m = len(reference.items), len(delayed.items)
    shared = sum(min(count * m, b[key] * n) for key, count in a.items())
    return shared, n * m


def report(scope, protocol, plan, rows, now):
    p, expected = _plan(scope, protocol, now)
    due = p.start + timedelta(weeks=3 + p.weeks)
    today = now.astimezone(ZONE).date()
    intervention = p.start + timedelta(weeks=2)
    allocation_day = None
    if isinstance(plan, dict) and "allocation_day" in plan:
        allocation_day = date.fromisoformat(plan["allocation_day"])
        if not intervention <= allocation_day <= today:
            raise ValueError("分组时间早于基线结束或晚于报告日")
        expected = _dated_plan(expected, allocation_day)
    if plan != expected or today < due:
        raise ValueError("分配记录不匹配或延迟测验尚未到期")
    results = parse(list[Result], rows)
    roster = {e.code: e for e in p.roster}
    indexed = {r.code: r for r in results}
    if len(indexed) != len(results) or not indexed.keys() <= roster.keys():
        raise ValueError("重复或未授权结果")
    groups = {"usual": [], "new": []}
    incomplete = False
    for assignment in expected["assignments"]:
        code = assignment["code"]
        r = indexed.get(code) or Result(code=code, status="missing", weeks=[])
        values = _measure(roster[code], r, p, due)
        incomplete |= (
            r.status != "complete"
            or not r.day7
            or values["partial_delay"]
            or values["total_weekly"] is None
            or not r.independent
            or (values["attained"] and not r.goal_minutes)
        )
        groups[assignment["arm"]].append(values)
    if len(groups["new"]) < MIN:
        return {"suppressed": True}
    pairs = list(zip(groups["usual"], groups["new"], strict=True))
    paired = {}
    for field in (
        "attainment_pp",
        "observed_attainment_pp",
        "matched_pre_pp",
        "post_pp",
        "gain_pp",
        "independent_pp",
        "day7_pp",
        "extra_weekly",
        "school_weekly",
        "total_weekly",
        "total_weekly_change",
    ):
        paired[field] = _interval(
            [b[field] - a[field] for a, b in pairs if a[field] is not None and b[field] is not None]
        )
    timed_attainers = [
        (usual, new)
        for usual, new in pairs
        if usual["goal_minutes"] is not None and new["goal_minutes"] is not None
    ]
    times = [(a["goal_minutes"], b["goal_minutes"]) for a, b in timed_attainers]
    paired["goal_minutes_saved"] = _interval([a - b for a, b in times])
    paired["minutes_saved_pct"] = _interval([100 * (a - b) / a for a, b in times])
    risks = ["incomplete"] if incomplete else []
    # 节时分母只含双方达标且计时有效的配对，另看同一批人的成绩变化。
    for field in ("post_pp", "gain_pp"):
        paired[f"timed_{field}"] = _interval([b[field] - a[field] for a, b in timed_attainers])
    if len(timed_attainers) >= MIN and any(
        paired[field]["estimate"] < 0 for field in ("timed_post_pp", "timed_gain_pp")
    ):
        risks.append("timed_scores_lower")
    weighted = {field: _attempt_weighted(pairs, field, risks) for field in ("independent", "day7")}
    coverage = "unknown"
    delay_topics = None
    delay_mix_overlap_pct = None
    if p.forms is None:
        risks.append("forms_unverified")
    else:
        pre, post = p.forms[p.pre_form], p.forms[p.post_form]

        if pre.item_load() != post.item_load():
            risks.append("pre_post_item_load_changed")
        shared, total_items = _item_mix_overlap(pre, p.forms[p.delay_form])
        delay_mix_overlap_pct = round(100 * shared / total_items, 3)
        if shared < total_items:
            risks.append("delay_mix_changed")
        reference = {item.topic for item in pre.items}
        delayed = {item.topic for item in p.forms[p.delay_form].items}
        delay_topics = dict(
            reference=len(reference),
            shared=len(reference & delayed),
            additional=len(delayed - reference),
        )
        if reference - delayed:
            risks.append("delay_topics_missing")
        if delayed - reference:
            risks.append("delay_topics_added")
        full_delay = all(r["day7_coverage_pct"] == 100 for pair in pairs for r in pair)
        coverage = "complete" if full_delay else "incomplete"
    for field in ("observed_attainment_pp", "post_pp", "gain_pp", "independent_pp", "day7_pp"):
        metric = paired[field]
        bounds = _roster_bounds(pairs, field, p.full) if metric["n"] >= MIN else None
        metric["roster_bounds"] = [round(value, 3) for value in bounds] if bounds else None
        if (
            bounds
            and metric["n"] < len(pairs)
            and bounds[0] < 0 <= metric["estimate"]
            and "missing_can_reverse" not in risks
        ):
            risks.append("missing_can_reverse")
    delay = paired["day7_pp"]
    delay["item_bounds"] = None
    if any(row["partial_delay"] for pair in pairs for row in pair):
        risks.append("partial_delay")
    if p.forms and delay["n"] >= MIN:
        # 只做敏感性分析。对未观测题分别取两端，不改变有效作答正确率。
        total = len(pairs) * len(p.forms[p.delay_form].items)
        changes = [
            sum(b["day7_range"][i] - a["day7_range"][1 - i] for a, b in pairs) for i in (0, 1)
        ]
        delay["item_bounds"] = [round(100 * change / total, 3) for change in changes]
        if (
            "partial_delay" in risks
            and changes[0] < 0 <= delay["estimate"]
            and "missing_can_reverse" not in risks
        ):
            risks.append("missing_can_reverse")
    joint, comparable, fewer_attempts = _joint(pairs)
    comparable_pct = None
    if joint["assessed"] >= MIN:
        comparable_pct = round(100 * comparable / joint["assessed"], 3)
        if fewer_attempts:
            risks.append("joint_depends_on_fewer_attempts")
    faster_transfer = _faster_transfer(pairs)
    if faster_transfer and faster_transfer["lower_pct"] > 0:
        risks.append("faster_but_lower_transfer")
    if any(r["post"] is not None and not r["dated"] for pair in pairs for r in pair):
        risks.append("post_timing_unverified")
    if joint["assessed"] < MIN:
        risks.append("joint_evidence_insufficient")
    elif joint["met_pct"] == 0:
        risks.append("no_joint_match")
    if allocation_day != intervention:
        risks.append("allocation_timing_unverified")
    for field in (
        "attainment_pp",
        "observed_attainment_pp",
        "independent_pp",
        "day7_pp",
        "post_pp",
        "gain_pp",
        "minutes_saved_pct",
    ):
        interval = paired[field]["interval"]
        if interval is None or interval[0] < (SAVING_TARGET if field == "minutes_saved_pct" else 0):
            risks.append(field)
    saved_minutes = paired["goal_minutes_saved"]["interval"]
    if saved_minutes is None or saved_minutes[0] <= 0:
        risks.append("goal_minutes_saved")
    if paired["minutes_saved_pct"]["n"] < len(pairs):
        risks.append("attainers_only")
    # 达标前课外时间与整段干预的学习负担是两个不同问题。
    tipping = None
    measured_pairs = paired["total_weekly"]["n"]
    absent = len(pairs) - measured_pairs
    if absent:
        risks.append("weekly_time_missing")
        if measured_pairs >= MIN:
            observed_sum = sum(
                b["total_weekly"] - a["total_weekly"]
                for a, b in pairs
                if a["total_weekly"] is not None and b["total_weekly"] is not None
            )
            tipping = dict(
                missing_pairs=absent, weekly_difference_minutes=round(-observed_sum / absent, 3)
            )
    if paired["total_weekly"]["interval"] is None:
        risks.append("time_evidence_insufficient")
    else:
        if paired["total_weekly"]["interval"][1] >= 0:
            risks.append("total_time_not_lower")
        if paired["total_weekly_change"]["interval"][1] >= 0:
            risks.append("baseline_adjusted_time_not_lower")
    # 先按原始区间判定风险，避免略低于目标的结果因显示精度而达标。
    for metric in paired.values():
        if metric["interval"] is not None:
            metric["estimate"] = round(metric["estimate"], 3)
            metric["interval"] = [round(value, 3) for value in metric["interval"]]
    return dict(
        pairs=len(pairs),
        paper_evidence="manifest_only" if p.forms else "no_manifest",
        delay_coverage=coverage,
        delay_topics=delay_topics,
        delay_mix_overlap_pct=delay_mix_overlap_pct,
        risks=risks,
        exploratory_target_pct=SAVING_TARGET,
        joint=joint,
        joint_same_or_more_attempts_pct=comparable_pct,
        joint_volume_note="在同一批可判断配对中，额外要求新计划的有效独立首答题数不少于原计划。比例下降时请核对题目难度、覆盖和漏记情况，少练也可能是有效减负。",
        faster_transfer=faster_transfer,
        time_tipping_point=tipping,
        attempt_weighted=weighted,
        weighting_note="独立首答和7天迁移仅比较双方均有记录的配对。按人平均反映学生表现，按题汇总更受作答量大的学生影响。若对是否下降的判断不一致，须复核题量与难度。",
        incomplete=incomplete,
        paired=paired,
        **{name: _summary(values) for name, values in groups.items()},
        warning="仅探索性描述。全组达标率为已确认达标人数占全部入组人数的比例，另列双方均有后测的配对达标率差及全组可能范围。达标用时只含双方均达标且有计时的配对。另核对校内与课外总用时、相对基线变化、全组达标率、同一批配对的前测差、后测差和增幅差、独立首答、7天迁移、整卷覆盖、缺测和区间。不得据此宣称节时或提分。",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["allocate", "report"])
    parser.add_argument("scope", type=Path)
    parser.add_argument("protocol", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--results", type=Path)
    parser.add_argument(
        "--papers",
        nargs=3,
        type=Path,
        metavar=("PRE", "POST", "DELAY"),
        help="按前测、后测、延迟测验顺序核对三份定稿原文件",
    )
    args = parser.parse_args()

    def unique_fields(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            parser.error("输入 JSON 存在重复字段，请核对授权、方案、分配记录和结果文件。")
        return fields

    def read(path):
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)

    try:
        now = datetime.now(UTC)
        scope, protocol = read(args.scope), read(args.protocol)
        if args.action == "allocate":
            data = allocate(scope, protocol, now)
        else:
            if not args.plan or not args.results:
                parser.error("报告需要 --plan 和 --results")
            data = report(scope, protocol, read(args.plan), read(args.results), now)
        if args.papers:
            p = parse(Protocol, protocol)
            if not p.forms:
                parser.error("核对原文件需要方案中的试卷清单")
            names = (p.pre_form, p.post_form, p.delay_form)
            for name, path in zip(names, args.papers, strict=True):
                with path.open("rb") as paper:
                    if file_digest(paper, "sha256").hexdigest() != p.forms[name].sha256:
                        parser.error("定稿试卷与清单不符，请核对文件版本及前测、后测、延迟卷顺序")
            if args.action == "report" and not data.get("suppressed"):
                data["paper_evidence"] = "files_matched"
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, indent=2)
    except (ValueError, OSError, TypeError):
        parser.error("请核对授权、日期、试卷、分组、计数和文件路径，输出文件不可已存在。")


if __name__ == "__main__":
    main()
