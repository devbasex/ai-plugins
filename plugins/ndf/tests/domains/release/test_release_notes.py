"""変更点の部品（`notes_decide`）。PR の本文から単位ごとのブロックを組む側と、読み戻して照らす側の関数と、組み直し（`notes`）（#4882）。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

import pytest

from ndf.adapters import publish
from ndf.adapters.github import Authored, GitHubError
from ndf.contracts import facts, limits
from ndf.core import release_approval
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import approval_decide, assemble, cli, land, notes, trail
from ndf.domains.release import notes_decide as nd

from ._fakes import HEAD, FakeHub, pull, section


def _pull(number: int, body: str, title: str = "") -> nd.PullBody:
    return nd.PullBody(number=number, title=title or f"題名 {number}", body=body)


def _unit(*pulls: nd.PullBody, unit: str = "ndf", version: str = "11.0.60") -> nd.UnitInput:
    return nd.UnitInput(unit=unit, version=version, pulls=tuple(pulls))


CHANGES = facts.value("pr-body", "changes", "text")
MIGRATION = facts.value("pr-body", "migration", "text")
REPLACES = facts.value("pr-body", "replaces", "text")


# --- sections ---


def test_sections_reads_three_sections():
    body = (
        f"## 概要\n本文\n\n{CHANGES}\n- 変化 A\n  - 子\n- 変化 B\n\n{MIGRATION}\n- 操作 1\n\n"
        f"{REPLACES}\n- #10: 前の説明（#10）\n\n## 同意を求めること\n無し\n"
    )
    got = nd.sections(body)
    assert got.changes == ("- 変化 A\n  - 子", "- 変化 B")
    assert got.changes_present is True
    assert got.migration == ("- 操作 1",)
    assert got.replaces == (nd.Replace(source=0, target=10, text="前の説明（#10）"),)


def test_sections_missing_and_none_are_empty():
    for body in ("## 概要\n本文\n", f"{CHANGES}\n無し\n\n{MIGRATION}\n- なし\n"):
        got = nd.sections(body)
        assert got.changes == () and got.changes_present is False
        assert got.migration == ()


def test_sections_code_block_lines_are_not_headings_or_items():
    body = f"{CHANGES}\n- 変化\n```\n## 見出しではない\n- 箇条ではない\n```\n後ろの地の文\n\n{MIGRATION}\n- 操作\n"
    got = nd.sections(body)
    assert got.changes == ("- 変化\n  ```\n  ## 見出しではない\n  - 箇条ではない\n  ```\n  後ろの地の文",)
    assert got.migration == ("- 操作",)


def test_sections_stop_at_line_marker_and_trailers_and_skip_closing_lines():
    body = (
        f"{CHANGES}\n- 変化\nCloses #12\n- Fixes owner/repo#3\n\nモード: light\n- 入らない\n"
        f"\n{MIGRATION}\n- 操作\n\n<!-- I want to review in Japanese. -->\n- 入らない\n\n🤖 Generated with x\n"
    )
    got = nd.sections(body)
    assert got.changes == ("- 変化",)
    assert got.migration == ("- 操作",)


def test_sections_defuse_closing_keywords_inside_sentences_but_not_in_code():
    body = f"{CHANGES}\n- 変化で Fixes #12 を直す\n  - 子は closes owner/repo#3 と fix Fixes #4\n```\nFixes #5\n```\n"
    got = nd.sections(body)
    assert got.changes == ("- 変化で #12 を直す\n  - 子は owner/repo#3 と #4\n  ```\n  Fixes #5\n  ```",)


def test_sections_prose_before_first_item_is_first_item():
    got = nd.sections(f"{CHANGES}\n地の文だけ\n続き\n- 変化\n")
    assert got.changes == ("地の文だけ\n続き", "- 変化")


# --- has_notes ---


def test_has_notes():
    assert nd.has_notes(f"{CHANGES}\n- 変化\n") is True
    assert nd.has_notes(f"{CHANGES}\n無し\n\n{MIGRATION}\n- 操作\n") is True
    assert nd.has_notes(f"{CHANGES}\n無し\n\n{MIGRATION}\nなし\n") is False
    assert nd.has_notes("## 概要\n本文\n") is False


# --- build・render_block ---


def test_build_keeps_numbers_order_and_nesting():
    a = _pull(4820, f"{CHANGES}\n- 再起動で…\n  - 実行中の計画へ…\n    - 孫\n\n{MIGRATION}\n- 前のバージョンで…\n")
    b = _pull(4899, f"{CHANGES}\n- 並列の…\n")
    got = nd.build([_unit(a, b)])
    assert got.unmatched == ()
    (notes,) = got.notes
    assert notes.unit == "ndf" and notes.version == "11.0.60" and notes.pulls == (4820, 4899)
    assert notes.block == (
        "<!-- ndf:release-notes ndf 11.0.60 #4820 #4899 -->\n"
        "#### 利用者向けの変化\n\n"
        "- 再起動で…（#4820）\n  - 実行中の計画へ…\n    - 孫\n"
        "- 並列の…（#4899）\n\n"
        "#### 移行の手順\n\n"
        "- 前のバージョンで…（#4820）\n"
        "<!-- ndf:release-notes-end -->"
    )
    assert notes.sha256 == nd.digest(notes.block)


def test_build_without_migration_has_no_heading_and_none_pull_is_title_line():
    a = _pull(1, "## 概要\n本文\n", title="セクションの無い PR")
    b = _pull(2, f"{CHANGES}\n無し\n", title="無しの PR")
    (notes,) = nd.build([_unit(a, b)]).notes
    assert "#### 移行の手順" not in notes.block
    assert "- セクションの無い PR（#1）\n- 無しの PR（#2）" in notes.block


def test_build_title_line_defuses_closing_keywords():
    a = _pull(7, "## 概要\n本文\n", title="Fix: 落ちる不具合を直す Resolves #30")
    (notes,) = nd.build([_unit(a)]).notes
    assert "- Fix: 落ちる不具合を直す #30（#7）\n" in notes.block


def test_build_prose_goes_under_title_item():
    a = _pull(5, f"{CHANGES}\n地の文\n- 変化\n", title="題")
    (notes,) = nd.build([_unit(a)]).notes
    assert "- 題（#5）\n  地の文\n- 変化（#5）\n" in notes.block


def test_build_no_pulls_marker_is_none():
    (notes,) = nd.build([_unit()]).notes
    assert notes.block.startswith("<!-- ndf:release-notes ndf 11.0.60 none -->\n")


def test_build_replace_removes_whole_item_but_keeps_migration():
    early = _pull(10, f"{CHANGES}\n- 前の説明\n  - 子\n- 残る説明\n\n{MIGRATION}\n- 前の操作\n")
    late = _pull(20, f"{CHANGES}\n- 新しい説明\n\n{REPLACES}\n- #10:  前の説明（#10）\n")
    got = nd.build([_unit(early, late)])
    assert got.unmatched == ()
    block = got.notes[0].block
    assert "前の説明" not in block and "  - 子" not in block
    assert "- 残る説明（#10）" in block and "- 新しい説明（#20）" in block
    assert "- 前の操作（#10）" in block


def test_build_replace_regardless_of_number_order():
    early = _pull(10, f"{CHANGES}\n- 新しい説明\n\n{REPLACES}\n- #20: 後の説明\n")
    late = _pull(20, f"{CHANGES}\n- 後の説明\n- 残る\n")
    got = nd.build([_unit(early, late)])
    assert "後の説明" not in got.notes[0].block and "- 残る（#20）" in got.notes[0].block


def test_build_unmatched_replaces_are_not_applied():
    a = _pull(10, f"{CHANGES}\n- 説明\n")
    b = _pull(20, f"{CHANGES}\n- 別\n\n{REPLACES}\n- #10: 一致しない文\n- #30: 別の単位\n")
    c = _pull(30, f"{CHANGES}\n- 他の単位\n")
    got = nd.build([_unit(a, b), _unit(c, unit="playwright-kit", version="1.0.1")])
    assert "- 説明（#10）" in got.notes[0].block
    assert "- 他の単位（#30）" in got.notes[1].block
    assert got.unmatched == (nd.Replace(20, 10, "一致しない文"), nd.Replace(20, 30, "別の単位"))


# --- digest ---


def test_digest_normalizes_newlines_and_trailing_spaces():
    assert nd.digest("a\nb") == hashlib.sha256(b"a\nb").hexdigest()
    assert nd.digest("a  \r\nb\t") == nd.digest("a\nb")
    assert nd.digest("a\nb") != nd.digest("a\nc")


# --- excess・pull_chars ---


def test_excess_counts_presentation_comment_form():
    limit = int(limits.value("github.body-chars", "count"))
    wrap = len(approval_decide.render_request("", "0" * 40, "0" * 64))
    assert nd.excess("x") <= 0
    fits_body = "x" * (limit - 10)
    assert len(fits_body) <= limit and nd.excess(fits_body) == len(fits_body) + wrap - limit > 0


def test_pull_chars_largest_first():
    a = _pull(1, f"{CHANGES}\n- 短い\n")
    b = _pull(2, f"{CHANGES}\n- とても長い説明の箇条\n\n{MIGRATION}\n- 操作\n")
    got = nd.pull_chars([_unit(a, b)])
    assert [n for n, _ in got] == [2, 1]
    assert got[1] == (1, len("- 短い（#1）"))


# --- unmatched_line・placement_lines ---


def test_unmatched_and_placement_lines():
    assert nd.unmatched_line(()) == "- 当たらなかった置き換える箇条: 無し"
    line = nd.unmatched_line([nd.Replace(20, 10, "文")])
    assert line == "- 当たらなかった置き換える箇条: #20 → #10: 文"
    assert nd.placement_lines("ndf", [4801], [], []) == [
        "- どの単位のディレクトリも変えていないので ndf に載せた PR: #4801",
        "- どの単位の変更点にも載らない PR: 無し",
        "- 当たらなかった置き換える箇条: 無し",
    ]


# --- blocks・inner_spans ---


def _block(unit: str = "ndf", version: str = "11.0.60", *pulls: int, item: str = "- 変化（#1）") -> str:
    return nd.render_block(unit, version, pulls or (1,), [item], [])


def test_blocks_reads_paired_markers_with_spans():
    a, b = _block(), _block("playwright-kit", "1.0.1", 2, 3)
    text = f"## 利用者向けの変化\n- 行\n\n### ndf\n{a}\n\n### playwright-kit\n{b}\n末尾\n"
    got = nd.blocks(text)
    assert [(x.unit, x.version, x.pulls) for x in got] == [("ndf", "11.0.60", (1,)), ("playwright-kit", "1.0.1", (2, 3))]
    assert [text[x.start : x.end] for x in got] == [a, b] == [x.text for x in got]
    assert nd.inner_spans(text) == [(x.start, x.end) for x in got]


def test_blocks_none_pulls_and_crlf():
    a = nd.render_block("ndf", "11.0.60", [], [], [])
    text = ("前\n" + a + "\n後").replace("\n", "\r\n")
    (got,) = nd.blocks(text)
    assert got.pulls == () and nd.digest(got.text) == nd.digest(a)


def test_blocks_skip_unpaired_and_interrupted_markers():
    a = _block()
    start_only = a.split("\n")[0]
    end_only = nd.END_MARK
    text = f"{end_only}\n{start_only}\n途中\n{a}\n{start_only}\n後\n"
    (got,) = nd.blocks(text)
    assert got.text == a
    assert nd.blocks(f"{start_only}\n途中\n") == [] and nd.inner_spans(end_only) == []


def test_blocks_ignore_indented_markers():
    quoted = f"  {nd.END_MARK}"
    a = nd.render_block("ndf", "11.0.60", [1], [f"- 引用（#1）\n{quoted}"], [])
    (got,) = nd.blocks(f"{a}\n")
    assert got.text == a


# --- replace_blocks ---


def test_replace_blocks_changes_only_blocks_and_unmatched_line():
    old_a, old_b = _block(item="- 古い（#1）"), _block("playwright-kit", "1.0.1", 2)
    body = (
        f"## 利用者向けの変化\n- ndf: 12 件\n{nd.unmatched_line(())}\n\n### ndf\n{old_a}\n\n"
        f"### playwright-kit\n{old_b}\n\n## 同意を求めること\n無し\n"
    )
    new = nd.build([_unit(_pull(1, f"{CHANGES}\n- 新しい\n"))]).notes
    line = nd.unmatched_line([nd.Replace(20, 10, "文")])
    got = nd.replace_blocks(body, new, line)
    assert got == body.replace(old_a, new[0].block).replace(nd.unmatched_line(()), line)


def test_replace_blocks_keeps_unmatched_like_line_inside_blocks():
    inner = nd.render_block("ndf", "11.0.60", [1], [f"{nd.unmatched_line(())}（#1）"], [])
    body = f"{nd.unmatched_line(())}\n{inner}\n"
    (note,) = nd.build([_unit()]).notes
    got = nd.replace_blocks(body, [note._replace(block=inner)], "- 当たらなかった置き換える箇条: 新")
    assert got == f"- 当たらなかった置き換える箇条: 新\n{inner}\n"


def test_replace_blocks_missing_block_raises():
    (note,) = nd.build([_unit()]).notes
    try:
        nd.replace_blocks(_block("playwright-kit", "1.0.1"), [note], nd.unmatched_line(()))
    except nd.NotesError as e:
        assert "ndf 11.0.60" in str(e)
    else:
        raise AssertionError("NotesError が出ない")


# --- release_body ---


def test_release_body_drops_markers_and_raises_headings():
    a = _pull(1, f"{CHANGES}\n- 変化\n  - 子\n\n{MIGRATION}\n- 操作\n")
    (notes,) = nd.build([_unit(a)]).notes
    assert nd.release_body(notes.block) == "## 利用者向けの変化\n\n- 変化（#1）\n  - 子\n\n## 移行の手順\n\n- 操作（#1）"


def test_release_body_without_migration_and_crlf():
    (notes,) = nd.build([_unit(_pull(1, f"{CHANGES}\n- 変化\n"))]).notes
    assert nd.release_body(notes.block.replace("\n", "\r\n")) == "## 利用者向けの変化\n\n- 変化（#1）"


# --- notes_trailer・notes_of_message・recorded ---

SHA_A, SHA_B = "a" * 64, "b" * 64


def _commit(sha: str, parent: str | None, message: str) -> dict:
    return {"sha": sha, "parents": [{"sha": parent}] if parent else [], "commit": {"message": message}}


def test_notes_trailer_round_trip_and_broken_lines():
    message = "\n".join(
        [
            "Release: 版上げ",
            "",
            nd.notes_trailer("ndf", "11.0.60", SHA_A),
            nd.notes_trailer("playwright-kit", "1.0.1", SHA_B),
            f"{nd.TRAILER}: ndf 11.0.61 {'a' * 63}",
            f"{nd.TRAILER}: ndf {SHA_A}",
            f" {nd.TRAILER}: ndf 11.0.62 {SHA_A}",
        ]
    )
    assert nd.notes_trailer("ndf", "11.0.60", SHA_A) == f"Ndf-Notes: ndf 11.0.60 {SHA_A}"
    assert nd.notes_of_message(message) == {("ndf", "11.0.60"): SHA_A, ("playwright-kit", "1.0.1"): SHA_B}


def test_recorded_reads_newest_commit_with_lines():
    first = f"Release\n\n{nd.notes_trailer('ndf', '11.0.60', SHA_A)}\n{nd.notes_trailer('playwright-kit', '1.0.1', SHA_A)}"
    again = f"Notes: 変更点を組み直す\n\n{nd.notes_trailer('ndf', '11.0.60', SHA_B)}\n{nd.notes_trailer('playwright-kit', '1.0.1', SHA_A)}"
    commits = [_commit("c1", "base", first), _commit("c2", "c1", again), _commit("c3", "c2", "Fix: 直し")]
    assert nd.recorded(commits, "c3") == {("ndf", "11.0.60"): SHA_B, ("playwright-kit", "1.0.1"): SHA_A}
    assert nd.recorded(commits, "c1") == {("ndf", "11.0.60"): SHA_A, ("playwright-kit", "1.0.1"): SHA_A}
    assert nd.recorded([_commit("c1", None, "Fix: 直し")], "c1") is None


# --- mismatched ---


def test_mismatched():
    (notes,) = nd.build([_unit(_pull(1, f"{CHANGES}\n- 変化\n"))]).notes
    body = f"前\n{notes.block}\n後\n"
    assert nd.mismatched(body, {("ndf", "11.0.60"): notes.sha256}) == []
    loose = body.replace("\n", "  \r\n")
    assert nd.mismatched(loose, {("ndf", "11.0.60"): notes.sha256}) == []
    one_char = body.replace("変化", "変更")
    recorded = {("ndf", "11.0.60"): notes.sha256, ("playwright-kit", "1.0.1"): SHA_A}
    assert nd.mismatched(one_char, recorded) == ["ndf 11.0.60", "playwright-kit 1.0.1"]


# --- 組み直し（notes.rebuild・cli.cmd_notes） ---

BUMP = 7
_UNITS = (("ndf", "11.0.60", (10, 11)), ("playwright-kit", "1.0.1", (12,)))


@dataclass
class _GitHub(FakeHub):
    """git のコミットと参照の更新・PR の本文の書き込みを持つ偽物。`fail` は (方式, パスの末尾) → 送出する誤り（1 回だけ）。"""

    fail: dict[tuple[str, str], Exception] = field(default_factory=dict)
    made_commits: list[dict] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        for (m, tail), exc in list(self.fail.items()):
            if m == method and path.endswith(tail):
                del self.fail[(m, tail)]
                raise exc
        current = self.pulls[BUMP]
        if method == "GET" and "/git/commits/" in path:
            self.requests.append((method, path, payload))
            return {"sha": path.rsplit("/", 1)[1], "tree": {"sha": f"tree-of-{path.rsplit('/', 1)[1][:8]}"}}
        if method == "POST" and path.endswith("/git/commits"):
            self.requests.append((method, path, payload))
            sha = hashlib.sha1(payload["message"].encode() + payload["parents"][0].encode()).hexdigest()
            made = {"sha": sha, "parents": [{"sha": p} for p in payload["parents"]], "commit": {"message": payload["message"]}}
            self.made_commits.append({**made, "tree": payload["tree"]})
            self.commits_of[sha] = [*self.commits_of[payload["parents"][0]], made]
            return {"sha": sha}
        if method == "PATCH" and "/git/refs/heads/" in path:
            self.requests.append((method, path, payload))
            self.pulls[BUMP] = current._replace(head_sha=payload["sha"])
            return {"object": {"sha": payload["sha"]}}
        if method == "PATCH" and path.endswith(f"/issues/{BUMP}"):
            self.requests.append((method, path, payload))
            self.pulls[BUMP] = current._replace(body=payload["body"])
            return {"html_url": "https://example.invalid/7"}
        return super().rest(method, path, payload, params)

    def writes(self) -> list[tuple[str, str]]:
        return [(m, p) for m, p, _ in self.requests if m in ("POST", "PATCH")]


def _pull_body(text: str) -> str:
    return f"## 概要\n本文\n\n{CHANGES}\n{text}\n"


def _bodies() -> dict[int, str]:
    return {10: _pull_body("- a を直した"), 11: _pull_body("- b を足した"), 12: _pull_body("- c を速くした")}


def _composed(bodies: dict[int, str]) -> nd.Composed:
    return nd.build([nd.UnitInput(u, v, tuple(nd.PullBody(n, f"題名 {n}", bodies[n]) for n in numbers)) for u, v, numbers in _UNITS])


def _bump_body(got: nd.Composed) -> str:
    blocks_text = "\n\n".join(n.block for n in got.notes)
    return f"# リリース\n\n## 利用者向けの変化\n\n{nd.unmatched_line(got.unmatched)}\n\n{blocks_text}\n\n## 後ろ\n"


def _message(got: nd.Composed) -> str:
    return "Release: ndf v11.0.60\n\n" + "".join(f"{nd.notes_trailer(n.unit, n.version, n.sha256)}\n" for n in got.notes)


def _hub(monkeypatch: pytest.MonkeyPatch, approved: bool = False) -> _GitHub:
    monkeypatch.setattr(trail, "_RECORDED", {})
    got = _composed(_bodies())
    hub = _GitHub(pulls={BUMP: pull(BUMP, body=_bump_body(got))})
    hub.node_data.update({n: {"title": f"題名 {n}", "body": b} for n, b in _bodies().items()})
    _set_merge_target(hub, _strategy())
    hub.commits_of[HEAD] = [{"sha": HEAD, "parents": [{"sha": "base"}], "commit": {"message": _message(got)}}]
    if approved:
        hub.reviews_of[BUMP] = [
            {"state": "APPROVED", "commit_id": HEAD, "user": {"login": "octocat"}, "submitted_at": "2026-01-01T00:00:00Z"}
        ]
    return hub


def _strategy() -> Strategy:
    s = section("web-develop")
    s["approval"]["via"] = "review"
    return Strategy(s)


def _set_merge_target(hub: _GitHub, strategy: Strategy) -> None:
    """承認の判定が読むマージ先の設定（#4795）。"""
    hub.files = {"main": (json.dumps({"version": 1, "branch_strategy": strategy.section}), "c1")}


