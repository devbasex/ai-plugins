"""リリースの対応の記録（`acceptance_record`・`acceptance_record_decide`）の組み立て・確認対象のハッシュ値・書き方・選び方（#4735）。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ndf.adapters.github import Authored
from ndf.domains.release import acceptance_record, acceptance_record_decide, record, record_decide
from ndf.domains.release import cli as release_cli
from ndf.domains.release.acceptance_record import github_issues
from ndf.domains.release.acceptance_record_decide import AcceptanceError, AcceptanceMap, RunEntry

from ._fakes import FakeHub, merged_node, pull

RELEASE = 50
VERSION = "1.2.4"
MERGE = "e" * 40
RUN = "5d1c9e0a44b7"
CR1, CR2, CR3 = "3f9a0c1b7d2e", "8b41e6a0c95f", "0a0a0a0a0a0a"


def _commit(sha: str, message: str, *parents: str) -> dict:
    return {"sha": sha, "commit": {"message": message}, "parents": [{"sha": p} for p in parents]}


# リリースの PR のコミット（HEAD から first-parent: 版上げ → #12 → #11）
COMMITS = [
    _commit("r" * 40, "Release: ndf v1.2.4", "d2" * 20),
    _commit("d2" * 20, "Merge pull request #12 from o/feat/b", "d1" * 20, "x" * 40),
    _commit("d1" * 20, "Merge pull request #11 from o/feat/a", "s" * 40, "y" * 40),
]

# スプリント PR #11 の「通した工程」（要求仕様書 2 本）
TRAILER = f"""## 通した工程

