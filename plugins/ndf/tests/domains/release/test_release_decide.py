"""リリースの判断の関数（バージョン・変化・CHANGELOG・含む PR・同期の手）。"""

from __future__ import annotations

import pytest

from ndf.domains.release import (
    changelog_decide,
    changes_decide,
    forms_decide,
    included_decide,
    materials_decide,
    names_decide,
    notes_decide,
    sync_decide,
    version_decide,
)

# ai-plugins の設定のタグの書式（リリースブランチと見出しは既定）
PLUGIN_NAMES = names_decide.NameFormats("{plugin}--v{version}")


@pytest.mark.parametrize(
    ("current", "level", "channel", "want"),
    [
        ("1.2.3", "patch", "production", "1.2.4"),
        ("1.2.3", "minor", "production", "1.3.0"),
        ("1.2.3", "major", "production", "2.0.0"),
        ("1.3.0-dev.2", "patch", "production", "1.3.0"),
        ("1.2.3", "minor", "dev", "1.3.0-dev.1"),
        ("1.3.0-dev.2", "minor", "dev", "1.3.0-dev.3"),
    ],
)
def test_next_version_by_channel(current: str, level: str, channel: str, want: str) -> None:
    assert version_decide.next_version(current, level, channel) == want


@pytest.mark.parametrize(
    ("planned", "shipped", "level", "channel", "want"),
    [
        ("1.2.4", None, "patch", "production", "1.2.4"),
        ("1.2.4", "1.2.3", "patch", "production", "1.2.4"),
        ("1.2.4", "1.2.4", "patch", "production", "1.2.5"),
        ("1.2.4", "1.2.6", "minor", "production", "1.3.0"),
        ("1.2.4-dev.3", "1.2.4", "patch", "dev", "1.2.5-dev.1"),
        ("1.2.5-dev.1", "1.2.4", "patch", "dev", "1.2.5-dev.1"),
    ],
)
def test_issue_2554_next_version_clears_shipped(planned: str, shipped: str | None, level: str, channel: str, want: str) -> None:
    """#2554: 出し済みのバージョンより大きくない次のバージョンは、出し済みのバージョンを同じ幅で上げたバージョンへ繰り上げる。"""
    assert version_decide.clear_of(planned, shipped, level, channel) == want


def test_issue_2554_tag_versions_are_read_per_plugin() -> None:
    assert PLUGIN_NAMES.version_of_tag("kit", "kit--v1.2.4") == "1.2.4"
    assert PLUGIN_NAMES.version_of_tag("kit", "kit2--v1.2.4") is None
    assert PLUGIN_NAMES.version_of_tag("kit", "kit--vnext") is None
    assert version_decide.highest(["1.2.4", "1.10.0-dev.1", "1.3.0"]) == "1.10.0"
    assert version_decide.highest([]) is None


def test_version_names_follow_one_rule() -> None:
    """名前の書式の設定が無いときの今の形（受け入れ条件 7）。"""
    assert PLUGIN_NAMES.branch_of("1.2.4") == "release/v1.2.4"
    assert PLUGIN_NAMES.version_of_branch("release/v1.2.4-dev.1") == "1.2.4-dev.1"
    assert PLUGIN_NAMES.tag_of("kit", "1.2.4-dev.1") == "kit--v1.2.4"
    with pytest.raises(version_decide.VersionError):
        PLUGIN_NAMES.version_of_branch("feat/x")
    with pytest.raises(version_decide.VersionError):
        version_decide.next_version("1.2.3", "huge", "production")


def test_issue_1756_plugin_dirs_come_from_the_caller_not_from_names() -> None:
    """#1756: 保存先はマーケットプレイスの登録から渡り、`plugins/<名前>` の形でなくても変化を拾う。"""
    dirs = {"alpha": "tools/a", "beta": "plugins/mcp/b"}
    paths = ["tools/a/x.py", "plugins/mcp/b/README.md", "docs/x.md"]
    got = changes_decide.changes({name: paths for name in dirs}, dirs, ())
    assert [(c.plugin, c.distributed) for c in got] == [("alpha", ("tools/a/x.py",)), ("beta", ("plugins/mcp/b/README.md",))]


