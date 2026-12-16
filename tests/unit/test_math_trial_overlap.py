from math_trial_overlap import scan


def test_reworded_historical_subquestion_preserves_conditions_and_goal():
    paper = {"A": [{"stem": "已知 x>0，求 3x+12/x 的最小值。"}]}
    rows = [
        (
            "old",
            1,
            2,
            {
                "stem": "若 $y>0$，",
                "subquestions": [
                    {"stem": "则 $5y+20/y$ 的最小值为____。"},
                    {"stem": "则 $5y+20/y$ 的最大值为____。"},
                    {"stem": "则 $5y+20/y$ 的最小值为____。（取整数）"},
                ],
            },
        ),
        ("negative", 1, 1, {"stem": "若 y<0，求 5y+20/y 的最小值。"}),
    ]
    report = scan(paper, rows)
    assert [h for h in report["items"]["A1"] if h["signal"] == "reworded"] == [
        dict(ref="old@1/1", historic=True, signal="reworded")
    ]


def test_subquestions_include_shared_stem_and_options_without_exposing_text():
    papers = {"A": [{"stem": "若 x>0，求 3x+12/x 的最小值。"}]}
    rows = [
        (
            "q",
            1,
            2,
            {
                "stem": "若 x>0，",
                "subquestions": [
                    {"stem": "求 3x+12/x 的最小值。"},
                    {"stem": "另选", "options": [{"text": "5t+20/t"}]},
                ],
            },
        ),
        ("q", 2, 2, {"stem": "", "subquestions": [{"stem": papers["A"][0]["stem"]}]}),
    ]
    result = scan(papers, rows)
    assert result["items"]["A1"] == [
        dict(ref="q@1/1", historic=True, signal="same_text"),
        dict(ref="q@1/2", historic=True, signal="expression"),
        dict(ref="q@2/1", historic=False, signal="same_text"),
    ]
    assert result["versions"] == 2 and result["missing"] == 1
    assert result["subquestions"] == 3
    assert "最小值" not in str(result)


def test_review_list_deduplicates_reverse_pairs_and_keeps_versions():
    from math_trial_overlap import review_list

    item = {"stem": "测试题 $x+1$"}
    report = scan({"A": [item], "B": [item]}, [("q", v, 2, item) for v in (1, 2)])
    output = review_list(report)
    assert output.count("- [ ]") == 5
    assert output.count("q@1（历史版）") == 2
    assert output.count("q@2（当前版）") == 2
    assert "A1 与 B1" in output and "B1 与 A1" not in output
    assert "测试题" not in output


def test_renamed_variables_match_between_plain_and_latex_only_when_consistent():
    papers = {"A": [{"stem": "若 x+y=6，求 xy"}], "C": [{"stem": "若 t+z=7，求 tz"}]}
    rows = [
        ("old", 1, 2, {"stem": "若 $y+x=8$，求 $yx$"}),
        ("other", 1, 1, {"stem": "若 $y+x=8$，求 $yy$"}),
    ]
    assert scan(papers, rows)["items"]["A1"] == [
        dict(ref="C1", historic=False, signal="renamed_variables"),
        dict(ref="old@1", historic=True, signal="renamed_variables"),
    ]


def test_check_stems_and_options_without_exporting_content():
    papers = {
        "A": [{"stem": "已知 x>0，求 3x+12/x 的最小值。"}],
        "B": [{"stem": "已知 $x>0$，求 $5x+\\frac{20}{x}$ 的最小值。"}],
    }
    rows = [
        ("a", 1, 2, {"stem": "已知 $x>0$，求 $3x+\\dfrac{12}{x}$ 的最小值。"}),
        ("a", 2, 2, {"stem": "某矩形的面积"}),
        ("b", 1, 1, {"stem": "下列函数中最小值是12的为", "options": [{"text": "$3x+12/x$"}]}),
        ("c", 1, 1, {"stem": "   "}),
    ]
    report = scan(papers, rows)
    assert report["versions"] == 4 and report["missing"] == 1
    hits = report["items"]["A1"]
    assert {"ref": "a@1", "signal": "same_text", "historic": True} in hits
    assert {"ref": "B1", "signal": "same_pattern", "historic": False} in hits
    assert {"ref": "b@1", "signal": "expression", "historic": False} in hits
    assert "某矩形" not in str(report) and "12/x" not in str(report)


def test_do_not_erase_powers_or_unrelated_constants():
    report = scan(
        {"A": [{"stem": "求 x²+3x 的最小值。"}]},
        [("a", 1, 1, {"stem": "求 $x^3+8x$ 的最小值。"}), ("b", 1, 1, {"stem": "无关"})],
    )
    assert not any(x["signal"] in ("same_text", "same_pattern") for x in report["items"]["A1"])


def test_reworded_formula_in_old_option_preserves_variable_relationships():
    papers = {"C": [{"stem": "求 $3x+12/x$ 的最小值。"}]}
    rows = [
        ("a", 1, 2, {"stem": "下列式子中", "options": [{"text": "$5t+20/t$"}]}),
        ("a", 2, 2, {"stem": "比较 $5t+20/y$"}),
        ("b", 1, 1, {"stem": "化简 $5t+20/t^2$"}),
    ]
    assert scan(papers, rows)["items"]["C1"] == [
        dict(ref="a@1", historic=True, signal="expression")
    ]


def test_complete_expressions_and_context():
    papers = {
        "A": [{"stem": "函数 f(x)=x²−2ax 在区间上递减。"}, {"stem": "求矩形展示板的最短周长。"}]
    }
    rows = [
        ("a", 1, 1, {"stem": "另题 $f(x)=x^2+1$"}),
        ("b", 1, 1, {"stem": "研究 $f(x)=x^2-6ax$ 的零点"}),
        ("c", 1, 1, {"stem": "矩形展示板面积固定，求最短周长。"}),
    ]
    report = scan(papers, rows)
    assert report["items"]["A1"] == [dict(ref="b@1", historic=False, signal="expression")]
    assert report["items"]["A2"] == [dict(ref="c@1", historic=False, signal="context")]


def test_no_duplicate_expression_between_trial_papers():
    import json

    from math_trial_forms import SOURCE

    hits = scan(json.loads(SOURCE.read_text(encoding="utf8")), [])["items"]
    assert not [
        (name, row["ref"])
        for name, rows in hits.items()
        for row in rows
        if name[0] != row["ref"][0] and row["signal"] != "context"
    ]


def test_script_position_and_sign_are_not_replaceable_coefficients():
    from math_trial_overlap import keys

    assert keys("a₁+3x")[1] != keys("a₂+3x")[1]
    assert keys("x⁻²+3x")[1] == keys("$x^{-2}+6x$")[1]
    assert keys("x⁻²+3x")[1] != keys("x⁻³+3x")[1]