対象の Issue: #7 #9
確認の表: #7 issues/7/requirements.md
確認の表: #9 issues/9/requirements.md
実行: {RUN}
モード: standard
"""


def _table(path: str, *rows: str) -> str:
    head = "| 条件 | 区分 | 手段 | 条件のハッシュ値 |\n| --- | --- | --- | --- |\n"
    return f"### 実行 {RUN} / {path}\n\n{head}" + "".join(f"{r}\n" for r in rows)


ISSUE_7 = "報告\n\n## 受け入れ条件の確認\n\n" + _table(
    "issues/7/requirements.md", f"| 2 | マージ前 | test_b | `{CR2}` |", f"| 1 | マージ前 | test_a | `{CR1}` |"
)
ISSUE_9 = "報告\n\n## 受け入れ条件の確認\n\n" + _table("issues/9/requirements.md", f"| 1 | リリース後 | — | `{CR3}` |")


def _hub(**more: Any) -> FakeHub:
    released = pull(RELEASE, head="r" * 40, base="main", ref=f"release/v{VERSION}", merged=True)._replace(merge_sha=MERGE)
    nodes = {
        11: merged_node(11, TRAILER, "2026-11-02T00:00:00Z"),
        12: merged_node(12, "直した\n\nRefs #8 #7\nFixes #10\n", "2026-11-01T00:00:00Z"),
        7: {"body": ISSUE_7},
        9: {"body": ISSUE_9},
    }
    return FakeHub(pulls={RELEASE: released}, commits_of={"r" * 40: list(COMMITS)}, node_data=nodes, **more)


def _records(hub: FakeHub, number: int) -> list[record_decide.Record]:
    return record_decide.records(c.body for c in hub.comments(number))


def _map(hub: FakeHub) -> AcceptanceMap:
    found = acceptance_record_decide.valid_map(acceptance_record.trusted_comments(hub, 11), VERSION, None)
    assert found is not None
    return found


def test_record_pull_carries_both_tables_and_pulls_without_lines_carry_their_refs() -> None:
    hub = _hub()
    record.write(hub, RELEASE, "main", github_issues(hub))
    got = _map(hub)
    assert (got.commit, got.release_pr, got.release_head) == (MERGE, RELEASE, "r" * 40)
    first, second = got.runs
    assert (first.pr, first.issues, first.run, first.mode, first.base) == (11, (7, 9), RUN, "standard", "base-of-11")
    assert [t["requirements"] for t in first.tables] == ["issues/7/requirements.md", "issues/9/requirements.md"]
    assert {r["criterion"]: (r["kind"], r["means"]) for r in first.tables[0]["rows"]} == {
        CR1: ("マージ前", "test_a"),
        CR2: ("マージ前", "test_b"),
    }
    assert first.tables[1]["rows"] == [{"criterion": CR3, "kind": "リリース後", "means": ""}]
    # 「通した工程」の行が無い PR は Refs と closing keywords の Issue を持ち、実行とモードは空
    assert (second.issues, second.run, second.mode, second.tables) == ((7, 8, 10), "", "", ())
    assert sorted(got.targets) == [7, 8, 9, 10]
    # 対応の記録は記録の PR（#11）にだけあり、含めた PR と Issue の本文はそれぞれ 1 回だけ読む
    assert [r.acceptance is not None for r in _records(hub, 11) + _records(hub, 12)] == [True, False]
    assert hub.node_reads == [("pullRequest", (11, 12)), ("issue", (7, 9))]


def test_rerun_keeps_the_first_acceptance_and_reads_nothing_more() -> None:
    hub = _hub()
    record.write(hub, RELEASE, "main", github_issues(hub))
    before = _map(hub)
    reads = len(hub.node_reads)
    hub.node_data[11] = merged_node(11, TRAILER.replace(RUN, "ffffffffffff"))
    _made, written, _deferred = record.write(hub, RELEASE, "main", github_issues(hub))
    assert [w.result for w in written] == [record.KEPT, record.KEPT]
    assert _map(hub) == before and len(_records(hub, 11)) == 1 and len(hub.node_reads) == reads


def test_an_unmerged_included_pull_stops_before_writing_anything() -> None:
    hub = _hub()
    hub.node_data[12] = {**merged_node(12), "merged": False, "mergeCommit": None}
    with pytest.raises(AcceptanceError) as caught:
        record.write(hub, RELEASE, "main", github_issues(hub))
    assert hub.comments_of == {}
    assert release_cli._stopped_of(caught.value)["cause"]["kind"] == "precondition"


def test_a_strict_squash_release_pull_is_recorded_unmerged_with_the_parent_of_the_commit() -> None:
    hub = _hub()
    rel = pull(RELEASE, head="r" * 40, ref=f"release/v{VERSION}")
    rec = record_decide.Record(VERSION, RELEASE, (11, RELEASE))
    got = acceptance_record.build_map(hub, rec, rel._replace(merge_sha=MERGE), MERGE, github_issues(hub))
    squash = next(r for r in got.runs if r.pr == RELEASE)
    assert (squash.head, squash.base, squash.merged_at) == ("r" * 40, f"parent-of-{MERGE}", "")


def test_an_untrusted_pull_author_does_not_supply_the_run_lines() -> None:
    hub = _hub()
    hub.node_data[11] = merged_node(11, TRAILER + "\nRefs #3\n", author="stranger")
    record.write(hub, RELEASE, "main", github_issues(hub))
    first = _map(hub).runs[0]
    assert (first.issues, first.run, first.tables) == ((3,), "", ())


def _run(pr: int, merged_at: str, *issues: int, run: str = RUN) -> RunEntry:
    return RunEntry(pr, f"h{pr}", f"b{pr}", merged_at, issues, run, "standard", ())


def _acc(*runs: RunEntry, commit: str = MERGE) -> AcceptanceMap:
    return AcceptanceMap(commit, None, None, runs, {}, VERSION, None)


def test_the_chosen_run_is_the_latest_merge_and_an_unmerged_squash_counts_as_latest() -> None:
    m = _acc(_run(1, "2026-11-02T00:00:00Z", 7), _run(2, "2026-11-03T00:00:00Z", 7), _run(3, "2026-11-04T00:00:00Z", 9))
    assert acceptance_record_decide.chosen_run(m, 7).pr == 2
    assert acceptance_record_decide.chosen_run(m._replace(runs=(*m.runs, _run(4, "", 7))), 7).pr == 4
    assert acceptance_record_decide.chosen_run(m, 5) is None


def test_targets_change_with_the_chosen_run_but_not_with_the_order_of_tables_and_rows() -> None:
    rows = [{"criterion": CR2, "kind": "マージ前", "means": "b"}, {"criterion": CR1, "kind": "マージ前", "means": "a"}]
    tables = ({"requirements": "z.md", "rows": rows}, {"requirements": "a.md", "rows": []})
    one = _acc(_run(1, "2026-11-02T00:00:00Z", 7)._replace(tables=tables))
    flipped = one._replace(runs=(one.runs[0]._replace(tables=({**tables[1]}, {**tables[0], "rows": rows[::-1]})),))
    first = acceptance_record_decide.first_targets(one)
    assert first == acceptance_record_decide.first_targets(flipped) and len(first[7]) == 12
    # 別の PR の base・merged_at だけ違っても、選ぶ実行の値が同じなら確認対象のハッシュ値は同じ
    assert first == acceptance_record_decide.first_targets(one._replace(runs=(one.runs[0]._replace(base="other"),)))
    assert first != acceptance_record_decide.first_targets(one._replace(commit="f" * 40))
    assert first != acceptance_record_decide.first_targets(one._replace(runs=(one.runs[0]._replace(run="ffffffffffff"),)))


def test_corrected_targets_inherit_only_unchanged_reads_and_never_go_back() -> None:
    a, b = {"doc": "A"}, {"doc": "B"}
    prev = {7: "aaaaaaaaaaaa", 9: "bbbbbbbbbbbb"}
    got = acceptance_record_decide.corrected_targets(prev, {7: a, 9: a}, {7: a, 9: b, 10: a})
    assert got[7] == prev[7] and got[9] != prev[9] and set(got) == {7, 9, 10}
    back = acceptance_record_decide.corrected_targets(got, {9: b}, {9: a})
    assert back[9] not in (got[9], prev[9])


def _comment(body: str, author: str = "octocat", edited: bool = False) -> Authored:
    return Authored(author, "OWNER" if author == "octocat" else "NONE", body, edited=edited)


def _acceptance_body(commit: str, reason: str | None = None, version: str = VERSION) -> str:
    m = _acc(_run(1, "2026-11-02T00:00:00Z", 7), commit=commit)._replace(version=version)
    m = m._replace(targets=acceptance_record_decide.first_targets(m))
    return acceptance_record_decide.render_acceptance(m, 11, reason)


def test_valid_map_takes_the_first_record_or_the_latest_correction_of_trusted_writers() -> None:
    first, second = _acceptance_body("1" * 40), _acceptance_body("2" * 40)
    fixes = [_acceptance_body("3" * 40, "直した"), _acceptance_body("4" * 40, "直し直した")]
    other = _acceptance_body("5" * 40, version="9.9.9")

    def pick(*bodies: tuple[str, str]) -> str:
        got = acceptance_record_decide.valid_map([(c, c.author == "octocat") for c in (_comment(b, a) for b, a in bodies)], VERSION, None)
        assert got is not None
        return got.commit

    assert pick((other, "octocat"), (first, "octocat"), (second, "octocat")) == "1" * 40
    assert pick((first, "octocat"), (fixes[0], "octocat"), (fixes[1], "octocat"), (second, "octocat")) == "4" * 40
    assert pick((fixes[1], "stranger"), (first, "octocat")) == "1" * 40
    assert acceptance_record_decide.valid_map([(_comment(first), False)], VERSION, None) is None


def test_candidate_comments_asks_only_the_writers_of_acceptance_candidates() -> None:
    held, other, plain = _acceptance_body("1" * 40), _acceptance_body("5" * 40, version="9.9.9"), "了解です"
    asked: list[str] = []

    def trusts(c: Authored) -> bool:
        asked.append(c.body)
        return True

    comments = [_comment(plain, "member"), _comment(other, "member"), _comment(held, "octocat")]
    got = acceptance_record_decide.candidate_comments(comments, VERSION, None, trusts)
    assert asked == [held] and [c.body for c, _ in got] == [held]


def test_valid_map_stops_on_an_edited_or_broken_record() -> None:
    with pytest.raises(AcceptanceError, match="編集"):
        acceptance_record_decide.valid_map([(_comment(_acceptance_body("1" * 40), edited=True), True)], VERSION, None)
    broken = _acceptance_body("1" * 40).replace('"commit": "' + "1" * 40 + '"', '"commit": ""')
    with pytest.raises(AcceptanceError, match="形が違う"):
        acceptance_record_decide.valid_map([(_comment(broken), True)], VERSION, None)


def test_a_record_already_holding_acceptance_from_another_comment_is_not_rebuilt() -> None:
    hub = _hub()
    hub.comments_of[11] = [_comment(_acceptance_body("1" * 40))]
    record.write(hub, RELEASE, "main", github_issues(hub))
    assert hub.node_reads == [] and _map(hub).commit == "1" * 40
    assert [r.acceptance for r in _records(hub, 11)] == [None]


def _run_cli(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, hub: FakeHub, *more: str) -> dict:
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    argv = ["record-acceptance", "--pr", "11", "--version", VERSION, "--commit", MERGE, "--included", "12", "--included", "11", *more]
    release_cli.main(argv)
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_record_acceptance_adds_one_comment_to_a_hand_written_record_and_keeps_it(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = _hub()
    hub.comments_of[11] = [_comment("## リリース記録\n\n段階: 本番\nバージョン: 1.2.3 → 1.2.4\nスプリント: PR #11 / #12\n")]
    got = _run_cli(capsys, monkeypatch, hub, "--release-pr", str(RELEASE))
    assert got["status"] == "ok" and [i["kind"] for i in got["items"]] == ["pull", "comment"]
    held = _map(hub)
    assert (held.release_pr, [r.pr for r in held.runs]) == (RELEASE, [11, 12])
    again = _run_cli(capsys, monkeypatch, hub, "--release-pr", str(RELEASE))
    assert again["items"] == [{"kind": "pull", "number": 11, "result": acceptance_record.KEPT}]
    assert len(hub.comments(11)) == 2


def test_record_acceptance_writes_nothing_with_an_untrusted_token(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = _hub()
    hub.trusted = {"someone"}
    got = _run_cli(capsys, monkeypatch, hub)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "precondition"
    assert hub.comments_of == {}


def _read(hub: FakeHub, issues: list[int] | None = None, bodies: bool = True) -> dict:
    from ndf.contracts import result
    from ndf.domains.release import record_read

    got = record_read.read_release(hub, 11, record_read.Selection(VERSION, None, None), bodies, issues)
    # 書き手（cmd_records）の結果のコントラクトに合う
    assert result.result("release-steps", result.OK, "d", outputs=got)["outputs"] == got
    return got


def test_records_takes_the_issues_and_targets_from_the_acceptance_without_reading_bodies() -> None:
    hub = _hub()
    record.write(hub, RELEASE, "main", github_issues(hub))
    written = len(hub.requests)
    got = _read(hub)
    # Refs だけの PR（#12）の Issue も入る。PR の本文と権限は読まない
    assert got["issues"] == [7, 8, 9, 10] and got["bodies"] is None and len(hub.requests) == written
    assert [(t["issue"], t["changed"]) for t in got["acceptance_targets"]] == [(7, False), (8, False), (9, False), (10, False)]
    assert sorted(p["issue"] for p in got["to_test"]) == [7, 8, 9, 10]
    # 古い一覧を --issues に渡しても、記録の一覧を使う
    assert sorted(p["issue"] for p in _read(hub, [7], bodies=False)["to_test"]) == [7, 8, 9, 10]


def test_records_marks_issues_whose_target_a_correction_changed_or_added() -> None:
    hub = _hub()
    record.write(hub, RELEASE, "main", github_issues(hub))
    held = _map(hub)
    fixed = held._replace(targets={**held.targets, 9: "999999999999", 11: "111111111111"})
    hub.comments_of[11].append(_comment(acceptance_record_decide.render_acceptance(fixed, 11, "直した")))
    got = _read(hub)
    assert {t["issue"]: t["changed"] for t in got["acceptance_targets"]} == {7: False, 8: False, 9: True, 10: False, 11: True}


def test_records_without_acceptance_has_no_issues_key() -> None:
    hub = _hub()
    hub.comments_of[11] = [_comment("## リリース記録\n\n段階: 本番\nバージョン: 1.2.3 → 1.2.4\nスプリント: PR #11 / #12\n")]
    got = _read(hub, [7], bodies=False)
    assert "issues" not in got and "acceptance_targets" not in got


def _doc(issue: int, body: str):
    from ndf.core.requirements_decide import Doc

    return Doc(f"issues/{issue}/requirements.md", "release", MERGE, issue, body, (), "0" * 12)


def _correct(hub: FakeHub, docs: dict, included: tuple[int, ...] = (11, 12)) -> AcceptanceMap:
    """`docs` は（PR #12 の head, Issue）ごとの要求仕様書の本文。読み比べは記録の値で決まる内容を返す。"""

    def read(mapping, numbers):
        head = next((r.head for r in mapping.runs if r.pr == 12), "")
        return [_doc(n, docs[head, n]) for n in sorted(numbers) if (head, n) in docs]

    given = acceptance_record.Given(11, VERSION, MERGE, RELEASE, included, None, "直した")
    state, made, url = acceptance_record.record_acceptance(hub, given, lambda h: None, github_issues(hub), read)
    assert state == acceptance_record.WRITTEN and url
    return made


