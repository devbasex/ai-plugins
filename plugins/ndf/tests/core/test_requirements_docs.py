"""要求仕様書の形・解析（`ndf.core.requirements_decide`）のテスト（#4735 の詳細設計の「要求仕様書の読み出し」）。"""

from __future__ import annotations

import contextlib
import hashlib
from collections import Counter
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters.git import Git, GitError
from ndf.contracts import worker_paths, worker_paths_open
from ndf.core.plan import inputs_decide
from ndf.core import requirements_decide as rd
from ndf.core import requirements_docs as docs
from ndf.core import requirements_history as history

PATH = "issues/7/requirements.md"
LEGACY = "issues/issue-7-requirements.md"
ORIGIN = "元の Issue: https://github.com/o/r/issues/{}\n"


def _doc_text(*numbers: int, criteria: str = "- [ ] 1. 甲\n- [x] 2. 乙\n") -> str:
    return "# 題\n\n" + "".join(ORIGIN.format(n) for n in numbers) + f"\n## 受け入れ条件\n\n{criteria}\n## 影響\n\n- [ ] 条件でない\n"


def _parse(raw: bytes) -> rd.Doc:
    return rd.parse_doc(PATH, raw, source="tree", commit="a" * 40, repo="o/r")


def test_criterion_digest_is_the_head_of_the_sha256_of_the_sentence() -> None:
    assert rd.criterion_digest("- [ ] 甲が動く") == hashlib.sha256("甲が動く".encode()).hexdigest()[: rd.DIGEST_CHARS]
    assert rd.DIGEST_CHARS == 12


@pytest.mark.parametrize("text", ["- [ ]   甲が動く  ", "- [ ] 1. 甲が動く", "- [X] 甲が動く", "- [x] 12. 甲が動く"])
def test_criterion_digest_ignores_the_mark_the_number_and_the_spaces(text: str) -> None:
    assert rd.criterion_digest(text) == rd.criterion_digest("- [ ] 甲が動く")


def test_criterion_digest_changes_with_the_sentence() -> None:
    assert rd.criterion_digest("- [ ] 甲が動く") != rd.criterion_digest("- [ ] 甲が動き")
    # バージョン番号のような、空白の続かない先頭の数字は文の一部
    assert rd.criterion_digest("- [ ] 11.0 で動く") != rd.criterion_digest("- [ ] 0 で動く")


def test_criteria_of_numbers_the_checkboxes_from_the_top() -> None:
    got = rd.criteria_of(_doc_text(criteria="- [ ] 1. 甲\n- [x] 乙\n- [ ] 3. 丙\n"))
    assert [(c.number, c.text) for c in got] == [(1, "甲"), (2, "乙"), (3, "丙")]
    assert [c.digest for c in got] == [rd.criterion_digest(f"- [ ] {t}") for t in "甲乙丙"]


@pytest.mark.parametrize(("operation", "outcome"), [("取り消す", "公開される"), ("公開する", "下書きのまま")])
def test_criteria_digests_change_with_the_continuation_lines(operation: str, outcome: str) -> None:
    def read(op: str, result: str) -> tuple[rd.Criterion, ...]:
        return rd.criteria_of(_doc_text(criteria=f"- [ ] 前提: 下書きがある\n      操作: {op}\n\n      結果: {result}\n"))

    before, after = read("公開する", "公開される"), read(operation, outcome)
    assert before[0].text == "前提: 下書きがある\n操作: 公開する\n結果: 公開される"
    assert before[0].digest != after[0].digest
    assert rd.criteria_list_digest(before) != rd.criteria_list_digest(after)


def test_criteria_keep_the_brackets_of_the_sentence() -> None:
    lines = ["- [ ] [x] を表示する", "- [ ] [ ] を表示する", "- [ ] - [ ] を表示する"]
    got = rd.criteria_of(_doc_text(criteria="".join(f"{line}\n" for line in lines)))
    assert [c.text for c in got] == ["[x] を表示する", "[ ] を表示する", "- [ ] を表示する"]
    assert [c.digest for c in got] == [rd.criterion_digest(line) for line in lines]


def test_criteria_include_the_indented_code_block() -> None:
    got = rd.criteria_of(_doc_text(criteria="- [ ] 次を出力する\n  ```\n  - [ ] OK\n  ## OK\n  ```\n- [ ] 乙\n"))
    assert [c.text for c in got] == ["次を出力する\n```\n- [ ] OK\n## OK\n```", "乙"]


def test_criterion_digest_rejects_a_sentence_without_the_mark() -> None:
    with pytest.raises(ValueError):
        rd.criterion_digest("甲が動く")


def test_criteria_read_the_code_block_deeper_than_the_list_item() -> None:
    # 項目の本文から 2 つ字下げした囲みの中の `~~~` は中身で、後ろの条件は残る
    got = rd.criteria_of(_doc_text(criteria="- [ ] 次を出力する\n    ```\n  ~~~\n    ```\n- [ ] 乙\n"))
    assert [c.text for c in got] == ["次を出力する\n```\n~~~\n```", "乙"]


def test_criteria_keep_the_indent_and_the_blank_lines_of_the_code() -> None:
    def read(code: str) -> rd.Criterion:
        return rd.criteria_of(_doc_text(criteria=f"- [ ] 次を出力する\n  ```python\n{code}  ```\n"))[0]

    inside = read("  if a:\n      f()\n      g()\n")
    assert inside.text == "次を出力する\n```python\nif a:\n    f()\n    g()\n```"
    assert inside.digest != read("  if a:\n      f()\n  g()\n").digest
    assert inside.digest != read("  if a:\n      f()\n\n      g()\n").digest


@pytest.mark.parametrize("indent", ["  ", "      "])
def test_criteria_do_not_count_the_html_comments(indent: str) -> None:
    def block(example: str) -> str:
        return f"- [ ] 甲 <!-- {example} -->\n{indent}<!--\n- [ ] {example}\n\n{indent}-->\n{indent}結果: 乙\n"

    got = rd.criteria_of(_doc_text(criteria=block("A")))
    assert [c.text for c in got] == ["甲\n結果: 乙"]
    assert got[0].digest == rd.criterion_digest(block("B"))


def test_the_comment_mark_in_the_text_does_not_hide_the_following_criteria() -> None:
    got = rd.criteria_of(_doc_text(criteria="- [ ] 文中の <!-- を残す\n- [ ] 甲\n<!-- 注 -->\n- [ ] 乙\n"))
    assert [c.text for c in got] == ["文中の <!-- を残す", "甲", "乙"]


