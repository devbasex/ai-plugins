"""`ndf loop acceptance show --release`（`ndf.domains.loop.acceptance_release`。#4735 の詳細設計の「確認の記録」）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest

from ndf.adapters.github import Authored, GitHubError
from ndf.contracts import result
from ndf.core import places
from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import Doc, parse_doc
from ndf.domains.loop import acceptance_decide as acc
from ndf.domains.release import acceptance_prune as prune_tables
from ndf.domains.loop import acceptance_release
from ndf.domains.loop import cli as loop_cli
from ndf.domains.records import requirements_cmd
from ndf.domains.release import acceptance_record
from ndf.domains.release import acceptance_record_decide as ard

RUN, OTHER_RUN = "5d1c9e0a44b7", "0123456789ab"
VERSION = "1.2.4"


def _doc(issue: int, *criteria: str) -> Doc:
    text = f"元の Issue: https://github.com/o/r/issues/{issue}\n\n## 受け入れ条件\n\n" + "".join(f"- [ ] {c}\n" for c in criteria)
    return parse_doc(f"issues/{issue}/requirements.md", text.encode(), source="release", commit="c" * 40, repo="o/r")


DOCS = {7: _doc(7, "甲", "乙"), 8: _doc(8, "丙")}


def _table(doc: Doc, *rows: tuple[str, str, str]) -> dict[str, Any]:
    return {"requirements": doc.path, "rows": [{"criterion": c, "kind": k, "means": m} for c, k, m in rows]}


def _map(*more: ard.RunEntry) -> ard.AcceptanceMap:
    d7, d8 = DOCS[7].criteria, DOCS[8].criteria
    runs = (
        ard.RunEntry(
            21,
            "h" * 40,
            "b" * 40,
            "2026-11-01T00:00:00Z",
            (7, 8),
            OTHER_RUN,
            "standard",
            (_table(DOCS[7], (d7[0].digest, "マージ前", "古い")),),
        ),
        ard.RunEntry(
            22,
            "i" * 40,
            "b" * 40,
            "2026-11-02T00:00:00Z",
            (7,),
            RUN,
            "standard",
            (_table(DOCS[7], (d7[1].digest, "リリース後", ""), ("ffffffffffff", "マージ前", "直す前")),),
        ),
        ard.RunEntry(
            23, "j" * 40, "b" * 40, "2026-11-01T12:00:00Z", (8,), RUN, "standard", (_table(DOCS[8], (d8[0].digest, "マージ前", "test_c")),)
        ),
        ard.RunEntry(24, "k" * 40, "b" * 40, "2026-11-01T00:00:00Z", (9,), "", "legacy-refactor", ()),
        *more,
    )
    m = ard.AcceptanceMap("c" * 40, None, None, runs, {}, VERSION, None)
    return m._replace(targets=ard.first_targets(m))


class _Hub:
    repo = "o/r"

    def __init__(self, *maps: ard.AcceptanceMap) -> None:
        self.bodies = [ard.render_acceptance(maps[0], 30)] + [ard.render_acceptance(m, 30, "直した") for m in maps[1:]]

    def comments(self, number: int) -> list[Authored]:
        return [Authored("octocat", "OWNER", b) for b in self.bodies]

    def trusts(self, authored: Authored) -> bool:
        return True


@pytest.fixture
def show(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, last_result) -> Callable[..., dict]:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", "https://github.com/o/r.git"], check=True)
    asked: list[list[int]] = []

    def released(git, remote, m, numbers, repo):
        asked.append(list(numbers))
        return [DOCS[n] for n in numbers]

    monkeypatch.setattr(acceptance_record, "released_docs", released)
    state: dict[str, Any] = {"hub": _Hub(_map()), "asked": asked}
    monkeypatch.setattr(requirements_cmd, "hub_of", lambda repo: state["hub"])

    def run(*issues: int, targets: ard.AcceptanceMap | None = None) -> dict:
        saved = tmp_path / "records.json"
        rows = ard.target_rows(None, targets or _map())
        saved.write_text(json.dumps({"outputs": {"acceptance_targets": rows}}), encoding="utf-8")
        argv = [x for n in issues for x in ("--issue", str(n))]
        argv += ["--release", "30", "--version", VERSION, "--records", str(saved)]
        loop_cli.main(["--cwd", str(tmp_path), "acceptance", "show", *argv])
        got = last_result(capsys.readouterr().out)
        assert result.errors(got) == []
        return got

    run.state = state  # type: ignore[attr-defined]
    return run


def test_show_release_returns_each_issue_the_rows_of_its_latest_run(show) -> None:
    got = show(7, 8, 9)
    assert got["status"] == "ok"
    by = {i["issue"]: i for i in got["items"]}
    # #7 は最も新しくマージした #22 の行だけ。条件の文が変わった行は数えない。#8 は #23
    assert (by[7]["pr"], by[7]["run"], [(c["number"], c["kind"]) for c in by[7]["checks"]]) == (22, RUN, [(2, "リリース後")])
    assert [s["digest"] for s in by[7]["skipped"]] == ["ffffffffffff"]
    assert (by[8]["pr"], [c["means"] for c in by[8]["checks"]]) == (23, ["test_c"])
    assert by[7]["body"] == DOCS[7].body and by[7]["source"] == "release"
    # すべての実行が legacy-refactor の #9 だけが「要求仕様書なし」で、要求仕様書を読まない
    assert by[9]["kind"] == "requirements" and "checks" not in by[9]
    assert show.state["asked"] == [[7, 8]]


def test_show_release_stops_when_records_is_older_than_a_correction(show) -> None:
    before = _map()
    fixed = before._replace(targets={**before.targets, 7: "999999999999"})
    show.state["hub"] = _Hub(before, fixed)
    got = show(8, targets=before)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "precondition" and "records" in got["cause"]["detail"]
    # 訂正で Issue が足されただけでも止まる（--issue に渡していない Issue でも）
    added = before._replace(targets={**before.targets, 10: "aaaaaaaaaaaa"})
    show.state["hub"] = _Hub(before, added)
    assert show(8, targets=before)["cause"]["kind"] == "precondition"
    assert show(8, targets=added)["status"] == "ok"


def test_show_release_without_a_chosen_run_returns_no_rows(show) -> None:
    m = _map(ard.RunEntry(25, "l" * 40, "b" * 40, "2026-11-03T00:00:00Z", (8,), "", "", ()))
    show.state["hub"] = _Hub(m)
    (item,) = show(8, targets=m)["items"]
    assert (item["pr"], item["run"], item["checks"]) == (25, "", [])


# --- `ndf loop acceptance prune`（#4735 の Task 16。設計（分割）の「閉じるときの表の整理」） ---

STRAY = "abcdefabcdef"


def _issue_table(run: str, doc: Doc, *rows: tuple[str, str, str]) -> str:
    table = inputs.RunTable(run, doc.path, tuple(inputs.TableRow(k, m, c, i + 1) for i, (c, k, m) in enumerate(rows)))
    return acc.table_text(table)


def _body(*tables: str) -> str:
    return "報告の本文\n\n## 受け入れ条件の確認\n\n" + "\n\n".join(tables) + "\n\n## 進行\n\n- [x] 実装\n"


# #7 の実行 RUN の表は対応の記録のコピー（#22）と同じ行の集合（番号と順は違う）。実行 STRAY の表は記録に無い
COPIED = _issue_table(RUN, DOCS[7], ("ffffffffffff", "マージ前", "直す前"), (DOCS[7].criteria[1].digest, "リリース後", ""))
STRAY_TABLE = _issue_table(STRAY, DOCS[7], (DOCS[7].criteria[0].digest, "マージ前", "test_a"))


class _PruneHub(_Hub):
    """本文の読み書きとコメントの投稿を数える GitHub。`on_comments` はコメントを読んだ直後に本文を変える（画面からの編集）。"""

    def __init__(self, *maps: ard.AcceptanceMap) -> None:
        super().__init__(*maps)
        self.issue_bodies: dict[int, str] = {}
        self.issue_comments: dict[int, list[Authored]] = {}
        self.calls: list[tuple[str, int]] = []
        self.on_comments: Callable[[], None] = lambda: None
        self.fail_writes = 0

    def comments(self, number: int) -> list[Authored]:
        if number == 30:
            return super().comments(number)
        self.calls.append(("comments", number))
        got = list(self.issue_comments.get(number, []))
        self.on_comments()
        return got

    def trusts(self, authored: Authored) -> bool:
        return authored.author == "octocat"

    def issue_body(self, number: int) -> Authored:
        self.calls.append(("read", number))
        return Authored("octocat", "OWNER", self.issue_bodies[number])

    def visibilities(self, repos: Any) -> dict[str, str]:
        return {r: "PRIVATE" for r in repos}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        number = int(path.split("/")[5])
        if method == "PATCH":
            self.calls.append(("write", number))
            if self.fail_writes:
                self.fail_writes -= 1
                raise GitHubError("一時的な失敗")
            self.issue_bodies[number] = payload["body"]
            return {}
        if method == "POST" and path.endswith("/comments"):
            self.calls.append(("post", number))
            self.issue_comments.setdefault(number, []).append(Authored("octocat", "OWNER", payload["body"], f"https://c/{number}"))
            return {"html_url": f"https://c/{number}", "id": 1}
        return {"visibility": "private", "private": True}


class _FakeGit:
    """git を起動しない `git.Git` の代わり。作業場所の根・共通ディレクトリは渡した場所、リポジトリは o/r。"""

    def __init__(self, cwd: Any) -> None:
        self.cwd = Path(cwd)

    def toplevel(self) -> Path:
        return self.cwd

    def common_dir(self) -> Path:
        return self.cwd / ".git"

    def remote(self) -> str:
        return "origin"

    def remote_repo(self, remote: str | None = None) -> str:
        return "o/r"


@pytest.fixture
def prune(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, last_result) -> Callable[..., dict]:
    monkeypatch.setattr(acceptance_release.git, "Git", _FakeGit)
    (tmp_path / ".git").mkdir()
    # 本文のロックの保存先は `places` が git で求める。git を起動しない代わりを使うので、保存先も差し替える
    monkeypatch.setattr(places, "prepare_locks", lambda cwd: Path(cwd) / "locks")
    hub = _PruneHub(_map())
    monkeypatch.setattr(requirements_cmd, "hub_of", lambda repo: hub)

    def run(*argv: str) -> dict:
        loop_cli.main(["--cwd", str(tmp_path), "acceptance", "prune", *argv])
        got = last_result(capsys.readouterr().out)
        assert result.errors(got) == []
        return got

    run.hub = hub  # type: ignore[attr-defined]
    return run


RELEASE_ARGS = ("--release", "30", "--version", VERSION)


def test_prune_removes_a_copied_table_with_one_read_and_one_write(prune) -> None:
    prune.hub.issue_bodies[7] = _body(COPIED)
    got = prune("--issue", "7", *RELEASE_ARGS)
    assert got["status"] == "ok" and got["items"][0]["removed"] == [{"run": RUN, "path": DOCS[7].path}]
    assert "受け入れ条件の確認" in prune.hub.issue_bodies[7] and "### 実行" not in prune.hub.issue_bodies[7]
    assert "- [x] 実装" in prune.hub.issue_bodies[7]
    assert prune.hub.calls == [("read", 7), ("write", 7)]


def test_prune_saves_a_table_without_a_copy_then_removes_both_in_one_write(prune) -> None:
    prune.hub.issue_bodies[7] = _body(COPIED, STRAY_TABLE)
    got = prune("--issue", "7", *RELEASE_ARGS)
    (item,) = got["items"]
    assert [(s["run"], s["url"]) for s in item["saved"]] == [(STRAY, "https://c/7")] and item["left"] == []
    (comment,) = prune.hub.issue_comments[7]
    assert (
        comment.body.startswith(f"<!-- ndf:acceptance-table {prune_tables.table_digest(STRAY_TABLE)} -->") and STRAY_TABLE in comment.body
    )
    assert "### 実行" not in prune.hub.issue_bodies[7]
    assert prune.hub.calls == [("read", 7), ("comments", 7), ("post", 7), ("read", 7), ("write", 7)]
    # 打ち直しは表が無いので、本文の読み 1 回で終わる
    prune.hub.calls.clear()
    assert prune("--issue", "7", *RELEASE_ARGS)["items"][0]["removed"] == []
    assert prune.hub.calls == [("read", 7)]


def test_prune_without_a_release_saves_every_table_and_skips_a_trusted_saved_copy(prune) -> None:
    prune.hub.issue_bodies[7] = _body(COPIED)
    # 前の回で投稿に成功して本文の更新に失敗した（信用する書き手の同じ識別子と表がある）なら、投稿を省く
    saved = f"<!-- ndf:acceptance-table {prune_tables.table_digest(COPIED)} -->\n\n{COPIED}\n"
    prune.hub.issue_comments[7] = [Authored("stranger", "NONE", saved), Authored("octocat", "OWNER", saved, "https://c/old")]
    got = prune("--issue", "7", "--no-release")
    assert got["items"][0]["saved"] == [{"run": RUN, "path": DOCS[7].path, "url": "https://c/old"}]
    assert ("post", 7) not in prune.hub.calls and "### 実行" not in prune.hub.issue_bodies[7]
    # 信用しない書き手の同じ識別子では省かない
    prune.hub.issue_bodies[8] = _body(COPIED)
    prune.hub.issue_comments[8] = [Authored("stranger", "NONE", saved)]
    prune("--issue", "8", "--no-release")
    assert ("post", 8) in prune.hub.calls


def test_prune_keeps_a_table_edited_while_saving(prune) -> None:
    prune.hub.issue_bodies[7] = _body(STRAY_TABLE)
    edited = STRAY_TABLE.replace("test_a", "test_z")

    def edit() -> None:
        prune.hub.issue_bodies[7] = _body(edited)

    prune.hub.on_comments = edit
    (item,) = prune("--issue", "7", *RELEASE_ARGS)["items"]
    assert item["left"] == [{"run": STRAY, "path": DOCS[7].path}] and edited in prune.hub.issue_bodies[7]


def test_prune_changes_nothing_without_a_readable_record_or_a_choice(prune) -> None:
    prune.hub.issue_bodies[7] = _body(COPIED)
    got = prune("--issue", "7", "--release", "30", "--version", "9.9.9")
    assert got["cause"]["kind"] == "precondition" and prune.hub.calls == []
    # --release も --no-release も無ければ引数の誤りで、何も読まず何も変えない
    with pytest.raises(SystemExit):
        prune("--issue", "7")
    assert prune.hub.calls == [] and prune.hub.issue_bodies[7] == _body(COPIED)


def test_prune_resumes_from_the_body_update_after_a_failure_following_the_post(prune) -> None:
    prune.hub.issue_bodies[7] = _body(STRAY_TABLE)
    prune.hub.fail_writes = 1
    got = prune("--issue", "7", *RELEASE_ARGS)
    assert got["cause"]["kind"] == "incomplete" and got["gaps"][0]["name"] == "#7" and "### 実行" in prune.hub.issue_bodies[7]
    # 打ち直しは投稿を省いて本文の更新から続く
    assert prune("--issue", "7", *RELEASE_ARGS)["status"] == "ok"
    assert [c for c in prune.hub.calls if c[0] == "post"] == [("post", 7)] and "### 実行" not in prune.hub.issue_bodies[7]