def test_record_acceptance_correction_keeps_targets_whose_reading_did_not_change() -> None:
    hub = _hub()
    record.write(hub, RELEASE, "main", github_issues(hub))
    before = _map(hub)
    docs = {("head-of-12", 7): "七", ("head-of-12", 8): "八", ("fixed-12", 7): "七", ("fixed-12", 8): "直した八"}
    # 読み比べが同じなら、訂正しても前の確認対象のハッシュ値を引き継ぐ
    same = _correct(hub, docs)
    assert same.targets == before.targets and _map(hub) == same
    # #12 の head を直すと、#12 を選ぶ Issue（#8・#10）だけが新しい値になる。#11 を選ぶ #7・#9 は引き継ぐ。元の記録は残る
    hub.node_data[12] = {**hub.node_data[12], "headRefOid": "fixed-12"}
    changed = _correct(hub, docs)
    assert {n: changed.targets[n] == before.targets[n] for n in changed.targets} == {7: True, 8: False, 9: True, 10: False}
    assert _map(hub).targets == changed.targets and len(hub.comments(11)) == 3
    # #12 を外すと、#12 だけが持っていた Issue（#8・#10）は記録から外れる
    assert sorted(_correct(hub, docs, (11,)).targets) == [7, 9]


def test_record_acceptance_correction_needs_a_record_to_correct() -> None:
    hub = _hub()
    given = acceptance_record.Given(11, VERSION, MERGE, RELEASE, (11, 12), None, "直した")
    with pytest.raises(AcceptanceError, match="訂正する"):
        acceptance_record.record_acceptance(hub, given, lambda h: None, github_issues(hub), lambda m, n: [])
    assert hub.comments_of == {}


