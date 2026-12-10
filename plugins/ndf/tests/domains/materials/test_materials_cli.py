"""`ndf materials` の材料の組み立てと、本文を読めない課題・git の外の扱い（#3569）。"""

from __future__ import annotations

import json
from pathlib import Path

import git_sandbox
import pytest
from tickets_world import joined

from ndf.core import requirements_decide as rd
from ndf.domains.materials import cli, collect

BODY = """## 種類

不具合

## 対象範囲

`src/app.py` と [設定](conf/app.toml) を直し、`src/new_mod.py` を足す。`--flag` と `$HOME` と `some word` は候補でない。

```text
`src/fenced.py`
```

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない |
"""
DESIGN = """# 設計

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #7 | 実装する | — | `lib/extra.py`、`src/app.py` |
| #8 | 実装する | — | `other.py` |
"""
REQ = """# 要求

元の Issue: https://github.com/o/r/issues/7

## 種類

機能追加

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる（引数を足す） |

## 対象範囲

`lib/req_only.py` と `src/app.py` を使い、[保存先から解くリンク](../../lib/req_link.py) と [根の外](../../../outside.py) を指す。

## 受け入れ条件

- [ ] 動く
"""
FILES = [
    "src/app.py",
    "tests/test_app.py",
    "conf/app.toml",
    "lib/extra.py",
    "lib/req_only.py",
    "lib/req_link.py",
    "issues/7/design.md",
]


def _doc(text: str = REQ, number: int = 7) -> rd.Doc:
    return rd.parse_doc(f"issues/{number}/requirements.md", text.encode(), source="worktree", commit=None, repo="o/r")


def test_issue_materials_reads_kind_and_interface_from_the_requirements(tmp_path):
    (tmp_path / "issues").mkdir()
    (tmp_path / "issues" / "7").mkdir(parents=True, exist_ok=True)
    (tmp_path / "issues" / "7/design.md").write_text(DESIGN, encoding="utf-8")
    designs = collect.design_files(tmp_path, [7], FILES)[7]
    assert designs == [("issues/7/design.md", ["lib/extra.py", "src/app.py"])]
    # 報告の本文の種類と影響（不具合・変わらない）は使わない
    got = collect.issue_materials(7, BODY, FILES, designs, _doc())
    assert got["kind"] == "機能追加"
    assert got["public_interface"] == {"value": "変わる", "cell": "変わる（引数を足す）"}
    paths = {f["path"]: f for f in got["files"]}
    # 要求仕様書のリンク先は要求仕様書の保存先（issues/）から解き、根の外を指すリンクは拾わない
    assert set(paths) == {"src/app.py", "conf/app.toml", "src/new_mod.py", "lib/req_only.py", "lib/req_link.py", "lib/extra.py"}
    assert (paths["lib/req_link.py"]["source"], paths["lib/req_link.py"]["exists"]) == ("要求仕様書", True)
    assert paths["src/app.py"]["tests"] == ["tests/test_app.py"]
    assert (paths["src/app.py"]["source"], paths["src/app.py"]["section"]) == ("本文", "対象範囲")
    assert (paths["lib/req_only.py"]["source"], paths["lib/req_only.py"]["section"]) == ("要求仕様書", "対象範囲")
    assert paths["src/new_mod.py"]["exists"] is False
    assert paths["lib/extra.py"]["source"] == "設計"


