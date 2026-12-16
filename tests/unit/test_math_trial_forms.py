import json
from fractions import Fraction as F
from hashlib import sha256

import pytest
from math_pilot import Form
from math_trial_forms import SOURCE, build


@pytest.mark.parametrize(
    "first,second",
    [
        ("求 x+2", "求 y+3"),
        ("已知 x>0，求 3x+12/x 的最小值。", r"若 $t>0$，则 $4t+\frac{16}{t}$ 的最小值为____。"),
        ("函数 f(x)=x²−2x 的单调递增区间是（ ）", "求函数 $f(t)=t^2-6t$ 的递增区间。"),
    ],
)
def test_renamed_trial_item_stops_export_before_writing(tmp_path, monkeypatch, first, second):
    paper = tmp_path / "input.json"
    paper.write_text(json.dumps({"A": [{"stem": first}], "C": [{"stem": second}]}))
    monkeypatch.setattr("math_trial_forms.SOURCE", paper)
    with pytest.raises(ValueError, match="A1 与 C1"):
        build(tmp_path)
    assert list(tmp_path.iterdir()) == [paper]


def test_compare_methods_by_topic_and_difficulty_only_in_review(tmp_path):
    build(tmp_path)
    review = (tmp_path / "review.md").read_text(encoding="utf8")
    papers = json.loads(SOURCE.read_text(encoding="utf8"))
    for number in range(1, 5):
        refs = " / ".join(f"{name}{number}" for name in papers)
        block = review.split(f"### {refs}\n")[1].split("\n##")[0]
        for name, items in papers.items():
            hint = items[number - 1]["shortcut"]
            assert hint in block
            student = (tmp_path / f"{name}.md").read_text(encoding="utf8")
            assert hint not in student and refs not in student


def test_trial_forms(tmp_path):
    build(tmp_path)
    manifest = json.loads((tmp_path / "draft.json").read_text(encoding="utf8"))
    assert manifest["status"] == "draft" and not manifest["matched_unseen_reviewed"]
    fingerprints = set()
    for name in "ABC":
        form = Form.model_validate(manifest["forms"][name])
        assert form.distribution() == {
            (t, d): 1
            for t in ("math.function.monotonicity", "math.inequality.basic")
            for d in [1, 2]
        }
        paper = (tmp_path / f"{name}.md").read_bytes()
        assert sha256(paper).hexdigest() == form.sha256
        assert "待审" in paper.decode() and "解法" not in paper.decode()
        fingerprints.update(i.fingerprint for i in form.items)
    assert len(fingerprints) == 12


def test_review_version_tracks_solution_changes_even_with_identical_student_papers(tmp_path):
    from math_trial_overlap import review_list, scan

    build(tmp_path)
    papers = json.loads(SOURCE.read_text(encoding="utf8"))
    draft = json.loads((tmp_path / "draft.json").read_text(encoding="utf8"))
    digest = draft["review_sha256"]
    assert digest in (tmp_path / "review.md").read_text(encoding="utf8")
    assert digest in review_list(scan(papers, []))
    papers["C"][0]["steps"][0] += "补充依据"
    assert digest != scan(papers, [])["review_sha256"]


def test_answers():
    # 网格检验用于排查反例，连续域证明见审校稿。
    def inc(f, left, right):
        return all(f(F(i, 10)) < f(F(i + 1, 10)) for i in range(10 * left, 10 * right))

    s = range(1, 11)
    expected = [
        min(a for a in s if inc(lambda x, a=a: 2 * a * x - x * x, -1, 4)),
        # 包含临界常值函数 a=4，须严格递增。
        min(a for a in range(-10, 11) if inc(lambda x, a=a: (a * x + 8) / (x + 2), 0, 12)),
        min(3 * x + F(12, x) for x in s),
        max(x * (26 - x) for x in s),
        max(a for a in s if inc(lambda x, a=a: (x - a) ** 2, 5, 9)),
        max(a for a in s if inc(lambda x, a=a: x * x if x <= 2 else 3 * x - a, 0, 5)),
        min(2 * (x + F(49, x)) for x in s),
        min(x + F(36, x) for x in range(8, 101)),
        # 用严格递减的外层函数 f(t) = -t 检查整数边界，包含内层常数的情况。
        max(a for a in s if inc(lambda x, a=a: -((a - 3) * x + 1), -2, 2)),
        min(a for a in s if inc(lambda x, a=a: 2 * abs(x - 3) - abs(x + 1), a, 12)),
        max(x * (36 - 2 * x) for x in range(1, 18)),
        max(
            F(x + y, 100) for x in range(1, 101) for y in range(700, 708) if x * x + y * y == 500000
        ),
    ]
    forms = json.loads(SOURCE.read_text(encoding="utf8"))
    items = [i for n in "ABC" for i in forms[n]]
    assert [F(i["answer"]) for i in items] == expected
    assert all(len(i["steps"]) >= 4 and i["shortcut"] for i in items)


def test_duplicate_pattern_stops_export_before_writing(tmp_path, monkeypatch):
    import pytest

    papers = json.loads(SOURCE.read_text(encoding="utf8"))
    papers["A"][0]["stem"] = "求 a₁+3x"
    papers["C"][1]["stem"] = r"求 $\displaystyle a_{1}\,+6x$"
    source = tmp_path / "papers.json"
    source.write_text(json.dumps(papers), encoding="utf8")
    monkeypatch.setattr("math_trial_forms.SOURCE", source)
    with pytest.raises(ValueError, match="A1.*C2"):
        build(tmp_path)
    assert list(tmp_path.iterdir()) == [source]