def test_oldest_base_is_the_base_of_the_first_merge_and_an_unmerged_squash_is_newest() -> None:
    m = _acc(_run(2, "2026-11-03T00:00:00Z", 7), _run(4, "", 7), _run(1, "2026-11-02T00:00:00Z", 9))
    assert acceptance_record_decide.oldest_base(m) == "b1"
    assert acceptance_record_decide.oldest_base(_acc(_run(4, "", 7))) == "b4"
    assert acceptance_record_decide.oldest_base(_acc()) is None


# --- 信用する書き手の有効な対応の記録を探す処理（read_map・record_acceptance・record_unversioned._holder_acceptance）の振る舞い


def _unit_body(commit: str, unit: str | None, reason: str | None = None) -> str:
    m = _acc(_run(1, "2026-11-02T00:00:00Z", 7), commit=commit)._replace(unit=unit)
    m = m._replace(targets=acceptance_record_decide.first_targets(m))
    return acceptance_record_decide.render_acceptance(m, 11, reason)


def test_read_map_returns_the_trusted_record_and_the_latest_correction() -> None:
    hub = _hub()
    hub.comments_of[11] = [
        _comment(_acceptance_body("9" * 40), "stranger"),
        _comment(_acceptance_body("1" * 40)),
        _comment(_acceptance_body("2" * 40)),
    ]
    assert acceptance_record.read_map(hub, 11, VERSION, None).commit == "1" * 40
    hub.comments_of[11].append(_comment(_acceptance_body("3" * 40, "直した")))
    hub.comments_of[11].append(_comment(_acceptance_body("8" * 40, "偽の訂正"), "stranger"))
    assert acceptance_record.read_map(hub, 11, VERSION, None).commit == "3" * 40
    assert hub.node_reads == []