def _rebuild(hub: _GitHub) -> notes.Rebuilt:
    return notes.rebuild(hub, _strategy(), BUMP, publish.Publisher(hub, frozenset()))


def _consistent(hub: _GitHub) -> bool:
    current = hub.pulls[BUMP]
    recorded = nd.recorded(hub.commits_of[current.head_sha], current.head_sha)
    return recorded is not None and nd.mismatched(current.body, recorded) == []


def test_rebuild_after_editing_an_included_pull_replaces_only_that_block_and_adds_a_commit_with_all_units(monkeypatch):
    """受け入れ条件 7: 含む PR の本文を直した後、版上げの PR を閉じずに本文の変更点を組み直せる。"""
    hub = _hub(monkeypatch)
    before = hub.pulls[BUMP].body
    hub.node_data[10]["body"] = _pull_body("- a を直した（手順を足した）")
    got = _rebuild(hub)
    after = hub.pulls[BUMP]
    assert got.changed and not got.approval_reset and got.head == after.head_sha != HEAD
    assert "- a を直した（手順を足した）（#10）" in after.body
    old_ndf, old_kit = (b.text for b in nd.blocks(before))
    new_ndf, new_kit = (b.text for b in nd.blocks(after.body))
    assert new_ndf != old_ndf and new_kit == old_kit
    assert before.replace(old_ndf, new_ndf) == after.body
    (made,) = hub.made_commits
    assert made["tree"] == f"tree-of-{HEAD[:8]}" and [p["sha"] for p in made["parents"]] == [HEAD]
    message = made["commit"]["message"]
    assert message.startswith(notes.COMMIT_TITLE)
    assert set(nd.notes_of_message(message)) == {("ndf", "11.0.60"), ("playwright-kit", "1.0.1")}
    assert _consistent(hub)
    assert [i.unit for i in got.notes] == ["ndf", "playwright-kit"]
    # 同じ状態で打ち直すと何も変えない
    writes = len(hub.writes())
    again = _rebuild(hub)
    assert not again.changed and again.head == after.head_sha and len(hub.writes()) == writes