def test_requirements_links_are_decoded_and_may_name_new_files_at_the_root():
    """リンク先はパス成分をデコードして突き合わせし、リンクで明示した直下の新しいファイルも候補に残す。"""
    text = REQ.replace(
        "## 受け入れ条件",
        "[日本語](../../docs/設定%20一覧.md) と [空白](<../../docs/my file.md>) と [クエリ](../../lib/req_link.py?plain=1#L3) と"
        " [直下の新規](../../config.toml) と [メール](mailto:a@example.com) と [外](https://example.com/x.md) と"
        " [接続先](//[host:port]/docs) と [拡張子なし](../../Dockerfile) と [隠し](../../.gitignore)。\n\n## 受け入れ条件",
    )
    files = [*FILES, "docs/設定 一覧.md", "docs/my file.md"]
    paths = {f["path"]: f for f in collect.issue_materials(7, "", files, [], _doc(text))["files"]}
    assert paths["docs/設定 一覧.md"]["exists"] is True
    assert paths["docs/my file.md"]["exists"] is True
    assert paths["lib/req_link.py"]["exists"] is True
    assert (paths["config.toml"]["exists"], paths["config.toml"]["source"]) == (False, "要求仕様書")
    assert not {"a@example.com", "mailto:a@example.com", "x.md"} & set(paths)
    # ホストつきのリンクは解析せずに落とし、拡張子の無いリンク先も新しいファイルの候補に残す
    assert not {p for p in paths if "host" in p}
    assert (paths["Dockerfile"]["exists"], paths[".gitignore"]["exists"]) == (False, False)


def test_links_that_do_not_resolve_inside_the_repository_are_not_new_candidates():
    """GitHub のサイトのページや、リポジトリに無いディレクトリを指すリンクは、本文でも要求仕様書でも新規の候補にしない。"""
    body = "[組織](/orgs/example) と [設定画面](settings/profile) と [新規](conf/new.toml)。"
    text = REQ.replace("## 受け入れ条件", "[外の保存先](../../orgs/example) と [新規](../../lib/new.py)。\n\n## 受け入れ条件")
    paths = {f["path"]: f for f in collect.issue_materials(7, body, FILES, [], _doc(text))["files"]}
    assert not {"orgs/example", "/orgs/example", "settings/profile"} & set(paths)
    assert (paths["conf/new.toml"]["exists"], paths["conf/new.toml"]["source"]) == (False, "本文")
    assert (paths["lib/new.py"]["exists"], paths["lib/new.py"]["source"]) == (False, "要求仕様書")
    assert collect.issue_materials(7, "[組織](/orgs/example)", FILES, [], None)["files_found"] == 0


def test_links_to_files_in_new_directories_stay_candidates():
    """課題がディレクトリごと足すファイルは、置くディレクトリが追跡されていなくても、拡張子を持つリンク先なら新規の候補に残す。"""
    body = "[新しい保存先](newpkg/sub/mod.py) と [案内](newpkg/guide)。"
    text = REQ.replace("## 受け入れ条件", "[新設](../../tools/gen/run.sh)。\n\n## 受け入れ条件")
    paths = {f["path"]: f for f in collect.issue_materials(7, body, FILES, [], _doc(text))["files"]}
    assert (paths["newpkg/sub/mod.py"]["exists"], paths["newpkg/sub/mod.py"]["source"]) == (False, "本文")
    assert (paths["tools/gen/run.sh"]["exists"], paths["tools/gen/run.sh"]["source"]) == (False, "要求仕様書")
    assert "newpkg/guide" not in paths


def test_tracked_directories_are_found_without_rescanning_the_files():
    known = collect.tracked(["a/b/c.py", "d.py"])
    assert known.dirs == {"a", "a/b"}
    assert (collect.exists_in("a/b/", known), collect.exists_in("a/x", known), collect.exists_in("d.py", known)) == (True, False, True)


def test_tracked_names_skip_names_that_are_not_utf8():
    assert collect.tracked_names(b"a.py\0\xff\xfe.py\0docs/\xe8\xa8\xad.md\0") == ["a.py", "docs/設.md"]