def test_read_map_stops_without_a_trusted_record_of_the_value_and_unit() -> None:
    hub = _hub()
    hub.comments_of[11] = [_comment(_acceptance_body("1" * 40), "stranger"), _comment(_acceptance_body("2" * 40, version="9.9.9"))]
    with pytest.raises(AcceptanceError, match=f"#11 に値 {VERSION}の対応の記録が無い。release-steps record-acceptance を打つ"):
        acceptance_record.read_map(hub, 11, VERSION, None)
    hub.comments_of[11] = [_comment(_unit_body("1" * 40, None)), _comment(_unit_body("2" * 40, "b"))]
    with pytest.raises(AcceptanceError, match=f"#11 に値 {VERSION}・単位 aの対応の記録が無い"):
        acceptance_record.read_map(hub, 11, VERSION, "a")
    assert acceptance_record.read_map(hub, 11, VERSION, "b").commit == "2" * 40
    assert acceptance_record.read_map(hub, 11, VERSION, None).commit == "1" * 40


def test_read_map_stops_on_an_edited_trusted_record_but_not_on_an_edited_untrusted_one() -> None:
    hub = _hub()
    hub.comments_of[11] = [_comment(_acceptance_body("1" * 40), "stranger", edited=True), _comment(_acceptance_body("2" * 40))]
    assert acceptance_record.read_map(hub, 11, VERSION, None).commit == "2" * 40
    hub.comments_of[11].insert(0, _comment(_acceptance_body("3" * 40), edited=True))
    with pytest.raises(AcceptanceError, match="編集"):
        acceptance_record.read_map(hub, 11, VERSION, None)


