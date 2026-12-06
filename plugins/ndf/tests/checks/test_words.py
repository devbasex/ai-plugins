from __future__ import annotations

import json

from ndf.checks import words


def glossary(plugin) -> None:
    (plugin.repo / ".ndf").mkdir()
    config = {"source": "g.json", "check": {"banned": {"words": ["旧名"]}}}
    (plugin.repo / ".ndf" / "glossary.json").write_text(json.dumps(config, ensure_ascii=False))
    terms = [{"term": "リリース", "deprecated": ["旧い語", "ゲート", "gate"]}, {"term": "x"}]
    (plugin.repo / "g.json").write_text(json.dumps({"terms": terms}, ensure_ascii=False))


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


def test_first_term_wins_for_a_word_listed_twice():
    glossary = {"terms": [{"term": "A", "deprecated": ["旧"]}, {"term": "B", "deprecated": ["旧"]}]}
    assert words._words_from({"check": {}}, glossary) == {"旧": "廃止した語。「A」と書く"}


def test_standalone_condition_applies_before_the_script_rules():
    found = words.pattern({"ab": "x"}, frozenset({"ab"}))
    assert found is not None
    assert found.search("xab") is not None
    assert found.search("字ab") is None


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
    config = {"source": "g.json", "check": {"banned": {"words": [], "skip_deprecated": ["旧い語", "旧る"]}}}
    (plugin.repo / ".ndf" / "glossary.json").write_text(json.dumps(config, ensure_ascii=False))
    terms = [{"term": "新しい語", "deprecated": ["旧い語", "旧い語の表"]}, {"term": "新る", "deprecated_standalone": ["旧る"]}]
    (plugin.repo / "g.json").write_text(json.dumps({"terms": terms}, ensure_ascii=False))
    plugin.write("skills/a/SKILL.md", "旧い語を書く\nここで旧る\n旧い語の表を見る\n")


def test_migrating_words_are_skipped_without_a_diff_base_but_words_containing_them_are_not(plugin, rules):
    migrating_glossary(plugin)
    found = words.check(plugin.scope(), rules)
    assert [(f.line, f.detail) for f in found] == [(3, "「旧い語の表」: 廃止した語。「新しい語」と書く")]


def test_migrating_words_hit_only_on_lines_added_since_the_diff_base(plugin, rules, monkeypatch):
    migrating_glossary(plugin)
    scope = plugin.scope()
    scope.diff_base = "base"
    rel = scope.rel(plugin.root / "skills/a/SKILL.md")
    monkeypatch.setattr(words, "_added_lines", lambda s, base: {rel: frozenset({2})})
    found = words.check(scope, rules)
    assert sorted((f.line, f.detail) for f in found) == [
        (2, "「旧る」: 廃止した語（単独の出現）。「新る」と書く（移行中の語。変更で追加した行だけを照らす）"),
        (3, "「旧い語の表」: 廃止した語。「新しい語」と書く"),
    ]


def test_added_lines_are_read_from_the_new_side_of_each_hunk():
    diff = (
        "diff --git a/p/a.md b/p/a.md\n--- a/p/a.md\n+++ b/p/a.md\n@@ -3 +3,2 @@\n-x\n+y\n+z\n@@ -9,2 +10,0 @@\n-q\n-r\n"
        "diff --git a/p/b.md b/p/b.md\n--- a/p/b.md\n+++ /dev/null\n@@ -1 +0,0 @@\n-w\n"
        "diff --git a/p/c.md b/p/c.md\n--- /dev/null\n+++ b/p/c.md\n@@ -0,0 +1 @@\n+v\n"
    )
    assert words.parse_added(diff) == {"p/a.md": frozenset({3, 4}), "p/c.md": frozenset({1})}