def test_criteria_keep_the_comment_mark_written_as_code() -> None:
    got = rd.criteria_of(_doc_text(criteria="- [ ] `<!-- 注 -->` を残す\n  ```\n  <!-- 例 -->\n  ```\n"))
    assert [c.text for c in got] == ["`<!-- 注 -->` を残す\n```\n<!-- 例 -->\n```"]


@pytest.mark.parametrize(
    "literal",
    ["`入力例\n    の <!-- {0} --> を扱う`", "`入力例\n      <!-- {0} -->`", "表示は \\<!-- {0} -->", "\\<!-- {0} -->"],
)
def test_criterion_digest_keeps_the_literal_comment_mark(literal: str) -> None:
    got = [rd.criteria_of(_doc_text(criteria=f"- [ ] {literal.format(word)}\n"))[0] for word in ("例", "本番")]
    assert "例" in got[0].text.replace("入力例", "")
    assert got[0].digest != got[1].digest


def test_criteria_keep_the_trailing_blank_lines_of_an_unclosed_fence() -> None:
    def read(tail: str) -> rd.Criterion:
        return rd.criteria_of(f"## 受け入れ条件\n- [ ] 甲\n  ```\n  hello\n{tail}")[0]

    assert read("- [ ] 乙\n").text == read("").text == "甲\n```\nhello"
    assert read("\n- [ ] 乙\n").text == read("\n").text == "甲\n```\nhello\n"


@pytest.mark.parametrize("ending", ["\n", "\n\n"])
def test_criterion_digest_matches_the_criteria_of_the_same_lines(ending: str) -> None:
    block = f"- [ ] 甲\n  ```\n  hello{ending}"
    assert rd.criterion_digest(block) == rd.criteria_of(f"## 受け入れ条件\n{block}")[0].digest


def test_a_trailing_blank_line_does_not_parse_again(monkeypatch: pytest.MonkeyPatch) -> None:
    parsed: list[str] = []
    parse = inputs_decide._MARKDOWN.parse
    monkeypatch.setattr(inputs_decide._MARKDOWN, "parse", lambda text: parsed.append(text) or parse(text))
    rd.criteria_of("## 受け入れ条件\n- [ ] 甲\n\n- [ ] 乙\n\n")

    assert len(parsed) <= 3


def test_a_fence_in_a_comment_does_not_hide_the_following_criteria() -> None:
    got = rd.criteria_of(_doc_text(criteria="- [ ] 甲\n\n<details><!--\n\n```\n-->\n</details>\n\n- [ ] 乙\n"))
    assert [c.text.split("\n", 1)[0] for c in got] == ["甲", "乙"]


def test_a_comment_line_keeps_the_code_after_it() -> None:
    def block(inner: str) -> str:
        return f"- [ ] 甲\n  <!-- 説明 -->\n      if ok:\n{inner}run()"

    assert rd.criterion_digest(block("          ")) != rd.criterion_digest(block("      "))


@pytest.mark.parametrize("opening", ["<details><!--", "文\n\n<details>\n<!--", "文\n      <!--"])
def test_the_fences_in_comments_are_parsed_once(opening: str, monkeypatch: pytest.MonkeyPatch) -> None:
    parsed: list[str] = []
    parse = inputs_decide._MARKDOWN.parse
    monkeypatch.setattr(inputs_decide._MARKDOWN, "parse", lambda text: parsed.append(text) or parse(text))
    example = f"{opening}\n\n```\n-->\n\n" * 8
    got = list(inputs_decide.outside_fences(f"{example}## 後".split("\n")))

    assert got[-1][1] == "## 後"
    assert len(parsed) == 1


@pytest.mark.parametrize(
    "opening, closing",
    [("<details><!--", "--> `<!--`"), ("<details><!--", "--> \\<!--"), ("文\n      <!-- 前置き --> <!--", "-->")],
)
def test_the_comment_ends_at_its_close(opening: str, closing: str) -> None:
    body = f"- [ ] 甲\n\n{opening}\n\n```\n{closing}\n\n- [ ] 乙\n"
    assert [c.text.split("\n")[0] for c in rd.criteria_of(_doc_text(criteria=body))] == ["甲", "乙"]


@pytest.mark.parametrize("comment", ["<!-- メモ -->", "<!-- メモ\n\n      -->"])
def test_a_comment_line_inside_a_paragraph_does_not_change_the_digest(comment: str) -> None:
    rest = "\n      a\n        b"
    assert rd.criterion_digest(f"- [ ] 甲\n      {comment}{rest}") == rd.criterion_digest(f"- [ ] 甲{rest}")


@pytest.mark.parametrize("literal", ["`<!--`", "\\<!--"])
def test_the_code_notation_is_not_read_inside_the_html_block(literal: str) -> None:
    body = f"- [ ] 甲\n\n<details>\n<!-- 前置き --> {literal}\n- [ ] 記入例\n-->\n</details>\n\n- [ ] 乙\n"
    assert [c.text.split("\n")[0] for c in rd.criteria_of(_doc_text(criteria=body))] == ["甲", "乙"]


@pytest.mark.parametrize("value", ["\\<!--", "<!--"])
def test_the_comment_mark_in_an_attribute_does_not_hide_the_following_criteria(value: str) -> None:
    body = f'- [ ] 甲\n\n<!-- メモ --> <span title="{value}">補足</span>\n\n- [ ] 乙\n'
    assert [c.text.split("\n")[0] for c in rd.criteria_of(_doc_text(criteria=body))] == ["甲", "乙"]