def _given(unit: str | None = None, reason: str | None = None) -> acceptance_record.Given:
    return acceptance_record.Given(11, VERSION, MERGE, RELEASE, (11, 12), unit, reason)


def test_record_acceptance_keeps_a_trusted_record_of_the_same_unit_without_reading_or_writing() -> None:
    hub = _hub()
    hub.comments_of[11] = [_comment(_unit_body("1" * 40, "a"))]
    state, held, url = acceptance_record.record_acceptance(hub, _given("a"), lambda h: pytest.fail("書かない"), github_issues(hub))
    assert (state, held.commit, held.unit, url) == (acceptance_record.KEPT, "1" * 40, "a", "")
    assert hub.node_reads == [] and len(hub.comments(11)) == 1


def test_record_acceptance_writes_when_the_held_record_is_untrusted_or_of_another_unit() -> None:
    for comments, unit in (([_comment(_acceptance_body("1" * 40), "stranger")], None), ([_comment(_unit_body("1" * 40, "b"))], "a")):
        hub = _hub()
        hub.comments_of[11] = list(comments)
        state, made, url = acceptance_record.record_acceptance(hub, _given(unit), lambda h: None, github_issues(hub))
        assert state == acceptance_record.WRITTEN and url and made.commit == MERGE and made.unit == unit
        assert len(hub.comments(11)) == 2
        assert acceptance_record.read_map(hub, 11, VERSION, unit) == made


def test_record_acceptance_correction_ignores_an_untrusted_record_to_correct() -> None:
    hub = _hub()
    hub.comments_of[11] = [_comment(_acceptance_body("1" * 40), "stranger")]
    with pytest.raises(AcceptanceError, match="訂正する"):
        acceptance_record.record_acceptance(hub, _given(reason="直した"), lambda h: None, github_issues(hub), lambda m, n: [])
    assert len(hub.comments(11)) == 1 and hub.node_reads == []


def _holder(hub: FakeHub) -> Any:
    from ndf.domains.release import record_unversioned

    shape = record_unversioned._Shape(hub.pull(RELEASE), MERGE, (11, 12), 11, None, ())  # type: ignore[arg-type]
    return record_unversioned._holder_acceptance(hub, shape, VERSION, github_issues(hub))[0]


def test_holder_acceptance_is_none_when_the_holder_has_a_trusted_record_of_the_value() -> None:
    hub = _hub()
    hub.comments_of[11] = [_comment(_acceptance_body("1" * 40))]
    assert _holder(hub) is None and hub.node_reads == []


def test_holder_acceptance_builds_when_the_held_record_is_untrusted_another_value_or_a_unit() -> None:
    for comments in (
        [_comment(_acceptance_body("1" * 40), "stranger")],
        [_comment(_acceptance_body("1" * 40, version="9.9.9"))],
        [_comment(_unit_body("1" * 40, "a"))],
    ):
        hub = _hub()
        hub.comments_of[11] = list(comments)
        got = _holder(hub)
        assert got is not None and got["commit"] == MERGE
        assert [r["pr"] for r in got["runs"]] == [11, 12]
        assert len(hub.comments(11)) == 1


def test_holder_acceptance_stops_on_an_edited_trusted_record() -> None:
    hub = _hub()
    hub.comments_of[11] = [_comment(_acceptance_body("1" * 40), edited=True)]
    with pytest.raises(AcceptanceError, match="編集"):
        _holder(hub)


def test_referenced_issues_of_redmine_read_only_the_ticket_refs() -> None:
    # #5418: `redmine` では `Refs redmine#<番号>` だけを拾い、GitHub の `Refs #<番号>` と closing keywords の番号は拾わない
    body = "本文\n\nRefs redmine#123 redmine#7\nRefs #9\nCloses #11\n"
    assert acceptance_record.referenced_issues(body, "o/r", prefix="redmine") == (7, 123)
    assert acceptance_record.referenced_issues(body, "o/r") == (9, 11)