def test_rebuild_restores_a_hand_edited_block_without_adding_a_commit(monkeypatch):
    hub = _hub(monkeypatch)
    original = hub.pulls[BUMP].body
    hub.pulls[BUMP] = hub.pulls[BUMP]._replace(body=original.replace("a を直した", "a を書き換えた"))
    got = _rebuild(hub)
    assert got.changed and got.head == HEAD and hub.made_commits == []
    assert hub.pulls[BUMP].body == original


def test_rebuild_with_secret_shaped_text_keeps_the_body_block_equal_to_the_commit_value(monkeypatch):
    hub = _hub(monkeypatch)
    hub.node_data[11]["body"] = _pull_body("- b を足した ghp_" + "A1b2C3d4" * 5)
    got = _rebuild(hub)
    assert got.changed and "ghp_" + "A1b2C3d4" * 5 not in hub.pulls[BUMP].body
    assert _consistent(hub)


@pytest.mark.parametrize("closed", [True, False])
def test_rebuild_stops_without_writing_when_closed_or_without_blocks(monkeypatch, closed):
    hub = _hub(monkeypatch)
    current = hub.pulls[BUMP]
    hub.pulls[BUMP] = current._replace(state="closed") if closed else current._replace(body="## 概要\nブロックが無い\n")
    with pytest.raises(nd.NotesError):
        _rebuild(hub)
    assert hub.writes() == []


