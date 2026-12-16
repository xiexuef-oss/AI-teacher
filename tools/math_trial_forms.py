"""导出隔离的数学候审稿。无学生数据，不写题库。"""

import json
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp

from math_pilot import DRAFT_RUBRIC, Form, FormItem
from math_trial_overlap import scan

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs/plans/math-trial-drafts.json"


def build(output: Path):
    papers = json.loads(SOURCE.read_text(encoding="utf8"))
    report = scan(papers, [])
    for ref, hits in report["items"].items():
        for hit in hits:
            if hit["signal"] in {"same_text", "same_pattern", "renamed_variables", "reworded"}:
                raise ValueError(f"{ref} 与 {hit['ref']} 疑似重复，请换题后重新导出")
    forms = {}
    comparisons = {}
    review = [
        "# 数学试点内部审校稿（未审，禁止发放）",
        f"候审源稿 SHA-256　{report['review_sha256']}",
    ]
    for name, items in papers.items():
        paper = [f"# 数学试点 {name} 卷（待审，禁止发放）", "每题填写一个数值。"]
        entries = []
        for i, item in enumerate(items):
            stem = item["stem"]
            paper.append(f"{i + 1}. {stem}")
            review.extend([f"## {name}{i + 1}　{stem}", f"参考答案　{item['answer']}", "标准解法"])
            review.append("\n".join(f"{k}. {step}" for k, step in enumerate(item["steps"], 1)))
            review.append(f"快捷思路　{item['shortcut']}")
            entries.append(
                FormItem(
                    fingerprint=sha256("".join(stem.split()).encode()).hexdigest(),
                    topic="math.function.monotonicity" if i < 2 else "math.inequality.basic",
                    difficulty=i % 2 + 1,
                    points=1,
                )
            )
            entry = entries[-1]
            group = comparisons.setdefault((entry.topic, entry.difficulty), {})
            group[f"{name}{i + 1}"] = item["shortcut"]
        content = ("\n\n".join(paper) + "\n").encode()
        forms[name] = Form(
            sha256=sha256(content).hexdigest(), rubric=DRAFT_RUBRIC, items=entries
        ).model_dump()
        with (output / f"{name}.md").open("xb") as f:
            f.write(content)
    review.append("## 跨卷解法对照（仅供审校）")
    review.append("逐组核对换元后是否同构、取等条件是否一致，以及前卷反馈是否会提示后卷。")
    for (topic, difficulty), group in comparisons.items():
        label = "函数单调性" if topic == "math.function.monotonicity" else "基本不等式"
        review.append("### " + " / ".join(group))
        review.append(f"{label} · 难度 {difficulty}")
        review.append("\n".join(f"- {ref}　{hint}" for ref, hint in group.items()))
        review.append("待填写：保留或换题的依据、需延后展示的反馈。")
    draft = dict(
        status="draft",
        matched_unseen_reviewed=False,
        forms=forms,
        review_sha256=report["review_sha256"],
    )
    with (output / "draft.json").open("x", encoding="utf8") as f:
        json.dump(draft, f, ensure_ascii=False, indent=2)
    with (output / "review.md").open("x", encoding="utf8") as f:
        f.write("\n\n".join(review) + "\n")


if __name__ == "__main__":
    folder = ROOT / "var"
    folder.mkdir(exist_ok=True)
    destination = Path(mkdtemp(dir=folder, prefix="math-review-"))
    build(destination)
    print(destination)