@pytest.mark.parametrize(
    "block",
    [
        '<details>\n<span title="説明\n<!-- 補足">本文</span>\n</details>',
        '> <details>\n> <span title="説明\n> <!-- 補足">本文</span>',
        '<details><!--\n\n--> <span title="<!--">補足</span>',
        '<details><!--\n\n--> `<!--` <span title="<!--">本文</span>',
        '<details><!--\n\n--> \\<!-- <span title="<!--">本文</span>',
        '<!-- メモ --> <span title="説明\n<!-- 補足">本文</span>',
        '<details><!--\n\n--> <span title="説明\n<!-- 補足">本文</span>',
        '<details><!--\n\n--> <!-- 注記\n--> <span title="説明\n<!-- 補足">本文</span>',
        '<!-- 注 --> <span title="閉じ記号 --> の例\n<!-- 開き記号の例">本文</span>',
        "<details><!--\n\n--> `\n~~~markdown\n<!-- `\n~~~",
        '<!-- 注\n--> `<span title="` の例 <span title="\n補足\n<!-- 記号の例">本文</span>',
    ],
)
def test_the_comment_mark_in_a_multiline_attribute_does_not_hide_the_following_criteria(block: str) -> None:
    body = f"- [ ] 甲\n\n{block}\n\n- [ ] 乙\n"
    assert [c.text.split("\n")[0] for c in rd.criteria_of(_doc_text(criteria=body))] == ["甲", "乙"]


def test_the_text_after_the_close_is_parsed_inline_once(monkeypatch: pytest.MonkeyPatch) -> None:
    parsed: list[str] = []
    parse = inputs_decide._INLINE.inline.parse
    monkeypatch.setattr(inputs_decide._INLINE.inline, "parse", lambda src, *rest: parsed.append(src) or parse(src, *rest))
    list(inputs_decide.outside_fences("<details><!--\n\n--> `<!--` `<!--` `<!--`".split("\n")))

    assert len(parsed) == 1


@pytest.mark.parametrize(
    "after, count",
    [("```\n<!-- 例 -->\n```", 0), ("本文で `<!--` を示す。", 1)],
)
def test_the_lines_after_a_bare_close_are_not_read_ahead(after: str, count: int, monkeypatch: pytest.MonkeyPatch) -> None:
    parsed: list[str] = []
    parse = inputs_decide._INLINE.inline.parse
    monkeypatch.setattr(inputs_decide._INLINE.inline, "parse", lambda src, *rest: parsed.append(src) or parse(src, *rest))
    list(inputs_decide.outside_fences(f"<details><!--\n\n-->\n{after}".split("\n")))

    assert len(parsed) == count


def test_the_lines_of_a_long_attribute_are_searched_once(monkeypatch: pytest.MonkeyPatch) -> None:
    searched: list[int] = []
    pattern = inputs_decide._UNFINISHED_TAG

    class Counting:
        def match(self, text: str, pos: int):
            searched.append(len(text) - pos)
            return pattern.match(text, pos)

    monkeypatch.setattr(inputs_decide, "_UNFINISHED_TAG", Counting())
    body = '<!-- 注 --> <span title="説明\n' + ' a" b="説明\n' * 100 + '<!-- 記号の例">本文</span>\n\n## 後'
    got = list(inputs_decide.outside_fences(body.split("\n")))

    assert got[-1][1] == "## 後"
    assert sum(searched) < 3 * len(body)


def test_the_marks_of_a_paragraph_are_converted_once(monkeypatch: pytest.MonkeyPatch) -> None:
    converted: list[str] = []
    convert = inputs_decide._token_marks
    monkeypatch.setattr(inputs_decide, "_token_marks", lambda lines, token: converted.append(token.content) or convert(lines, token))
    list(inputs_decide.outside_fences("> `<!--` を説明する".split("\n")))

    assert len(converted) == 1


@pytest.mark.parametrize("body", ["甲\n      <!--\n\nx\n-->", "甲 <!-- a --> と\n      <!--\n\n-->"])
def test_a_paragraph_is_parsed_inline_once(body: str, monkeypatch: pytest.MonkeyPatch) -> None:
    parsed: list[str] = []
    parse = inputs_decide._INLINE.inline.parse
    monkeypatch.setattr(inputs_decide._INLINE.inline, "parse", lambda src, *rest: parsed.append(src) or parse(src, *rest))
    list(inputs_decide.outside_fences(body.split("\n")))

    assert len(parsed) == 1


def test_a_comment_line_before_the_code_does_not_change_the_digest() -> None:
    code = "\n      a\n      b"
    assert rd.criterion_digest(f"- [ ] 甲\n<!-- メモ -->{code}") == rd.criterion_digest(f"- [ ] 甲{code}")


@pytest.mark.parametrize(
    "example",
    [
        "```markdown\n## 受け入れ条件\n\n- [ ] 例\n```\n\n",
        "  ```markdown\n## 受け入れ条件\n\n- [ ] 例\n   ```\n\n",
        # 別の記号の行・短い並び・後ろに語のある行は、囲みを閉じない
        "```text\n~~~\n```\n\n",
        "````markdown\n```\n## 受け入れ条件\n\n- [ ] 例\n````\n\n",
        "~~~\n~~~python\n## 受け入れ条件\n\n- [ ] 例\n~~~~\n\n",
    ],
)
def test_criteria_of_skips_the_headings_in_code_blocks(example: str) -> None:
    assert [c.text for c in rd.criteria_of(example + _doc_text())] == ["甲", "乙"]


def test_criteria_of_returns_nothing_without_checkboxes() -> None:
    assert rd.criteria_of("# 題\n") == ()


def test_criteria_of_rejects_the_same_sentence_twice() -> None:
    with pytest.raises(rd.RequirementsError) as got:
        rd.criteria_of(_doc_text(criteria="- [ ] 1. 甲\n- [ ] 2. 乙\n- [x] 3. 甲\n"))
    assert got.value.cause == "check_failed"
    assert "1" in got.value.detail and "3" in got.value.detail


def test_criteria_list_digest_follows_the_order_of_the_versions() -> None:
    a, b = rd.criteria_of(_doc_text())
    want = hashlib.sha256(f"{a.digest}\n{b.digest}".encode()).hexdigest()[: rd.DIGEST_CHARS]
    assert rd.criteria_list_digest([a, b]) == want
    assert rd.criteria_list_digest([b, a]) != want


def test_parse_doc_reads_the_issues_and_the_criteria() -> None:
    text = _doc_text(7)
    doc = _parse(text.encode())
    assert (doc.path, doc.source, doc.commit, doc.issue, doc.body) == (PATH, "tree", "a" * 40, 7, text)
    assert [c.text for c in doc.criteria] == ["甲", "乙"]
    assert doc.criteria_digest == rd.criteria_list_digest(doc.criteria)


def test_parse_doc_stops_when_an_origin_line_is_missing() -> None:
    with pytest.raises(rd.RequirementsError) as got:
        # 別の Issue の行だけでは足りない
        _parse(_doc_text(8).encode())
    assert got.value.cause == "check_failed"
    assert [g["name"] for g in got.value.gaps] == ["#7"]
    assert all(g["kind"] and g["reason"] for g in got.value.gaps)