@pytest.mark.parametrize("broken", ["removed_block", "broken_end_marker"])
def test_rebuild_stops_without_writing_when_a_recorded_unit_has_no_block(monkeypatch, broken):
    hub = _hub(monkeypatch)
    current = hub.pulls[BUMP]
    kit = nd.blocks(current.body)[1].text
    damaged = "" if broken == "removed_block" else kit.replace(nd.END_MARK, "")
    hub.pulls[BUMP] = current._replace(body=current.body.replace(kit, damaged))
    hub.node_data[10]["body"] = _pull_body("- a を直し直した")
    with pytest.raises(nd.NotesError, match="playwright-kit 1.0.1"):
        _rebuild(hub)
    assert hub.writes() == []


@pytest.mark.parametrize("change", [{"cross_repository": True}, {"head_ref": "main"}])
def test_rebuild_stops_without_writing_unless_the_head_is_a_bump_branch_of_this_repository(monkeypatch, change):
    hub = _hub(monkeypatch)
    hub.pulls[BUMP] = hub.pulls[BUMP]._replace(**change)
    hub.node_data[10]["body"] = _pull_body("- a を直し直した")
    with pytest.raises(nd.NotesError):
        _rebuild(hub)
    assert hub.writes() == []


@pytest.mark.parametrize("via", ["review", "trail"])
def test_rebuild_posts_the_notice_when_the_approved_body_block_was_edited_by_hand(monkeypatch, via):
    hub = _hub(monkeypatch, approved=via == "review")
    strategy = _strategy()
    if via == "trail":
        strategy = Strategy(section("web-develop"))
        _set_merge_target(hub, strategy)
        # 承認は、提示が固定したマージ先・設定のバージョン・マージする主体が今と同じときだけ有効（#4795）。今の値で提示を作る
        pair, _ = land.config_of(hub, hub.pulls[BUMP])
        fixed = trail.now_of(hub, hub.pulls[BUMP], pair, strategy).fixed
        material = trail.material_digest("資料")
        answering = release_approval.Answering(0, 0)
        hub.comments_of[BUMP] = [
            Authored("octocat", "OWNER", release_approval.render_request("資料", HEAD, material, fixed, hub.repo, BUMP)),
            Authored("octocat", "OWNER", release_approval.render_trail(approval_decide.APPROVED, HEAD, trail.USER_BY, material, answering)),
        ]
    current = hub.pulls[BUMP]
    hub.pulls[BUMP] = current._replace(body=current.body.replace("a を直した", "a を書き換えた"))
    hub.node_data[10]["body"] = _pull_body("- a を直し直した")
    got = notes.rebuild(hub, strategy, BUMP, publish.Publisher(hub, frozenset()))
    assert got.approval_reset and got.approved == HEAD
    assert any(nd.RESET_MARK in c.body for c in hub.comments(BUMP))


