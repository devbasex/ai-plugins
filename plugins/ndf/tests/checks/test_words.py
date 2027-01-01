from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ndf.checks import run, words
from ndf.checks.model import Scope, walk

REPO = Path(__file__).resolve().parents[4]


def glossary(plugin) -> None:
    (plugin.repo / ".ndf").mkdir()
    config = {"source": "g.json", "check": {"banned": {"words": ["旧名"]}}}
    (plugin.repo / ".ndf" / "glossary.json").write_text(json.dumps(config, ensure_ascii=False))
    terms = [{"term": "リリース", "deprecated": ["旧い語", "ゲート", "gate"]}, {"term": "x"}]
    (plugin.repo / "g.json").write_text(json.dumps({"terms": terms}, ensure_ascii=False))


def test_deprecated_words_of_term_parts_are_found(plugin, rules):
    glossary(plugin)
    config = {"source": "g.json", "terms_dir": "words", "check": {}}
    (plugin.repo / ".ndf" / "glossary.json").write_text(json.dumps(config))
    (plugin.repo / "words").mkdir()
    (plugin.repo / "words" / "断片.json").write_text(json.dumps({"term": "断片", "deprecated": ["かけら"]}, ensure_ascii=False))
    plugin.write("skills/a/SKILL.md", "かけらと旧い語\n")
    assert len(words.check(plugin.scope(), rules)) == 2


def test_deprecated_and_banned_words_are_found(plugin, rules):
    glossary(plugin)
    plugin.write("skills/a/SKILL.md", "旧い語を書く\n旧名もある\n")
    plugin.write("src/ndf/a.py", "# gate を見る\n")
    found = words.check(plugin.scope(), rules)
    assert [(f.path.rsplit("/", 1)[-1], f.line) for f in found] == [("SKILL.md", 1), ("SKILL.md", 2), ("a.py", 1)]
    assert "リリース" in found[0].detail


def test_words_inside_same_script_words_are_not_hits(plugin, rules):
    glossary(plugin)
    plugin.write("src/ndf/a.py", "# 承認ゲートウェイ と gateway と gate_x\n")
    assert words.check(plugin.scope(), rules) == []


def test_no_glossary_config_means_no_words(plugin, rules):
    plugin.write("src/ndf/a.py", "# 旧名\n")
    assert words.check(plugin.scope(), rules) == []


def test_example_words_are_skipped_only_in_the_listed_file(plugin, rules):
    glossary(plugin)
    examples = {"skills/a/SKILL.md": {"words": ["旧い語"], "reason": "言い換える前の語の例"}}
    rules = {**rules, "words": {**rules["words"], "examples": examples}}
    plugin.write("skills/a/SKILL.md", "旧い語を例に挙げる\n旧名もある\n")
    plugin.write("skills/b/SKILL.md", "旧い語を書く\n")
    found = words.check(plugin.scope(), rules)
    assert [(f.path.split("/")[-2], f.line) for f in found] == [("a", 2), ("b", 1)]


def standalone_glossary(plugin) -> None:
    (plugin.repo / ".ndf").mkdir()
    (plugin.repo / ".ndf" / "glossary.json").write_text(json.dumps({"source": "g.json", "check": {}}))
    terms = [
        {"term": "サブコマンド", "deprecated": ["副命令"]},
        {"term": "バージョン", "deprecated_standalone": ["版"]},
        {"term": "質問", "deprecated_standalone": ["問い"]},
    ]
    (plugin.repo / "g.json").write_text(json.dumps({"terms": terms}, ensure_ascii=False))


def test_a_newly_written_deprecated_word_is_one_finding(plugin, rules):
    standalone_glossary(plugin)
    plugin.write("skills/a/SKILL.md", "見出し\n副命令を打つ\n")
    found = words.check(plugin.scope(), rules)
    assert [(f.line, f.detail) for f in found] == [(2, "「副命令」: 廃止した語。「サブコマンド」と書く")]