def test_parse_doc_reads_beside_an_issue_of_another_repository() -> None:
    text = _doc_text(7).replace("# 題\n\n", "# 題\n\n元の Issue: https://github.com/o/other/issues/8\n", 1)
    assert _parse(text.encode()).issue == 7


def test_parse_doc_stops_when_another_issue_of_the_repository_is_named() -> None:
    with pytest.raises(rd.RequirementsError) as got:
        # 複数の Issue の要求を 1 本に書いたものは読まない（まとめ用の Issue の番号で書き直す）
        _parse(_doc_text(7, 8).encode())
    assert got.value.cause == "check_failed"
    assert [g["name"] for g in got.value.gaps] == ["#8"]
    assert all(g["kind"] and g["reason"] for g in got.value.gaps)


def test_parse_doc_stops_on_bytes_that_are_not_utf8() -> None:
    with pytest.raises(rd.RequirementsError) as got:
        _parse(b"\xff\xfe")
    assert got.value.cause == "check_failed" and PATH in got.value.detail


@pytest.mark.parametrize(("mode", "want"), [("standard", True), ("light", True), ("", True), ("legacy-refactor", False)])
def test_needs_requirements_is_false_only_for_legacy_refactor(mode: str, want: bool) -> None:
    assert rd.needs_requirements(mode) is want


def test_lookup_keeps_the_found_documents_and_the_missing_numbers() -> None:
    doc = _parse(_doc_text(7).encode())
    found = rd.Lookup({7: doc}, (9,))
    assert found.docs[7] is doc and found.missing == (9,)


# 読み先を順にたどる読み出し（`ndf.core.requirements_docs`）

NINE = "issues/9/requirements.md"
LEGACY_NINE = "issues/issue-9-requirements.md"


def _write(repo: Path, path: str = PATH, number: int = 7, mark: str = "甲") -> Path:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_doc_text(number, criteria=f"- [ ] {mark}\n"), encoding="utf-8")
    return target


def _commit(repo: Path, message: str) -> str:
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "--allow-empty", "-qm", message)
    return git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)


def _track(repo: Path, commit: str) -> None:
    git_sandbox.sh(repo, "update-ref", "refs/remotes/origin/main", commit)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    _track(root, _commit(root, "root"))
    return root


def _kw(repo: Path, **kw) -> dict:
    return {"root": repo, "git": Git(repo), "repo": "o/r", "base": "main", "remote": "origin", **kw}


def _lookup(repo: Path, *numbers: int, **kw) -> rd.Lookup:
    return docs.lookup(numbers or (7,), **_kw(repo, **kw))


def _stops(call, cause: str = "precondition") -> rd.RequirementsError:
    with pytest.raises(rd.RequirementsError) as caught:
        call()
    assert caught.value.cause == cause
    return caught.value


def test_sources_come_from_the_result_schema() -> None:
    assert docs.SOURCES == ("worktree", "history", "tree", "release")


def test_lookup_reads_an_untracked_file_of_the_worktree_without_git(tmp_path: Path) -> None:
    _write(tmp_path)
    got = docs.lookup([7], **_kw(tmp_path, git=Git(tmp_path, lambda *a: pytest.fail("git を起動した"))))
    assert got.missing == ()
    assert (got.docs[7].path, got.docs[7].source, got.docs[7].commit) == (PATH, "worktree", None)


def test_lookup_returns_the_version_deleted_on_this_branch(repo: Path) -> None:
    _write(repo)
    held = _commit(repo, "add")
    _track(repo, held)
    (repo / PATH).unlink()
    _commit(repo, "delete")
    got = _lookup(repo).docs[7]
    assert (got.source, got.commit, [c.text for c in got.criteria]) == ("history", held, ["甲"])


def test_lookup_reads_the_tree_of_the_tracking_branch(repo: Path) -> None:
    start = git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)
    _write(repo)
    ahead = _commit(repo, "add on base")
    _track(repo, ahead)
    git_sandbox.sh(repo, "reset", "-q", "--hard", start)
    got = _lookup(repo, 7, 9)
    assert (got.docs[7].source, got.docs[7].commit, got.missing) == ("tree", ahead, (9,))


def test_lookup_ignores_a_deletion_before_the_start_point(repo: Path) -> None:
    # ローカルのベースブランチが古くても、起点（リモート追跡ブランチ）より前の削除は返さない
    _write(repo)
    old = _commit(repo, "add")
    (repo / PATH).unlink()
    _track(repo, _commit(repo, "delete on base"))
    git_sandbox.sh(repo, "checkout", "-q", "-b", "work")
    git_sandbox.sh(repo, "branch", "-f", "main", old)
    _commit(repo, "work")
    assert _lookup(repo) == rd.Lookup({}, (7,))


def test_lookup_takes_each_number_from_its_first_source(repo: Path) -> None:
    _write(repo, mark="起点")
    _track(repo, _commit(repo, "add"))
    _write(repo, mark="作業中")
    _write(repo, NINE, 9)
    got = _lookup(repo, 7, 9)
    assert {n: d.source for n, d in got.docs.items()} == {7: "worktree", 9: "worktree"}
    assert [c.text for c in got.docs[7].criteria] == ["作業中"]


def test_lookup_reads_only_the_given_ref(repo: Path) -> None:
    _write(repo, mark="コミット済み")
    at = _commit(repo, "add")
    _write(repo, mark="作業中")
    got = _lookup(repo, ref="HEAD", base="no-such-branch").docs[7]
    assert (got.source, got.commit, [c.text for c in got.criteria]) == ("tree", at, ["コミット済み"])
    assert _lookup(repo, 9, ref=at).missing == (9,)
    _stops(lambda: _lookup(repo, ref="no-such-ref"))


def test_lookup_stops_without_the_tracking_branch(repo: Path) -> None:
    assert "git fetch" in _stops(lambda: _lookup(repo, base="gone")).detail


def test_lookup_stops_on_a_shallow_clone(repo: Path, tmp_path: Path) -> None:
    _commit(repo, "second")
    clone = tmp_path / "clone"
    git_sandbox.sh(tmp_path, "clone", "-q", "--depth", "1", repo.as_uri(), str(clone))
    # 起点（origin/main）と HEAD が同じなら履歴を調べないので、HEAD を先へ進めて削除を探す範囲を作る
    git_sandbox.sh(clone, "commit", "--allow-empty", "-qm", "local")
    assert "--unshallow" in _stops(lambda: _lookup(clone)).detail