def test_rebuild_stops_without_writing_when_an_included_pull_is_unreadable(monkeypatch):
    """受け入れ条件 6・I2: 含む PR の本文を読めなければ、何も書かない。"""
    hub = _hub(monkeypatch)
    del hub.node_data[12]
    with pytest.raises(GitHubError):
        _rebuild(hub)
    assert hub.writes() == []


def test_rebuild_stops_without_writing_when_the_body_exceeds_the_limit(monkeypatch):
    """受け入れ条件 6・I2: 組み直した本文が上限を超えれば、何も書かずに超えた文字数と PR ごとの文字数を返す。"""
    hub = _hub(monkeypatch)
    hub.node_data[11]["body"] = _pull_body("- " + "長" * int(limits.value("github.body-chars", "count")))
    with pytest.raises(assemble.TooLong) as caught:
        _rebuild(hub)
    assert caught.value.excess > 0 and caught.value.items[0]["number"] == 11
    assert hub.writes() == []


def test_rebuild_stops_before_notice_and_commit_on_a_secret_value(monkeypatch):
    secret = "s3cr3t-value-for-notes"
    monkeypatch.setenv("NDF_TEST_TOKEN", secret)
    hub = _hub(monkeypatch, approved=True)
    hub.node_data[10]["body"] = _pull_body(f"- a を直した {secret}")
    with pytest.raises(publish.SteadySecret):
        _rebuild(hub)
    assert hub.writes() == []