def test_design_files_skip_links_that_leave_the_work_tree(tmp_path):
    root = tmp_path / "repo"
    (root / "issues").mkdir(parents=True)
    outside = tmp_path / "outside.md"
    outside.write_text(DESIGN, encoding="utf-8")
    (root / "issues" / "7").mkdir(parents=True, exist_ok=True)
    (root / "issues" / "7" / "design-外.md").symlink_to(outside)
    (root / "issues" / "7").mkdir(parents=True, exist_ok=True)
    (root / "issues" / "7/design.md").write_text(DESIGN, encoding="utf-8")
    names = ["issues/7/design-外.md", "issues/7/design.md"]
    assert collect.design_files(root, [7], names) == {7: [("issues/7/design.md", ["lib/extra.py", "src/app.py"])]}


def test_design_files_do_not_follow_a_linked_parent_directory(tmp_path):
    """途中のディレクトリがリンクなら、worktree の外の文書を読まない（確かめた後に名前を差し替えられた場合と同じ）。"""
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "7").mkdir()
    (outside / "7" / "design.md").write_text(DESIGN, encoding="utf-8")
    (root / "issues").symlink_to(outside)
    assert collect.design_files(root, [7], ["issues/7/design.md"]) == {7: []}


def test_design_files_are_not_read_from_a_directory_others_can_replace(tmp_path):
    """`issues/` をほかの利用者が書き換えられれば、設計文書を差し替えられうるので読まない。"""
    (tmp_path / "issues").mkdir()
    (tmp_path / "issues" / "7").mkdir(parents=True, exist_ok=True)
    (tmp_path / "issues" / "7/design.md").write_text(DESIGN, encoding="utf-8")
    (tmp_path / "issues").chmod(0o777)
    try:
        assert collect.design_files(tmp_path, [7], FILES) == {7: []}
    finally:
        (tmp_path / "issues").chmod(0o755)


def test_design_files_check_the_folder_once_for_many_issues(tmp_path, monkeypatch):
    """複数の課題をまとめて集めても、設計文書の保存先 `issues/` を開いて確かめるのは 1 回だけで、あとは設計書のある Issue のディレクトリごとに 1 回ずつである。"""
    (tmp_path / "issues").mkdir()
    (tmp_path / "issues" / "7").mkdir(parents=True, exist_ok=True)
    (tmp_path / "issues" / "7/design.md").write_text(DESIGN, encoding="utf-8")
    (tmp_path / "issues" / "8").mkdir(parents=True, exist_ok=True)
    (tmp_path / "issues" / "8/design.md").write_text(DESIGN.replace("#7", "#8"), encoding="utf-8")
    calls: list[object] = []
    real = collect.worker_paths.check_unshared
    monkeypatch.setattr(collect.worker_paths, "check_unshared", lambda wd: (calls.append(wd), real(wd))[1])
    got = collect.design_files(tmp_path, [7, 8], [*FILES, "issues/8/design.md"])
    assert [rel for rel, _ in got[7]] == ["issues/7/design.md"]
    assert [rel for rel, _ in got[8]] == ["issues/8/design.md"]
    # `issues/` は 1 回で、あとは設計書のある Issue のディレクトリごとに 1 回ずつ
    assert [wd.path.name for wd in calls] == ["issues", "7", "8"]


def test_a_design_shared_by_many_issues_is_opened_and_checked_once(tmp_path, monkeypatch):
    """まとめた設計 `issues/7-8/design.md` を 2 件の Issue で共有しても、Issue のディレクトリを開いて確かめるのは 1 回である（PR 5371 の r1-5）。"""
    (tmp_path / "issues" / "7-8").mkdir(parents=True)
    (tmp_path / "issues" / "7-8/design.md").write_text(DESIGN, encoding="utf-8")
    calls: list[object] = []
    real = collect.worker_paths.check_unshared
    monkeypatch.setattr(collect.worker_paths, "check_unshared", lambda wd: (calls.append(wd), real(wd))[1])
    got = collect.design_files(tmp_path, [7, 8], ["issues/7-8/design.md"])
    assert [rel for rel, _ in got[7]] == [rel for rel, _ in got[8]] == ["issues/7-8/design.md"]
    assert [wd.path.name for wd in calls] == ["issues", "7-8"]