def test_lookup_reports_a_git_failure_as_a_precondition(tmp_path: Path) -> None:
    _stops(lambda: _lookup(tmp_path))


class _CountingGit:
    """`lookup` が使う `Git` の操作を、git を起動せずに返し、起動 1 回にあたる操作を数える。

    ツリーと本文は、置換参照を読まず取得もしない環境（`pinned`・`isolated` が返す写し）でしか読ませない。
    """

    def __init__(self, entries: list, store: dict, log: list, *, local: bool = False) -> None:
        self.entries = entries
        self.store = store
        self.log = log
        self.local = local
        self.started: list[str] = []
        self.listed: list[tuple[str, ...]] = []
        self.read: list[tuple[str, ...]] = []

    def _local(self) -> "_CountingGit":
        twin = _CountingGit(self.entries, self.store, self.log, local=True)
        twin.started, twin.listed, twin.read = self.started, self.listed, self.read
        return twin

    @contextlib.contextmanager
    def isolated(self, objects: Path, id_length: int):
        yield self._local()

    def pinned(self) -> "_CountingGit":
        return self._local()

    def commit_or_none(self, ref: str) -> str:
        self.started.append("rev-parse")
        return BASE

    def history_start(self) -> tuple[bool, Path, str]:
        self.started.append("rev-parse")
        return False, Path("objects"), DELETE

    def name_status_log(self, include, exclude) -> list:
        self.started.append("log")
        return self.log

    def tree_entries(self, commit: str, *paths: str) -> list:
        assert self.local, "取得と置換参照を止めない環境でツリーを読んだ"
        self.started.append("ls-tree")
        self.listed.append(paths)
        if self.entries is None:
            raise GitError("git ls-tree が失敗（終了コード 128）: fatal: not a tree object")
        return [entry for entry in self.entries if entry[3] in paths]

    def objects(self, *names: str) -> list:
        assert self.local, "取得と置換参照を止めない環境で本文を読んだ"
        self.started.append("cat-file")
        self.read.append(names)
        return [self.store.get(name) for name in names]

    @contextlib.contextmanager
    def object_reader(self):
        # 何回頼んでも 1 つの `cat-file` で読む。1 回も頼まなければ起動しない
        opened = False

        def read(*names: str) -> list:
            nonlocal opened
            assert self.local, "取得と置換参照を止めない環境で本文を読んだ"
            if not names:
                return []
            if not opened:
                self.started.append("cat-file")
                opened = True
            self.read.append(names)
            return [self.store.get(name) for name in names]

        yield read


BASE, KEPT, DELETE = "b" * 40, "c" * 40, "d" * 40
OLD, NINE_ID = "1" * 40, "9" * 40


def _pairs(*numbers: int) -> tuple[str, ...]:
    """番号ごとの（新しい形・旧い形）の候補のパス。起点のツリーの一覧はこの 2 本を 1 回で調べる。"""
    return tuple(path for n in numbers for path in (f"issues/{n}/requirements.md", f"issues/issue-{n}-requirements.md"))


def _counting(entries, store=None, log=()) -> _CountingGit:
    return _CountingGit(entries, store or {}, list(log))


def _counted_lookup(tmp_path: Path, git: _CountingGit, *numbers: int) -> rd.Lookup:
    return docs.lookup(numbers or (7,), root=tmp_path, git=git, repo="o/r", base="main", remote="origin")


def test_lookup_reads_the_history_and_the_base_tree_within_the_limit(tmp_path: Path) -> None:
    # 番号が増えても、git の起動は起点の解決・履歴・ツリーの一覧・本文の読み出しの各 1 回以下
    store = {
        OLD: ("blob", _doc_text(7).encode()),
        NINE_ID: ("blob", _doc_text(9).encode()),
        f"{KEPT}:issues": ("tree", {"issue-7-requirements.md": ("100644", OLD)}),
        f"{DELETE}:issues": ("tree", {}),
    }
    log = [(DELETE, (KEPT,), [("D", LEGACY, OLD, "100644")])]
    git = _counting([("100644", "blob", NINE_ID, LEGACY_NINE)], store, log)
    got = _counted_lookup(tmp_path, git, 7, 9, 10, 11)
    assert {n: (d.source, d.commit) for n, d in got.docs.items()} == {7: ("history", KEPT), 9: ("tree", BASE)}
    assert got.missing == (10, 11)
    # このブランチで消えた要求仕様書と起点のツリーの要求仕様書の本文は、1 回の `cat-file` でまとめて読む（詳細設計の上限）
    assert Counter(git.started) == {"rev-parse": 2, "log": 1, "ls-tree": 1, "cat-file": 1}
    # 起点のツリーは `issues/` の全体でなく、照会の番号のパスだけを 1 回で一覧にする
    assert git.listed == [_pairs(7, 9, 10, 11)]


def test_lookup_reads_numbers_found_in_the_history_without_the_base_tree(tmp_path: Path) -> None:
    # 全部の番号が履歴で見つかれば、起点のツリーを読まない（手元に無くても止まらない）
    store = {OLD: ("blob", _doc_text(7).encode()), f"{KEPT}:issues": ("tree", {"issue-7-requirements.md": ("100644", OLD)})}
    git = _counting(None, store, [(DELETE, (KEPT,), [("D", LEGACY, OLD, "100644")])])
    got = _counted_lookup(tmp_path, git)
    assert (got.docs[7].source, got.docs[7].commit) == ("history", KEPT)
    assert Counter(git.started) == {"rev-parse": 2, "log": 1, "cat-file": 1}


def test_lookup_reads_the_base_tree_for_a_number_restored_on_the_branch(tmp_path: Path) -> None:
    # 消した後で戻した番号は、履歴では選ばれないので起点のツリーを読む
    restored = ("tree", {"issue-7-requirements.md": ("100644", OLD)})
    store = {OLD: ("blob", _doc_text(7).encode()), f"{KEPT}:issues": restored, f"{DELETE}:issues": restored}
    git = _counting([("100644", "blob", OLD, LEGACY)], store, [(DELETE, (KEPT,), [("D", LEGACY, OLD, "100644")])])
    got = _counted_lookup(tmp_path, git)
    assert (got.docs[7].source, got.docs[7].commit) == ("tree", BASE)
    assert git.listed == [_pairs(7)]