def test_rebuild_on_an_approved_head_posts_one_notice_before_the_commit(monkeypatch):
    hub = _hub(monkeypatch, approved=True)
    hub.node_data[10]["body"] = _pull_body("- a を直し直した")
    hub.fail[("PATCH", "/git/refs/heads/release/v1.2.4")] = GitHubError("早送りできない", 422)
    with pytest.raises(GitHubError):
        _rebuild(hub)
    (notice,) = hub.comments(BUMP)
    assert nd.RESET_MARK in notice.body and f"`{HEAD}`" in notice.body
    assert hub.writes()[0] == ("POST", f"/repos/o/r/issues/{BUMP}/comments")
    assert hub.pulls[BUMP].head_sha == HEAD
    # 打ち直しでは同じ head を指す知らせを足さない
    got = _rebuild(hub)
    assert got.approval_reset and got.changed and len(hub.comments(BUMP)) == 1
    assert _consistent(hub)


def test_rebuild_does_not_add_a_commit_when_the_notice_cannot_be_posted(monkeypatch):
    hub = _hub(monkeypatch, approved=True)
    hub.node_data[10]["body"] = _pull_body("- a を直し直した")
    hub.fail[("POST", f"/issues/{BUMP}/comments")] = GitHubError("書けない", 502)
    with pytest.raises(GitHubError):
        _rebuild(hub)
    assert hub.made_commits == [] and hub.pulls[BUMP].head_sha == HEAD