@pytest.mark.parametrize(("flag", "want"), [(False, False), (True, True)])
def test_issue_2217_tests_only_change_bumps_only_when_declared(flag: bool, want: bool) -> None:
    """#2217: テストだけの変化は、設定 bump_undistributed が真のときだけバージョンを上げる。"""
    change = changes_decide.change_of(["p/tests/test_a.py", "p/lib/conftest.py"], "p", "p", ())
    assert change.distributed == () and len(change.undistributed) == 2
    assert changes_decide.needs_bump(change, flag) is want
    assert changes_decide.needs_bump(changes_decide.change_of(["p/a.py"], "p", "p", ()), False) is True


def test_issue_2601_user_facing_change_is_decided_by_files() -> None:
    """#2601: 利用者向けの変化はリリース対象のファイルの変化だけで決まる（PR 本文を読まない）。"""
    only_tests = changes_decide.changes({"p": ["p/tests/test_a.py"]}, {"p": "p"}, ())
    shipped = changes_decide.changes({"p": ["p/skills/a.md"]}, {"p": "p"}, ())
    assert changes_decide.distribution_changed(only_tests) is False
    assert changes_decide.distribution_changed(shipped) is True


def _material(changes: tuple[changes_decide.Change, ...], bodies: dict[int, str]) -> materials_decide.Facts:
    """単位 kit（1.2.4）に、`bodies` の PR を載せた変更点を組んだ承認資料の材料。"""
    pulls = tuple(notes_decide.PullBody(n, f"PR {n}", b) for n, b in sorted(bodies.items()))
    composed = notes_decide.build([notes_decide.UnitInput("kit", "1.2.4", pulls)])
    planned = (version_decide.Planned("kit", "1.2.3", "1.2.4", "a" * 40),)
    return materials_decide.Facts(
        "production", planned, (), changes, (), "c" * 40, forms_decide.form_of("package-plugin"), True,
        notes=composed.notes, representative="kit", outside=(7,), unplaced=(8,), unmatched=composed.unmatched,
    )  # fmt: skip


def test_issue_4882_render_puts_each_unit_block_after_its_heading() -> None:
    """「利用者向けの変化」の件数の行の後に、振り分けの 3 行と、単位ごとの見出しとブロックが並ぶ（受け入れ条件 2）。"""
    shipped = (changes_decide.Change("kit", ("tools/kit/a.py",), ()),)
    facts = _material(shipped, {5: "## 利用者向けの変化\n\n- 直した\n  - 子の箇条\n", 7: "## 移行の手順\n\n- 設定を消す\n"})
    text = materials_decide.render(facts)
    section = text[text.index("## 利用者向けの変化") : text.index("## 指示書と設定の変化")]
    block = facts.notes[0].block
    assert section.index("- kit: リリース対象のファイル 1 件") < section.index(
        "どの単位のディレクトリも変えていないので kit に載せた PR: #7"
    )
    assert "- どの単位の変更点にも載らない PR: #8" in section and "- 当たらなかった置き換える箇条: 無し" in section
    assert f"### kit 1.2.4\n{block}\n" in section
    assert "- 直した（#5）\n  - 子の箇条" in block and "- 設定を消す（#7）" in block
    assert notes_decide.mismatched(text, {("kit", "1.2.4"): facts.notes[0].sha256}) == []


@pytest.mark.parametrize("body", ["", "## 利用者向けの変化\n\n無し\n"])
@pytest.mark.parametrize("shipped", [(), (changes_decide.Change("kit", ("tools/kit/a.py",), ()),)])
def test_issue_4882_render_counts_by_files_not_by_pull_bodies(body: str, shipped: tuple[changes_decide.Change, ...]) -> None:
    """件数の行と「利用者向けの変化なし」はファイルの変化だけで決まり、PR の本文が「無し」でも変わらない（#2601 を保つ）。"""
    text = materials_decide.render(_material(shipped, {5: body}))
    expected = "- kit: リリース対象のファイル 1 件" if shipped else "- 利用者向けの変化なし（リリース対象のファイルの変化が 0 件）"
    assert text.split("## 利用者向けの変化\n", 1)[1].split("\n", 1)[0] == expected


def test_issue_4882_render_has_no_block_without_composed_notes() -> None:
    """変更点を組んでいない材料（バージョンを上げない設定など）には、振り分けの行もブロックも出さない。"""
    facts = _material((), {5: ""})._replace(notes=(), representative="", outside=(), unplaced=())
    assert "release-notes" not in materials_decide.render(facts) and "載らない PR" not in materials_decide.render(facts)