def test_lookup_shares_the_base_tree_between_unrecorded_and_restored_numbers(tmp_path: Path) -> None:
    # 削除の記録が無い番号と消した後で戻した番号が混ざっても、起点のツリーの一覧と本文の読み出しは 1 回ずつ
    restored = ("tree", {"issue-7-requirements.md": ("100644", OLD)})
    store = {
        OLD: ("blob", _doc_text(7).encode()),
        NINE_ID: ("blob", _doc_text(9).encode()),
        f"{KEPT}:issues": restored,
        f"{DELETE}:issues": restored,
    }
    log = [(DELETE, (KEPT,), [("D", LEGACY, OLD, "100644")])]
    git = _counting([("100644", "blob", OLD, LEGACY), ("100644", "blob", NINE_ID, LEGACY_NINE)], store, log)
    got = _counted_lookup(tmp_path, git, 7, 9)
    assert {n: (d.source, d.commit) for n, d in got.docs.items()} == {7: ("tree", BASE), 9: ("tree", BASE)}
    assert Counter(git.started) == {"rev-parse": 2, "log": 1, "ls-tree": 1, "cat-file": 1}
    assert git.listed == [_pairs(7, 9)]
    # 戻した番号の起点の本文は削除直前の内容と同じ id なので、1 回の読み出しの中でも 1 回だけ読む
    assert [name for names in git.read for name in names].count(OLD) == 1


def test_lookup_does_not_read_the_base_body_of_a_number_found_in_the_history(tmp_path: Path) -> None:
    # 履歴で見つかる番号の起点の本文は、起点のツリーを一覧にする照会でも読まない
    base_seven = "2" * 40
    store = {
        OLD: ("blob", _doc_text(7).encode()),
        NINE_ID: ("blob", _doc_text(9).encode()),
        f"{KEPT}:issues": ("tree", {"issue-7-requirements.md": ("100644", OLD)}),
        f"{DELETE}:issues": ("tree", {}),
    }
    log = [(DELETE, (KEPT,), [("D", LEGACY, OLD, "100644")])]
    git = _counting([("100644", "blob", base_seven, LEGACY), ("100644", "blob", NINE_ID, LEGACY_NINE)], store, log)
    got = _counted_lookup(tmp_path, git, 7, 9)
    assert {n: (d.source, d.commit) for n, d in got.docs.items()} == {7: ("history", KEPT), 9: ("tree", BASE)}
    assert Counter(git.started) == {"rev-parse": 2, "log": 1, "ls-tree": 1, "cat-file": 1}
    assert base_seven not in git.read[0]


def test_lookup_reads_the_base_body_of_a_restored_number_after_the_history(tmp_path: Path) -> None:
    # 戻した番号の起点の本文が削除直前の内容と違う id なら、履歴の後でその本文だけを同じ `cat-file` へ追加で頼む
    base_seven = "2" * 40
    restored = ("tree", {"issue-7-requirements.md": ("100644", base_seven)})
    store = {
        OLD: ("blob", b"old"),
        base_seven: ("blob", _doc_text(7).encode()),
        NINE_ID: ("blob", _doc_text(9).encode()),
        f"{KEPT}:issues": ("tree", {"issue-7-requirements.md": ("100644", OLD)}),
        f"{DELETE}:issues": restored,
    }
    log = [(DELETE, (KEPT,), [("D", LEGACY, OLD, "100644")])]
    git = _counting([("100644", "blob", base_seven, LEGACY), ("100644", "blob", NINE_ID, LEGACY_NINE)], store, log)
    got = _counted_lookup(tmp_path, git, 7, 9)
    assert {n: (d.source, d.commit) for n, d in got.docs.items()} == {7: ("tree", BASE), 9: ("tree", BASE)}
    assert git.read[1:] == [(base_seven,)]
    assert Counter(git.started) == {"rev-parse": 2, "log": 1, "ls-tree": 1, "cat-file": 1}


def test_lookup_reads_the_given_ref_with_one_listing_and_one_read(tmp_path: Path) -> None:
    git = _counting([("100644", "blob", NINE_ID, NINE)], {NINE_ID: ("blob", _doc_text(9).encode())})
    got = docs.lookup([9, 7], root=tmp_path, git=git, repo="o/r", base="main", remote="origin", ref="HEAD")
    assert (got.docs[9].source, got.missing) == ("tree", (7,))
    assert Counter(git.started) == {"rev-parse": 1, "ls-tree": 1, "cat-file": 1}
    assert git.listed == [_pairs(7, 9)]


def test_lookup_reads_the_tree_without_the_replace_refs(repo: Path) -> None:
    # 置換参照があっても、返すコミットの本当の内容を読む（`Doc.commit` と読んだ内容を一致させる）
    _write(repo, mark="本物")
    at = _commit(repo, "add")
    _track(repo, at)
    real = git_sandbox.sh(repo, "rev-parse", f"{at}:{PATH}", strip=True)
    fake = _write(repo, "fake.md", mark="置換")
    other = git_sandbox.sh(repo, "hash-object", "-w", str(fake), strip=True)
    git_sandbox.sh(repo, "replace", real, other)
    fake.unlink()
    (repo / PATH).unlink()
    for got in (_lookup(repo, ref=at).docs[7], _lookup(repo).docs[7]):
        assert (got.commit, [c.text for c in got.criteria]) == (at, ["本物"])


def test_lookup_does_not_take_an_unreadable_base_tree_as_absent(tmp_path: Path) -> None:
    # 部分クローンでツリーが手元に無ければ、要求仕様書が無いとはみなさず、git の失敗を示す 1 行で止まる
    detail = _stops(lambda: _counted_lookup(tmp_path, _counting(None))).detail
    assert "not a tree object" in detail and "\n" not in detail


def test_lookup_does_not_take_an_unreadable_body_as_absent(tmp_path: Path) -> None:
    detail = _stops(lambda: _counted_lookup(tmp_path, _counting([("100644", "blob", OLD, LEGACY)]))).detail
    assert LEGACY in detail and BASE in detail and "\n" not in detail