def test_rebuild_writes_only_the_body_when_retried_after_the_body_write_failed(monkeypatch):
    hub = _hub(monkeypatch, approved=True)
    hub.node_data[10]["body"] = _pull_body("- a を直し直した")
    hub.fail[("PATCH", f"/issues/{BUMP}")] = GitHubError("書けない", 502)
    with pytest.raises(notes.BodyUnwritten) as caught:
        _rebuild(hub)
    assert caught.value.approval_reset and caught.value.head == hub.pulls[BUMP].head_sha != HEAD
    assert len(hub.made_commits) == 1
    got = _rebuild(hub)
    assert got.changed and not got.approval_reset and len(hub.made_commits) == 1
    assert _consistent(hub)


def _cli_args(hub: _GitHub, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setattr(cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(cli, "_strategy", lambda args: _strategy())
    return ["notes", "--pr", str(BUMP)]


def test_cmd_notes_outputs(monkeypatch, capsys):
    hub = _hub(monkeypatch, approved=True)
    hub.node_data[12]["body"] = _pull_body("- c をもっと速くした")
    assert cli.main(_cli_args(hub, monkeypatch)) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["outputs"] == {"changed": True, "head": hub.pulls[BUMP].head_sha, "approval_reset": True}
    assert f"`{HEAD}`" in out["summary"]
    assert [(i["kind"], i["name"], i["version"], i["pulls"]) for i in out["items"]] == [
        ("unit", "ndf", "11.0.60", [10, 11]),
        ("unit", "playwright-kit", "1.0.1", [12]),
    ]
    assert all(len(i["notes_sha256"]) == 64 for i in out["items"])


def test_cmd_notes_stops_by_kind(monkeypatch, capsys):
    hub = _hub(monkeypatch)
    hub.pulls[BUMP] = hub.pulls[BUMP]._replace(state="closed")
    assert cli.main(_cli_args(hub, monkeypatch)) != 0
    assert json.loads(capsys.readouterr().out)["cause"]["kind"] == "precondition"
    hub = _hub(monkeypatch)
    del hub.node_data[10]
    cli.main(_cli_args(hub, monkeypatch))
    assert json.loads(capsys.readouterr().out)["cause"]["kind"] == "github"
    hub = _hub(monkeypatch, approved=True)
    hub.node_data[10]["body"] = _pull_body("- a を直し直した")
    hub.fail[("PATCH", f"/issues/{BUMP}")] = GitHubError("書けない", 502)
    cli.main(_cli_args(hub, monkeypatch))
    out = json.loads(capsys.readouterr().out)
    assert out["cause"]["kind"] == "github" and out["outputs"]["approval_reset"] is True and f"`{HEAD}`" in out["summary"]
    hub = _hub(monkeypatch)
    hub.node_data[11]["body"] = _pull_body("- " + "長" * int(limits.value("github.body-chars", "count")))
    cli.main(_cli_args(hub, monkeypatch))
    out = json.loads(capsys.readouterr().out)
    assert out["cause"]["kind"] == "limit" and out["outputs"]["excess"] > 0