def test_issue_3615_tests_of_other_languages_are_undistributed_by_the_shared_table() -> None:
    """受け入れ条件 8: 既定はテストのファイルの表から作り、TypeScript・jest・PHP のテストだけの変化はリリース対象に数えない。"""
    paths = ["src/foo.test.ts", "src/__tests__/bar.ts", "tests/Unit/FooTest.php"]
    change = changes_decide.change_of(paths, "web", "", ())
    assert change.distributed == () and set(change.undistributed) == set(paths)
    assert changes_decide.needs_bump(change, False) is False
    assert "conftest.py" in changes_decide.default_undistributed()


def test_issue_3615_declared_undistributed_is_added_to_the_default() -> None:
    """受け入れ条件 8: 設定の undistributed は既定へ足す（既定を置き換えない）。"""
    change = changes_decide.change_of(["docs/a.md", "tests/test_a.py", "src/a.ts"], "web", "", ("docs/",))
    assert change.distributed == ("src/a.ts",) and change.undistributed == ("docs/a.md", "tests/test_a.py")


def test_issue_3110_instruction_changes_include_ndf_settings() -> None:
    """#3110: 指示書の変化に `.ndf/` の設定の変化が載る。"""
    got = changes_decide.instruction_changes(["CLAUDE.md", ".ndf/release.json", "src/a.py", "docs/CLAUDE.md"])
    assert got == [".ndf/release.json", "CLAUDE.md"]


def test_changelog_insert_replaces_only_the_same_section() -> None:
    text = "# 変更履歴\n\n前書き\n\n## [kit 1.2.3] - 2026-01-01\n\n- 古い\n\n## [kit 1.2.2] - 2025-12-01\n\n- 前\n"
    names = PLUGIN_NAMES
    heading = names.heading_of("kit", "1.2.4", "2026-02-01")
    new = changelog_decide.block(heading, [changelog_decide.Entry(9, "B"), changelog_decide.Entry(3, "A")])
    added = changelog_decide.insert(text, names.heading_pattern("kit", "1.2.4"), new, names.versions_pattern())
    assert added.index("## [kit 1.2.4]") < added.index("## [kit 1.2.3]") and "- A（#3）\n- B（#9）" in added
    again = changelog_decide.insert(
        added,
        names.heading_pattern("kit", "1.2.4"),
        changelog_decide.block(names.heading_of("kit", "1.2.4", "2026-02-02"), []),
        names.versions_pattern(),
    )
    assert again.count("## [kit 1.2.4]") == 1 and "- 古い" in again and "- 前" in again and "- A（#3）" not in again
    assert changelog_decide.notes(added, names.heading_pattern("kit", "1.2.3")) == "- 古い"
    assert changelog_decide.notes(added, names.heading_pattern("kit", "9.9.9")) is None


def test_issue_3615_keep_a_changelog_heading() -> None:
    """受け入れ条件 6: Keep a Changelog の見出しの書式で、その形のセクションを足し、前のセクションを読める。"""
    names = names_decide.NameFormats("v{version}", changelog_heading="## [{version}] - {date}")
    text = "# Changelog\n\n## [1.2.2] - 2026-01-01\n\n### Fixed\n\n- 前\n"
    new = changelog_decide.block(names.heading_of("app", "1.2.3", "2026-11-17"), [changelog_decide.Entry(5, "直した")])
    added = changelog_decide.insert(text, names.heading_pattern("app", "1.2.3"), new, names.versions_pattern())
    assert "## [1.2.3] - 2026-11-17\n\n- 直した（#5）" in added and added.index("## [1.2.3]") < added.index("## [1.2.2]")
    assert changelog_decide.notes(added, names.heading_pattern("app", "1.2.2")) == "### Fixed\n\n- 前"


def test_changelog_insert_keeps_the_unreleased_section_first() -> None:
    """Keep a Changelog の `## [Unreleased]` のセクションより前へ新しいバージョンを入れず、書式に合う最初のバージョンの見出しの前へ入れる。"""
    names = names_decide.NameFormats("v{version}", changelog_heading="## [{version}] - {date}")
    new = changelog_decide.block(names.heading_of("app", "1.2.3", "2026-11-17"), [changelog_decide.Entry(5, "直した")])
    text = "# Changelog\n\n## [Unreleased]\n\n- 次\n\n## [1.2.2] - 2026-01-01\n\n- 前\n"
    added = changelog_decide.insert(text, names.heading_pattern("app", "1.2.3"), new, names.versions_pattern())
    assert added.index("## [Unreleased]") < added.index("## [1.2.3]") < added.index("## [1.2.2]")
    only = changelog_decide.insert(
        "# Changelog\n\n## [Unreleased]\n\n- 次\n", names.heading_pattern("app", "1.2.3"), new, names.versions_pattern()
    )
    assert only.index("## [Unreleased]") < only.index("## [1.2.3]") and "- 次" in only


