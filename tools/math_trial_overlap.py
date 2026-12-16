"""只读检查候审卷与数学库全版本的相似线索，不输出题文或学生信息。"""

import json
import re
import sqlite3
import sys
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from unicodedata import normalize

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/api"))

from tutor_api.services.content_factory_similarity import transfer_key, variable_key


def wording(pattern):
    # 试卷用纯文本，题库可用 LaTeX。恢复公式边界后复用练习端的问句规则。
    def mark(match):
        part = match[0]
        return "$" + part + "$" if re.search("[a-zA-Z#]", part) else part

    marked = re.sub(r"[a-zA-Z#0-9_^+*/=<>≥≤()|-]+", mark, pattern)
    return transfer_key(marked)


def keys(text):
    text = re.sub(r"\\(?:[,;!:]|(?:displaystyle|textstyle|q?quad)(?![a-zA-Z]))", "", text)
    for marker, pattern in (("^", r"[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+"), ("_", r"[₊₋]?[₀-₉]+")):
        text = re.sub(pattern, marker + r"{\g<0>}", text)
    text = normalize("NFKC", text).replace("−", "-").replace("$", "")
    text = re.sub(r"\s+|\\(?:left|right)(?=[()[\]|])", "", text)
    text = re.sub(r"\\[dt]?frac\{(\w+)\}\{(\w+)\}", r"\1/\2", text)
    text = re.sub(r"([_^])\{([+-]?\d+)\}", r"\1\2", text)
    pattern = re.sub(
        r"[\^_][+-]?\d+|\d+(?:\.\d+)?", lambda m: "#" if m[0][0].isdigit() else m[0], text
    )
    return text, pattern


def expressions(pattern):
    # 多变量在不同片段之间有约束，逐段换名会把 xy 和 yy 混淆。
    def key(part):
        names = re.findall("[xyzt]", part)
        if len(names) >= 2 and len(set(names)) == 1:
            return variable_key(f"${part}$")
        return part

    return {
        key(part)
        for part in re.findall(r"[a-zA-Z0-9#^()|+*/=-]+", pattern)
        if len(part) >= 5 and re.search("[a-zA-Z]", part) and re.search("[+*/^-]", part)
    }


def phrases(pattern):
    return {
        run[i : i + 3] for run in re.findall("[一-鿿]{3,}", pattern) for i in range(len(run) - 2)
    }


def scan(papers, rows):
    forms = {
        f"{name}{i}": keys(item["stem"])
        for name, items in papers.items()
        for i, item in enumerate(items, 1)
    }
    hits = {k: [] for k in forms}
    contexts = {k: phrases(v[1]) for k, v in forms.items()}
    parts = {k: expressions(v[1]) for k, v in forms.items()}
    renamed = {k: variable_key(f"${v[1]}$") for k, v in forms.items()}

    queries = {k: wording(v[1]) for k, v in forms.items()}

    def compare(ref, historic, pair, options=(), shared=""):
        context = phrases(pair[1])
        variable_pattern = variable_key(f"${pair[1]}$")
        fragments = expressions(pair[1])
        joined = keys(shared + pair[0]) if shared else None
        joined_variables = variable_key(f"${joined[1]}$") if joined else None
        query = wording(pair[1])
        joined_query = wording(joined[1]) if joined else None
        for option in options:
            fragments.update(expressions(keys(option["text"])[1]))
        for name, (text, pattern) in forms.items():
            if name == ref:
                continue
            if text == pair[0] or (joined and text == joined[0]):
                signal = "same_text"
            elif pattern == pair[1] or (joined and pattern == joined[1]):
                signal = "same_pattern"
            elif renamed[name] in (variable_pattern, joined_variables):
                signal = "renamed_variables"
            elif queries[name] in (query, joined_query):
                signal = "reworded"
            elif parts[name] & fragments:
                signal = "expression"
            elif len(contexts[name] & context) >= 4:
                signal = "context"
            else:
                continue
            hits[name].append(dict(ref=ref, historic=historic, signal=signal))

    for name, pair in forms.items():
        compare(name, False, pair)
    versions = missing = subquestions = 0
    for qid, version, current, content in rows:
        versions += 1
        stem = (content.get("stem") or "").strip()
        ref = f"{qid}@{version}"
        if not stem:
            missing += 1
        else:
            compare(ref, version != current, keys(stem), content.get("options") or [])
        for index, part in enumerate(content.get("subquestions") or [], 1):
            subquestions += 1
            text = (part.get("stem") or "").strip()
            compare(
                f"{ref}/{index}",
                version != current,
                keys(text),
                part.get("options") or [],
                stem if text else "",
            )
    source = json.dumps(papers, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return dict(
        versions=versions,
        subquestions=subquestions,
        missing=missing,
        items=hits,
        review_sha256=sha256(source.encode()).hexdigest(),
    )


def review_list(report):
    labels = {
        "same_text": "题干相同",
        "same_pattern": "换数结构相同",
        "renamed_variables": "变量换名",
        "reworded": "等价问法",
        "expression": "表达式相似",
        "context": "措辞相似",
    }
    tasks = []
    seen = set()
    for name, hits in report["items"].items():
        for hit in hits:
            ref = hit["ref"]
            pair = frozenset((name, ref))
            if pair in seen:
                continue
            seen.add(pair)
            if ref not in report["items"]:
                ref += "（历史版）" if hit["historic"] else "（当前版）"
            tasks.append(f"- [ ] {name} 与 {ref} · {labels[hit['signal']]}")
    return "\n".join(
        [
            "# 数学试点候审卷相似题复核",
            "",
            f"候审源稿 SHA-256　{report['review_sha256']}",
            "",
            f"扫描题库 {report['versions']} 个版本，缺题干 {report['missing']} 个，待核对 {len(tasks)} 对。",
            f"另检查 {report['subquestions']} 个小问。版本号后的 /数字 表示该版本中的小问顺序。",
            "请另存副本，核对两题的条件、关键推理和答案提示，逐对记录保留或换题的依据。",
            "",
            *tasks,
            "",
        ]
    )


def main():
    from math_trial_forms import ROOT, SOURCE

    path = ROOT / "var" / "tutor_dev.sqlite3"
    papers = json.loads(SOURCE.read_text(encoding="utf8"))
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT q.id,v.version,q.version,v.content_json
          FROM questions q JOIN question_versions v ON v.question_id=q.id
          WHERE q.subject='math' ORDER BY q.id,v.version""")
        report = scan(papers, ((q, v, c, json.loads(body)) for q, v, c, body in rows))
    output = ROOT / "var" / "math-trial-overlap.json"
    output.write_text(json.dumps(report, indent=2), encoding="utf8")
    output.with_suffix(".md").write_text(review_list(report), encoding="utf8")
    print(report["versions"], report["missing"], {k: len(v) for k, v in report["items"].items()})


if __name__ == "__main__":
    main()