def test_standalone_words_hit_only_outside_kanji(plugin, rules):
    standalone_glossary(plugin)
    plugin.write("skills/a/SKILL.md", "版の記録\n開発版を出す\n出版する\n版数\n問い合わせる\n問いを出す\n版\n")
    found = words.check(plugin.scope(), rules)
    assert [f.line for f in found] == [1, 6, 7]
    assert "単独の出現" in found[0].detail


def test_issue_3787_a_word_listed_by_several_terms_names_every_term():
    glossary = {
        "terms": [
            {"term": "甲", "deprecated": ["旧い語"]},
            {"term": "乙", "deprecated": ["旧い語"], "deprecated_standalone": ["旧る"]},
            {"term": "丙", "deprecated": ["旧い語"], "deprecated_standalone": ["旧る"]},
            {"term": "新", "deprecated": ["旧"]},
        ]
    }
    assert words._words_from({"check": {}}, glossary) == {
        "旧い語": "廃止した語。意味に合わせて「甲」「乙」「丙」のどれかで書く",
        "旧": "廃止した語。「新」と書く",
    }
    assert words._standalone_from(glossary) == {"旧る": "廃止した語（単独の出現）。意味に合わせて「乙」「丙」のどれかで書く"}


def test_standalone_condition_applies_before_the_script_rules():
    found = words.pattern({"ab": "x"}, frozenset({"ab"}))
    assert found is not None
    assert found.search("xab") is not None
    assert found.search("字ab") is None


def test_用語集の語に含まれる単独の廃止した語は当てない(plugin, rules):
    standalone_glossary(plugin)
    glossary = json.loads((plugin.repo / "g.json").read_text(encoding="utf-8"))
    glossary["terms"].append({"term": "学ぶ問い"})
    (plugin.repo / "g.json").write_text(json.dumps(glossary, ensure_ascii=False), encoding="utf-8")
    plugin.write("skills/a/SKILL.md", "学ぶ問いを出す\n問いを出す\n")
    assert [f.line for f in words.check(plugin.scope(), rules)] == [2]


def plan_glossary(plugin) -> None:
    (plugin.repo / ".ndf").mkdir()
    (plugin.repo / ".ndf" / "glossary.json").write_text(json.dumps({"source": "g.json", "check": {}}))
    terms = [
        {
            "term": "スプリント実行計画",
            "deprecated": ["実行計画"],
            "deprecated_except": ["テスト実行計画", "SQL の実行計画", "クエリの実行計画"],
        },
    ]
    (plugin.repo / "g.json").write_text(json.dumps({"terms": terms}, ensure_ascii=False))


def test_term_names_and_deprecated_except_are_not_hits(plugin, rules):
    plan_glossary(plugin)
    text = "スプリント実行計画を書く\nテスト実行計画を見直す\nSQL の実行計画を読む\n実行計画を書く\n"
    plugin.write("skills/a/SKILL.md", text)
    found = words.check(plugin.scope(), rules)
    assert [(f.line, f.detail) for f in found] == [(4, "「実行計画」: 廃止した語。「スプリント実行計画」と書く")]


def test_a_quoted_old_name_is_skipped_only_in_the_example_file(plugin, rules):
    plan_glossary(plugin)
    examples = {"skills/a/SKILL.md": {"words": ["実行計画"], "reason": "移す前の表を旧い名前で指す"}}
    rules = {**rules, "words": {**rules["words"], "examples": examples}}
    plugin.write("skills/a/SKILL.md", "`実行計画` の表から移す\n")
    plugin.write("skills/b/SKILL.md", "`実行計画` の表から移す\n")
    found = words.check(plugin.scope(), rules)
    assert [(f.path.split("/")[-2], f.line) for f in found] == [("b", 1)]


def test_exempt_phrases_cover_term_names_containing_the_word_and_its_exceptions():
    glossary = {
        "terms": [
            {"term": "スプリント実行計画", "deprecated": ["実行計画"], "deprecated_except": ["テスト実行計画"]},
            {"term": "実行計画の表"},
            {"term": "x"},
        ]
    }
    assert words._exempt_from(glossary) == {"実行計画": frozenset({"スプリント実行計画", "実行計画の表", "テスト実行計画"})}