def test_design_files_are_read_with_search_permission_only(tmp_path):
    """一覧を読めず検索だけできる `issues/` の下の設計文書も読む。"""
    (tmp_path / "issues").mkdir()
    (tmp_path / "issues" / "7").mkdir(parents=True, exist_ok=True)
    (tmp_path / "issues" / "7/design.md").write_text(DESIGN, encoding="utf-8")
    (tmp_path / "issues").chmod(0o311)
    try:
        assert collect.design_files(tmp_path, [7], FILES) == {7: [("issues/7/design.md", ["lib/extra.py", "src/app.py"])]}
    finally:
        (tmp_path / "issues").chmod(0o755)


def test_without_requirements_kind_and_interface_are_not_stated():
    """要求仕様書が無ければ、本文に種類と影響があっても `記載なし` で、候補は本文から拾う。"""
    got = collect.issue_materials(7, BODY, FILES, [], None)
    assert got["kind"] == "記載なし"
    assert got["public_interface"] == {"value": "記載なし", "cell": ""}
    assert {f["path"] for f in got["files"]} == {"src/app.py", "conf/app.toml", "src/new_mod.py"}


def test_requirements_without_the_kind_section_reads_null():
    got = collect.issue_materials(7, "", [], [], _doc(REQ.replace("## 種類\n\n機能追加\n\n", "")))
    assert got["kind"] is None
    assert got["public_interface"]["value"] == "変わる"


def test_empty_body_has_no_candidates():
    got = collect.issue_materials(1, "", [], [], None)
    assert got == {"number": 1, "kind": "記載なし", "public_interface": {"value": "記載なし", "cell": ""}, "files": [], "files_found": 0}


def test_draft_leaves_row_mode_condition_empty(tmp_path):
    items = [collect.issue_materials(7, BODY, FILES, [], None)]
    out = tmp_path / "j" / "judgments.json"
    collect.write_draft(out, collect.draft(items))
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["issues"][0]["row"] is None and data["issues"][0]["mode"] is None and data["issues"][0]["condition"] == ""
    assert data["issues"][0]["files"] == ["src/app.py", "conf/app.toml"]