def test_changelog_date_first_heading_does_not_overwrite_the_previous_section() -> None:
    """見出しが `## {date} — {version}` でも、同じバージョンの見出しだけを置き換え、先頭の過去のセクションを上書きしない。"""
    names = names_decide.NameFormats("v{version}", changelog_heading="## {date} — {version}")
    text = "# Changelog\n\n## 2026-01-01 — 1.2.2\n\n- 前\n"
    new = changelog_decide.block(names.heading_of("app", "1.2.3", "2026-11-17"), [changelog_decide.Entry(5, "直した")])
    added = changelog_decide.insert(text, names.heading_pattern("app", "1.2.3"), new, names.versions_pattern())
    assert "## 2026-11-17 — 1.2.3" in added and "## 2026-01-01 — 1.2.2\n\n- 前" in added
    assert changelog_decide.notes(added, names.heading_pattern("app", "1.2.2")) == "- 前"


def test_included_numbers_skip_release_branches() -> None:
    subjects = [
        "Merge pull request #12 from o/feat/x",
        "Merge pull request #13 from o/release/v1.2.3",
        "直した (#14)",
        "ふつうのコミット",
        "Merge pull request #12 from o/feat/x",
        "Merge pull request #15 from o/main",
    ]
    is_release = PLUGIN_NAMES.is_release_branch
    assert included_decide.numbers(subjects, (), is_release) == [12, 14, 15]
    # 本番ブランチから戻す PR（head は本番ブランチ）は含めない
    assert included_decide.numbers(subjects, ("main",), is_release) == [12, 14]
    # リリースブランチの書式を変えれば、その書式のブランチからのマージを除く
    other = names_decide.NameFormats(None, branch="rel-{version}").is_release_branch
    assert included_decide.numbers(["Merge pull request #16 from o/rel-1.2.3", *subjects], ("main",), other) == [12, 13, 14]


def test_issue_3615_included_numbers_read_landed_commits_and_skip_release_squashes() -> None:
    """早送りで入れたコミット（`Land #<番号> from <ブランチ>`）を数え、リリースの PR と本番から戻す PR の squash は数えない。"""
    land = included_decide.LAND_SUBJECT
    subjects = [
        land.format(number=21, branch="feat/x"),
        land.format(number=22, branch="release/v1.2.3"),
        f"{included_decide.RELEASE_TITLE.format(unit='other', version='1.0.0')} (#23)",
        f"{included_decide.SYNC_TITLE.format(production='main', base='develop')} (#24)",
        "直した (#25)",
    ]
    assert included_decide.numbers(subjects, ("main",), PLUGIN_NAMES.is_release_branch) == [21, 25]


@pytest.mark.parametrize(
    ("subject", "want"),
    [
        ("Merge sprint/a into release/v1.2.3", True),
        ("Merge origin/sprint/a into release/v1.2.3", True),
        ("Merge sprint/a into feat/x", False),
        ("Merge pull request #3 from o/sprint/a", False),
    ],
)
def test_issue_3615_unit_merges_are_read_with_the_branch_format(subject: str, want: bool) -> None:
    assert included_decide.is_unit_merge(subject, PLUGIN_NAMES.is_release_branch) is want


@pytest.mark.parametrize(
    ("current", "dirty", "incoming", "landed", "want"),
    [
        ("main", ["a"], ["a"], [], (sync_decide.UPDATE_REF, ())),  # #2140: 本番ブランチにいても止まらない
        (None, [], ["a"], [], (sync_decide.UPDATE_REF, ())),
        ("develop", [], ["a"], [], (sync_decide.FAST_FORWARD, ())),
        ("develop", ["b"], ["a"], [], (sync_decide.FAST_FORWARD, ())),
        ("develop", ["plugin.json"], ["plugin.json"], ["plugin.json"], (sync_decide.RESTORE_THEN_FF, ("plugin.json",))),  # #3108
        ("develop", ["a", "b"], ["a", "b"], ["a"], (sync_decide.STOP, ("b",))),
    ],
)
def test_issue_2140_3108_sync_plan(current: str | None, dirty: list[str], incoming: list[str], landed: list[str], want: tuple) -> None:
    assert tuple(sync_decide.plan(current, "develop", dirty, incoming, landed)) == want