def test_an_occurrence_is_exempted_only_inside_a_phrase():
    line = "実行計画とスプリント実行計画"
    assert words._exempted(line, 7, 11, ["スプリント実行計画"])
    assert not words._exempted(line, 0, 4, ["スプリント実行計画"])


def migrating_glossary(plugin) -> None:
    (plugin.repo / ".ndf").mkdir()
    config = {"source": "g.json", "check": {"banned": {"words": [], "migrating": ["旧い語", "旧る"]}}}
    (plugin.repo / ".ndf" / "glossary.json").write_text(json.dumps(config, ensure_ascii=False))
    terms = [{"term": "新しい語", "deprecated": ["旧い語", "旧い語の表"]}, {"term": "新る", "deprecated_standalone": ["旧る"]}]
    (plugin.repo / "g.json").write_text(json.dumps({"terms": terms}, ensure_ascii=False))
    plugin.write("skills/a/SKILL.md", "旧い語と旧い語を書く\nここで旧る\n旧い語の表を見る\n旧る日\n")


def test_migrating_words_are_not_line_hits_but_words_containing_them_are(plugin, rules):
    migrating_glossary(plugin)
    found = words.check(plugin.scope(), rules)
    assert [(f.rule, f.line, f.detail) for f in found] == [("banned-word", 3, "「旧い語の表」: 廃止した語。「新しい語」と書く")]


def test_every_occurrence_of_a_migrating_word_is_counted_in_line_order(plugin, rules):
    migrating_glossary(plugin)
    found = words.migrating(plugin.scope(), rules)
    suffix = "（移行中の語。件数をラチェットの基準より増やさない）"
    assert [(f.rule, f.line, f.detail) for f in found] == [
        ("banned-word-migrating", 1, f"「旧い語」: 廃止した語。「新しい語」と書く{suffix}"),
        ("banned-word-migrating", 1, f"「旧い語」: 廃止した語。「新しい語」と書く{suffix}"),
        ("banned-word-migrating", 2, f"「旧る」: 廃止した語（単独の出現）。「新る」と書く{suffix}"),
    ]


def test_migrating_words_listed_as_examples_are_not_counted(plugin, rules):
    migrating_glossary(plugin)
    examples = {"skills/a/SKILL.md": {"words": ["旧い語"], "reason": "定めた値"}}
    rules = {**rules, "words": {**rules["words"], "examples": examples}}
    assert [f.line for f in words.migrating(plugin.scope(), rules)] == [2]


@pytest.mark.parametrize(
    "rel, text, lines",
    [
        ("skills/a/SKILL.md", "ローカル検証環境で見る\n検証環境で見る\nクラウド検証環境で見る\n", [2]),
        ("contracts/data/q.json", '{"label": "検証環境まで"}\n', [1]),
        ("src/ndf/a.py", 'TEXT = "検証環境で確かめる"\n', [1]),
        ("tests/domains/run/test_run_ticket_names.py", "# 検証環境で一覧を見る\n", []),
    ],
    ids=["Skill", "質問の文", "コマンドの出力", "残す所の一覧にあるファイル"],
)
def test_issue_8076_区別の無い検証環境を足すと落ちる(plugin, rules, rel, text, lines):
    for name in (".ndf/glossary.json", "docs/glossary/glossary.json"):
        (plugin.repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, plugin.repo / name)
    shutil.copytree(REPO / "docs/glossary/terms", plugin.repo / "docs/glossary/terms")
    path = plugin.write(rel, text)
    found = [f for f in words.check(plugin.scope(), rules) if f.path.endswith(path.name)]
    assert [f.line for f in found] == lines
    assert all("「検証環境」" in f.detail and "ローカル検証環境" in f.detail and "クラウド検証環境" in f.detail for f in found)


def test_issue_8076_Skill_と質問の文とコマンドの出力に_区別の無い検証環境が無い(rules):
    root = REPO / "plugins" / "ndf"
    scope = Scope(REPO, root, "ndf")
    scope.sources = run.collect(root, REPO, [p for name in ("skills", "contracts", "src") for p in walk(root / name)])
    assert [f for f in words.check(scope, rules) if "「検証環境」" in f.detail] == []