def test_gather_puts_unreadable_issues_in_gaps(tmp_path):
    def body_of(n: int) -> str:
        if n == 2:
            raise ValueError("無い番号")
        return BODY

    found = collect.gather(tmp_path, [1, 2, 7], FILES, body_of, {7: _doc()})
    assert [(i["number"], i["kind"]) for i in found.items] == [(1, "記載なし"), (7, "機能追加")]
    assert found.gaps[0]["name"] == "#2"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """リモート追跡ブランチと設定を持ち、作業場所に #7 の要求仕様書を置いた浅い clone と同じ形のリポジトリ（HEAD は起点と同じ）。

    設定は worktree の根から読むことを確かめる。
    """
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    git_sandbox.sh(root, "remote", "add", "origin", "https://github.com/o/r.git")
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-qm", "root")
    git_sandbox.sh(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    (root / "issues").mkdir()
    (root / "issues" / "7").mkdir(parents=True, exist_ok=True)
    (root / "issues" / "7/requirements.md").write_text(REQ, encoding="utf-8")
    # 浅い clone を示すファイル（`git rev-parse --is-shallow-repository` が true を返す）。git を起動せずに置く
    (root / ".git" / "shallow").write_text((root / ".git" / "refs" / "heads" / "main").read_text(encoding="utf-8"), encoding="utf-8")

    def load(at: Path) -> _Strategy:
        assert at.resolve() == root.resolve()
        return _Strategy()

    monkeypatch.setattr(cli.branch_strategy, "load", load)
    monkeypatch.setattr(cli, "_body_reader", lambda name: lambda n: BODY if name == "o/r" else pytest.fail(name))
    return root


class _Strategy:
    @staticmethod
    def pr_target(kind: str) -> str:
        assert kind == "sprint"
        return "main"


def test_main_reads_the_requirements_and_writes_the_draft(repo, tmp_path, capsys, last_result):
    """worktree の中のディレクトリから打っても根から読み、要求仕様書の無い #8 は浅い履歴でも起点と HEAD が同じなら止まらない。"""
    out = tmp_path / "draft.json"
    assert cli.main(["--issue", "7", "8", "--root", str(repo / "src"), "--out", str(out)]) == 0
    got = last_result(capsys.readouterr().out)
    assert got["metrics"] == {"issues": 2, "gaps": 0, "out": str(out)}
    # #7 は要求仕様書から、要求仕様書の無い #8 は `記載なし`（本文の種類と影響は使わない）
    assert [(i["number"], i["kind"], i["public_interface"]["value"]) for i in got["items"]] == [
        (7, "機能追加", "変わる"),
        (8, "記載なし", "記載なし"),
    ]
    assert out.is_file()


def test_main_stops_when_the_requirements_lack_the_origin_url(repo, capsys, last_result):
    (repo / "issues" / "7").mkdir(parents=True, exist_ok=True)
    (repo / "issues" / "7/requirements.md").write_text(REQ.replace("元の Issue: https://github.com/o/r/issues/7\n", ""), encoding="utf-8")
    assert cli.main(["--issue", "7", "--root", str(repo)]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "check_failed"


class _FakeGit:
    """git を起動しない `Git` の代わり。根・追跡されたファイル・リモートを決まった値で返す。"""

    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd

    def toplevel(self) -> Path:
        return self.cwd

    def run_bytes(self, *args: str) -> bytes:
        assert args == ("ls-files", "-z")
        return b"src/app.py\0"

    def main_and_remote(self) -> tuple[Path, str]:
        return self.cwd, "origin"

    def remote_repo(self, remote: str) -> str:
        return "o/r"


def test_main_stops_without_the_base_branch(tmp_path, monkeypatch, capsys, last_result):
    def missing(_root):
        raise cli.branch_strategy.StrategyError("設定が無い")

    monkeypatch.setattr(cli.git, "Git", _FakeGit)
    monkeypatch.setattr(cli.branch_strategy, "load", missing)
    assert cli.main(["--issue", "7", "--root", str(tmp_path)]) == 3
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "precondition"


def test_main_reports_gaps_as_incomplete(tmp_path, monkeypatch, capsys, last_result):
    def reader(_name):
        def body_of(n: int) -> str:
            raise ValueError("届かない")

        return body_of

    monkeypatch.setattr(cli.git, "Git", _FakeGit)
    monkeypatch.setattr(cli.branch_strategy, "load", lambda _root: _Strategy())
    monkeypatch.setattr(cli.requirements_docs, "lookup", lambda numbers, **_place: rd.Lookup({}, tuple(numbers)))
    monkeypatch.setattr(cli, "_body_reader", reader)
    (tmp_path / ".git").mkdir()  # 管理先の判定に git を起動させない
    assert cli.main(["--issue", "7", "--root", str(tmp_path)]) == 6
    got = last_result(capsys.readouterr().out)
    assert got["cause"]["kind"] == "incomplete"
    assert got["gaps"][0]["name"] == "#7"


def test_main_reads_the_ticket_when_the_tracker_is_redmine(tmp_path, monkeypatch, capsys, last_result):
    w = joined(tmp_path, monkeypatch)
    w.fake.add(7, description="## 影響範囲\n\nsrc/a.py を直す")
    monkeypatch.setattr(cli.git, "Git", _FakeGit)
    monkeypatch.setattr(cli.branch_strategy, "load", lambda _root: _Strategy())
    monkeypatch.setattr(cli.requirements_docs, "lookup", lambda numbers, **_place: rd.Lookup({}, tuple(numbers)))
    monkeypatch.setattr(cli, "_body_reader", lambda _name: pytest.fail("GitHub の Issue を読んだ"))
    assert cli.main(["--issue", "7", "--root", str(w.main)]) == 0
    assert last_result(capsys.readouterr().out)["items"][0]["number"] == 7 and w.fake.count("GET", "/issues/7.json") == 1
    # 無いチケットは読めなかった Issue になる
    assert cli.main(["--issue", "9", "--root", str(w.main)]) == 6
    assert last_result(capsys.readouterr().out)["gaps"][0]["name"] == "#9"


def test_main_outside_git_is_a_precondition(tmp_path, capsys, last_result):
    assert cli.main(["--issue", "7", "--root", str(tmp_path)]) == 3
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "precondition"


def test_issue_is_required():
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2


def _impact(*rows: str, after: str = "") -> str:
    table = "| 項目 | 内容 |\n| --- | --- |\n" + "".join(f"{r}\n" for r in rows)
    return f"# 題\n\n## 影響\n\n{table}{after}"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (_impact("| 公開インタフェース | 変わる（引数を足す） |"), {"value": "変わる", "cell": "変わる（引数を足す）"}),
        (_impact("| 公開インタフェース | 変わらない（内部だけ） |"), {"value": "変わらない", "cell": "変わらない（内部だけ）"}),
        (_impact("| 公開インタフェース | 未定 |"), {"value": "記載なし", "cell": "未定"}),
        (_impact("| ほか | 変わる |"), {"value": "記載なし", "cell": ""}),
        (_impact("|  公開インタフェース  |  変わる  |", "| 公開インタフェース | 変わらない |"), {"value": "変わる", "cell": "変わる"}),
        # 「影響」のセクションが無ければ、ほかの表に行があっても読まない
        ("# 題\n\n## 背景\n\n| 項目 | 内容 |\n| --- | --- |\n| 公開インタフェース | 変わる |\n", {"value": "記載なし", "cell": ""}),
        # 下の水準の見出しはセクションに含み、同じ水準の次の見出しから後は含まない
        ("## 影響\n\n### 内訳\n\n| a | b |\n| --- | --- |\n| 公開インタフェース | 変わる |\n", {"value": "変わる", "cell": "変わる"}),
        ("## 影響\n\nなし\n\n## 次\n\n| a | b |\n| --- | --- |\n| 公開インタフェース | 変わる |\n", {"value": "記載なし", "cell": ""}),
        # セクションの中の 2 つ目の表も読む。コードの囲みの中の表は読まない
        (
            "## 影響\n\n```\n| 公開インタフェース | 変わる |\n```\n\n| a | b |\n| --- | --- |\n| x | y |\n\n"
            "| a | b |\n| --- | --- |\n| 公開インタフェース | 変わらない |\n",
            {"value": "変わらない", "cell": "変わらない"},
        ),
        ("", {"value": "記載なし", "cell": ""}),
    ],
)
def test_public_interface_reads_the_impact_table(body, expected):
    """現状固定（I-026）: 「影響」のセクションの表の `公開インタフェース` の行の読み方。"""
    assert collect.public_interface(collect.parse(body)) == expected


def test_design_files_drop_the_names_and_read_multi_issue_documents(tmp_path):
    """触るファイルの値は `::` より前だけをパスにし、番号を複数持つ名前の設計書も読む（#2037）。"""
    (tmp_path / "issues").mkdir()
    text = DESIGN.replace("`lib/extra.py`、`src/app.py`", "`src/app.py::run`、`src/app.py::C.m`、`lib/extra.py`")
    (tmp_path / "issues" / "7-8").mkdir(parents=True, exist_ok=True)
    (tmp_path / "issues" / "7-8/design.md").write_text(text, encoding="utf-8")
    names = ["issues/7-8/design.md"]
    assert collect.design_files(tmp_path, [7, 8], names) == {
        7: [("issues/7-8/design.md", ["src/app.py", "lib/extra.py"])],
        8: [("issues/7-8/design.md", ["other.py"])],
    }