def test_lookup_reads_only_the_names_of_the_numbers(tmp_path: Path) -> None:
    entries = [
        ("100644", "blob", OLD, "issues/issue-78-requirements.md"),
        ("100644", "blob", OLD, "issues/issue-7-8-requirements.md"),
        ("100644", "blob", OLD, "issues/issue-007-requirements.md"),
        ("100644", "blob", OLD, "issues/issue-7-design.md"),
    ]
    git = _counting(entries, {OLD: ("blob", b"broken \xff")})
    assert _counted_lookup(tmp_path, git, 7, 8) == rd.Lookup({}, (7, 8))


def test_find_returns_each_doc_once_in_the_given_order(tmp_path: Path) -> None:
    _write(tmp_path)
    _write(tmp_path, NINE, 9)
    assert [d.issue for d in docs.find([9, 7, 9], **_kw(tmp_path))] == [9, 7]


def test_find_stops_on_a_missing_number(repo: Path) -> None:
    _write(repo)
    error = _stops(lambda: docs.find([7, 9], **_kw(repo)), "incomplete")
    assert [g["name"] for g in error.gaps] == ["#9"]
    assert all(g["kind"] and g["reason"] for g in error.gaps)


def test_worktree_candidates_match_whole_numbers(tmp_path: Path) -> None:
    for path, number in (("issues/issue-78-requirements.md", 78), ("issues/issue-7-8-requirements.md", 7)):
        _write(tmp_path, path, number)
    assert docs.worktree_candidates(tmp_path, frozenset({7, 8})) == {}


def test_worktree_candidates_stop_when_the_root_cannot_be_opened(tmp_path: Path) -> None:
    # 作業場所の根を開けなければ、要求仕様書が無いとは読まずに止まる
    assert "no-such" in _stops(lambda: docs.worktree_candidates(tmp_path / "no-such", frozenset({7}))).detail


def test_worktree_candidates_read_only_the_exact_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 大文字と小文字を区別しない作業場所（名前で開くと別の名前のファイルも開ける）でも、記録された名前が違えば読まない
    _write(tmp_path, "issues/7/Requirements.md")
    monkeypatch.setattr(worker_paths, "read_bytes", lambda *a, **k: pytest.fail("名前の違うファイルを開いた"))
    assert docs.worktree_candidates(tmp_path, frozenset({7})) == {}


def test_worktree_candidates_read_a_folder_without_the_list_permission(tmp_path: Path) -> None:
    # 大文字と小文字を区別するファイルシステムでは一覧を読まないので、`issues/` は検索権限だけで読める
    _write(tmp_path)
    (tmp_path / "issues").chmod(0o300)
    try:
        assert list(docs.worktree_candidates(tmp_path, frozenset({7}))) == [PATH]
    finally:
        (tmp_path / "issues").chmod(0o755)


@pytest.mark.parametrize(
    ("recorded", "expected"),
    [
        ({"ISSUES", "7", "requirements.md"}, []),
        ({"issues", "7", "Requirements.md"}, []),
        ({"issues", "7", "requirements.md"}, [PATH]),
    ],
)
def test_worktree_candidates_on_a_case_folding_filesystem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recorded, expected) -> None:
    # 区別しないファイルシステムでは、`issues/` とファイルの両方の名前を記録された名前と比べる（Git のツリーと同じ候補）
    _write(tmp_path)
    monkeypatch.setattr(docs, "_folds_case", lambda *a: True)
    monkeypatch.setattr(docs, "_entry_names", lambda fd: recorded)
    assert list(docs.worktree_candidates(tmp_path, frozenset({7}))) == expected


def test_worktree_candidates_without_the_folder_are_empty(tmp_path: Path) -> None:
    assert docs.worktree_candidates(tmp_path, frozenset({7})) == {}


def _link(target: Path, repo: Path) -> None:
    kept = repo / "kept.md"
    target.rename(kept)
    target.symlink_to(kept)


def _link_folder(target: Path, repo: Path) -> None:
    target.parent.rename(repo / "kept")
    target.parent.symlink_to(repo / "kept")


@pytest.mark.parametrize(
    ("spoil", "kind"),
    [
        (_link, "symlink"),
        (_link_folder, "symlink"),
        (lambda target, repo: target.chmod(0o666), "foreign"),
        (lambda target, repo: target.parent.chmod(0o777), "shared"),
    ],
)
def test_worktree_candidates_do_not_read_an_unsafe_file(tmp_path: Path, spoil, kind: str) -> None:
    spoil(_write(tmp_path), tmp_path)
    assert kind in _stops(lambda: docs.worktree_candidates(tmp_path, frozenset({7}))).detail


def test_worktree_candidates_do_not_read_a_file_with_an_acl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path)
    monkeypatch.setattr(worker_paths, "has_acl", lambda fd: True)
    monkeypatch.setattr(worker_paths.os, "fdopen", lambda *a, **k: pytest.fail("内容を読んだ"))
    assert "acl" in _stops(lambda: docs.worktree_candidates(tmp_path, frozenset({7}))).detail


def test_worktree_candidates_read_a_file_writable_by_the_private_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path).chmod(0o664)
    _write(tmp_path, NINE, 9).chmod(0o664)
    monkeypatch.setattr(worker_paths_open, "_private_group", lambda gid: True)
    assert list(docs.worktree_candidates(tmp_path, frozenset({7, 9}))) == [PATH, NINE]


def test_tree_candidates_read_regular_files_and_stop_on_a_link(repo: Path) -> None:
    _write(repo).chmod(0o755)
    _write(repo, "issues/issue-78-requirements.md", 78)
    at = _commit(repo, "executable")
    assert list(docs.tree_candidates(Git(repo), at, frozenset({7}))[0]) == [PATH]
    (repo / PATH).unlink()
    (repo / PATH).symlink_to("issue-78-requirements.md")
    linked = _commit(repo, "link")
    _stops(lambda: docs.tree_candidates(Git(repo), linked, frozenset({7})))
    assert list(docs.tree_candidates(Git(repo), linked, frozenset({78}))[0]) == ["issues/issue-78-requirements.md"]


def test_tree_candidates_stop_on_a_directory_of_the_name(repo: Path) -> None:
    (repo / PATH).mkdir(parents=True)
    (repo / PATH / "x.md").write_text("x\n", encoding="utf-8")
    at = _commit(repo, "directory")
    _stops(lambda: docs.tree_candidates(Git(repo), at, frozenset({7})))


