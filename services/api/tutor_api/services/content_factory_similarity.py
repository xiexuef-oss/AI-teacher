"""Text and formula match signals against the local question bank."""

import re
from unicodedata import normalize

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from tutor_api.models import Question, QuestionVersion

_MATH = re.compile(r"\$([^$]+)\$")
_NUMBER_TOKEN = re.compile(r"[_^](?:\{[+-]?[0-9]+\}|[+-]?[0-9]+)|[0-9]+(?:\.[0-9]+)?")
_MATCH_LIMIT = 20


def _formula_layout(formula: re.Match[str]) -> str:
    # 只规范公式内的排版。保留指数、下标及非排版命令。
    body = re.sub(r"\\(?:left|right)(?=[()[\]|])", "", formula[1])
    body = re.sub(r"\\[dt]frac(?=\{)", r"\\frac", body)
    body = re.sub(r"([_^])([0-9])(?![0-9])", r"\1{\2}", body)
    return "$" + body + "$"


def _normalized(stem: str) -> str:
    # 去空白前识别完整命令，避免将后面的变量名吞入排版命令。
    stem = _MATH.sub(
        lambda m: re.sub(r"\\(?:[,;!:]|(?:displaystyle|textstyle|q?quad)(?![a-zA-Z]))", "", m[0]),
        stem,
    )
    # 兼容归一化会丢失上下标位置，先把连续的脚标数字转为显式标记。
    for marker, pattern in (("^", r"[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+"), ("_", r"[₊₋]?[₀-₉]+")):
        stem = re.sub(pattern, marker + r"{\g<0>}", stem)
    return "".join(normalize("NFKC", stem).split()).replace("−", "-")


def option_text(value: str) -> str:
    return _MATH.sub(_formula_layout, _normalized(value))


def _formula_shape(formula: re.Match[str]) -> str:
    return _NUMBER_TOKEN.sub(lambda m: "#" if m[0][0].isdigit() else m[0], _formula_layout(formula))


_QUERY = re.compile(
    r"(?P<prefix>^|,)(?:则|求|求出)?(?P<target>(?:函数)?\$[^$]+\$)"
    r"的?(?:单调)?(?P<goal>递增区间|递减区间|最大值|最小值)"
    r"(?:是|为)?(?:\(\)|_{2,})?[。.?]?(?P<format>\(用区间表示\)[。.]?)?$"
)


def _question_wording(shape: str) -> str:
    # 只折叠完整的末尾问句。保留前提、公式内文字、附加作答条件。
    match = _QUERY.search(shape)
    if not match or shape[: match.start()].count("$") % 2:
        return shape
    if match["format"] and not match["goal"].endswith("区间"):
        return shape
    premise = re.sub(r"^已知(?=\$)", "若", shape[: match.start()])
    return premise + match["prefix"] + match["target"] + "的" + match["goal"]


_PROBABILITY_COUNT = re.compile(
    r"(?<![第\d.])(?:\d+(?:\.\d+)?(?=%)|\d+(?=个(?:红球|白球|球)|次试验|次的概率))"
)


def transfer_key(stem: str) -> str:
    """数学练习按整段题干的变量首次出现顺序识别换名副本。"""
    text, shape = stem_keys(stem)
    if not shape and "概率" in text and "$" not in text:
        return _PROBABILITY_COUNT.sub("#", text)
    return _question_wording(variable_key(shape)) if shape else text


def variable_key(shape: str) -> str:
    """对已规范化的公式换名，保留调用方的数值与上下标规则。"""
    if re.search(r"\\(?:text|mathrm|operatorname|mbox)", shape):
        return shape
    names: dict[str, str] = {}
    ambiguous = False

    def rename(word: re.Match[str]) -> str:
        nonlocal ambiguous
        if not re.fullmatch("[xyzt]+", word[0]):
            # 去空格后 ax 与 \sin x 都可能包含同一变量，不能只替换部分出现位置。
            if re.search("[xyzt]", word[0]):
                ambiguous = True
            return word[0]
        for ch in word[0]:
            if ch not in names:
                names[ch] = "xyzt"[len(names)]
        return "".join(names[ch] for ch in word[0])

    renamed = _MATH.sub(lambda m: re.sub(r"\\?[a-zA-Z]+", rename, m[0]), shape)
    return shape if ambiguous else renamed


def stem_keys(stem: str) -> tuple[str, str | None]:
    text = _normalized(stem)
    shape, formulas = _MATH.subn(_formula_shape, text)
    return text, shape if formulas else None


def check_bank_stems(db: Session, *, question_id: str, subject: str, stem: str) -> dict:
    text, shape = stem_keys(stem)
    versions = (
        select(
            QuestionVersion.question_id,
            QuestionVersion.version,
            QuestionVersion.content_json["stem"].as_string(),
        )
        .join(
            Question,
            and_(
                Question.id == QuestionVersion.question_id,
                Question.version == QuestionVersion.version,
            ),
        )
        .where(Question.subject == subject, Question.id != question_id)
        .order_by(Question.id)
        .execution_options(yield_per=100)
    )
    matches = {"normalized_text": [], "formula_shape": []}
    compared = match_count = 0
    with db.execute(versions) as rows:
        for other_id, other_version, other_stem in rows:
            if not isinstance(other_stem, str) or not other_stem.strip():
                continue
            compared += 1
            other_text, other_shape = stem_keys(other_stem)
            if text == other_text:
                signal = "normalized_text"
            elif shape is not None and shape == other_shape:
                signal = "formula_shape"
            else:
                continue
            match_count += 1
            if len(matches[signal]) < _MATCH_LIMIT:
                matches[signal].append(
                    {"question_id": other_id, "version": other_version, "signal": signal}
                )
    return {
        "scope": "current_subject_question_bank",
        "compared": compared,
        "match_count": match_count,
        "matches": (matches["normalized_text"] + matches["formula_shape"])[:_MATCH_LIMIT],
    }