def test_worktree_candidates_list_each_folder_once_on_a_case_folding_filesystem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 区別しないファイルシステムでも、一覧の列挙は照会ごとに根・`issues/`・見つかった番号のディレクトリの 1 回ずつで、同じディレクトリを読み直さない
    _write(tmp_path)
    _write(tmp_path, NINE, 9)
    listed: list[int] = []
    monkeypatch.setattr(docs, "_folds_case", lambda *a: True)
    monkeypatch.setattr(docs, "_entry_names", lambda fd: listed.append(fd) or {"issues", "7", "9", "requirements.md"})
    assert sorted(docs.worktree_candidates(tmp_path, frozenset({7, 9, 10}))) == [PATH, NINE]
    assert len(listed) == len(set(listed)) == 4


# --- 履歴を新旧の両方の形で読む（#5300 の決定 3「履歴を読む経路」） ----------------------------------------------

NEW = "issues/7/requirements.md"


def _put(repo: Path, path: str, number: int = 7, mark: str = "甲") -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    _write(repo, path, number, mark)


def _at(repo: Path, *paths: tuple[str, str]) -> str:
    """`paths`（パス, 内容）のファイルを持つコミットを作り、起点のリモート追跡ブランチをそれに向け、作業場所はその親へ戻す。"""
    parent = git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)
    for path, mark in paths:
        _put(repo, path, mark=mark)
    at = _commit(repo, "docs")
    _track(repo, at)
    git_sandbox.sh(repo, "checkout", "-q", "-b", "elsewhere", parent)
    return at


def test_ref_reads_a_commit_that_has_only_the_legacy_form(repo: Path) -> None:
    _put(repo, LEGACY)
    at = _commit(repo, "legacy")
    got = _lookup(repo, ref=at)
    assert (got.docs[7].path, got.docs[7].source, got.docs[7].commit, got.warnings) == (LEGACY, "tree", at, ())


def test_ref_and_the_base_tree_and_the_release_read_the_same_new_form_when_both_exist(repo: Path) -> None:
    # 移行で衝突して旧い形を残したコミット。3 つの読み方が同じ新しい形の本文を返し、旧い形が残っていることを警告で知らせる
    at = _at(repo, (LEGACY, "旧"), (NEW, "新"))
    by_ref = _lookup(repo, ref=at)
    by_base = _lookup(repo)
    mapping = {"commit": at, "runs": []}
    by_release = history.release_docs(Git(repo), "origin", mapping, frozenset({7}), "o/r", None)
    assert [d.path for d in (by_ref.docs[7], by_base.docs[7], by_release[0])] == [NEW] * 3
    assert by_ref.docs[7].body == by_base.docs[7].body == by_release[0].body and "新" in by_ref.docs[7].body
    assert LEGACY in by_ref.warnings[0] and by_base.warnings == by_ref.warnings


def test_release_reads_a_commit_that_has_only_the_legacy_form(repo: Path) -> None:
    at = _at(repo, (LEGACY, "旧"))
    got = history.release_docs(Git(repo), "origin", {"commit": at, "runs": []}, frozenset({7}), "o/r", None)
    assert [(d.path, d.commit) for d in got] == [(LEGACY, at)]


def test_the_base_tree_reads_the_new_form_that_replaced_the_legacy_one(repo: Path) -> None:
    at = _at(repo, (NEW, "新"))
    got = _lookup(repo)
    assert (got.docs[7].path, got.docs[7].source, got.docs[7].commit) == (NEW, "tree", at)


def test_the_history_reads_the_last_body_before_the_confirmation_across_the_migration(repo: Path) -> None:
    # 旧い形で作り、移行で新しい形へ移し、新しい形で直し、確定仕様化で消した履歴。消す直前の本文を返し、移行の前の本文は返さない
    _track(repo, git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True))
    _put(repo, LEGACY, mark="移行の前")
    _commit(repo, "旧い形")
    (repo / LEGACY).unlink()
    _put(repo, NEW, mark="移行の前")
    _commit(repo, "移行")
    _put(repo, NEW, mark="移行の後")
    last = _commit(repo, "直す")
    (repo / NEW).unlink()
    _commit(repo, "確定仕様化")
    got = _lookup(repo).docs[7]
    assert (got.source, got.path, got.commit) == ("history", NEW, last) and "移行の後" in got.body


def test_a_migration_alone_is_not_counted_as_a_deletion(repo: Path) -> None:
    # 旧い形を消したコミットの結果のツリーに新しい形があれば配置の変更。履歴の削除に数えず、起点のツリーの本文を読む
    start = git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)
    _put(repo, LEGACY)
    _track(repo, _commit(repo, "旧い形"))
    (repo / LEGACY).unlink()
    _put(repo, NEW, mark="新")
    _commit(repo, "移行")
    git_sandbox.sh(repo, "checkout", "-q", "-b", "other", start)
    _put(repo, NEW, mark="新")
    _commit(repo, "手元")
    # 手元では新しい形が作業場所にあるので、起点のツリー（旧い形）を読むのは作業場所を空にした場合
    (repo / NEW).unlink()
    got = _lookup(repo).docs[7]
    assert got.source != "history"


def test_one_query_starts_the_same_git_processes_however_many_commits_are_candidates(tmp_path: Path) -> None:
    # 新旧の形の削除と移行のコミットが何件あっても、起動は起点の解決・履歴・本文の各 1 回以下で、コミットごとの `ls-tree` は無い
    commits = [f"{n:040x}" for n in range(10, 16)]
    store = {OLD: ("blob", _doc_text(7).encode())}
    log = []
    for at, parent in zip(commits, [KEPT, *commits]):
        store[f"{at}:issues"] = ("tree", {"7": ("040000", "t" * 40)})
        store[f"{at}:issues/7"] = ("tree", {"requirements.md": ("100644", OLD)})
        store[f"{parent}:issues"] = ("tree", {"issue-7-requirements.md": ("100644", OLD)})
        log.append((at, (parent,), [("D", LEGACY, OLD, "100644"), ("A", NEW, "0" * 40, "100644")]))
    git = _counting([("100644", "blob", OLD, NEW)], store, log)
    got = _counted_lookup(tmp_path, git)
    # 旧い形の削除はどれも配置の変更なので、履歴の削除に数えず、起点のツリーを読む
    assert (got.docs[7].source, got.docs[7].path) == ("tree", NEW)
    assert Counter(git.started) == {"rev-parse": 2, "log": 1, "ls-tree": 1, "cat-file": 1}
