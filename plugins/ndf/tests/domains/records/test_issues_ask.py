"""人に聞く一覧の `propose` と、回答の `answer`（`ndf.domains.records.issues_ask`。#5300 の決定 5、詳細設計の issues_cmd）。"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf.adapters.github import GitHubError
from ndf.contracts import limits
from ndf.adapters import github_pulls
from ndf.contracts import result
from ndf.core import places
from ndf.domains.records import issues_ask, issues_decide
from ndf.progress import model, store
from ndf.progress.gate import finishing

C1, C2 = "1" * 40, "2" * 40
BLOB, OTHER_BLOB = "b" * 40, "c" * 40
SPEC = "docs/specifications/x.md"


class FakeHub:
    """`aliased` だけを持つ GitHub。中身を移した先のバージョンの照会（確定仕様の blob・最新のコミットの blob・履歴、Issue・PR の
    種類と本文）を返し、照会の回数とエイリアスの数を数える。`failing` なら値の無い失敗、`unreadable` の番号の Issue・PR と
    `no_compare` の確定仕様の履歴の比較は、読めた値と一緒に返る誤り（GraphQL の誤り。後続の照会を妨げない）にする。
    `during` は照会の途中で打つ処理（照会と回答が重なったときを作る）。"""

    def __init__(self, repo: str = "o/r") -> None:
        self.repo = repo
        self.blobs: dict[tuple[str, str], str] = {(C1, SPEC): BLOB}
        self.tip: dict[str, str] = {SPEC: BLOB}
        self.history = {C1}
        self.bodies: dict[int, str] = {}
        self.kinds: dict[int, str] = {}
        self.calls = 0
        self.aliases = 0
        self.failing = False
        self.unreadable: set[int] = set()
        self.no_compare = False
        self.during: Any = None

    def aliased(self, selections: dict[str, str]) -> dict[str, Any]:
        self.calls += 1
        self.aliases += len(selections)
        if self.during is not None:
            self.during()
        if self.failing:
            raise GitHubError("down")
        got: dict[str, Any] = {}
        paths: list[tuple[str, ...]] = []
        for i, (k, v) in enumerate(selections.items()):  # アダプターと同じく、i 番目の選択を別名 a<i> で送ったとする
            node = None if self._unreadable(v) else self._one(v)
            if self._unreadable(v):
                paths.append(("repository", github_pulls.alias(i), "issueOrPullRequest"))
            elif self.no_compare and "compare(" in v:
                node["compare"] = None
                paths.append(("repository", github_pulls.alias(i), "compare"))
            got[k] = node
        if paths:
            exc = GitHubError("一部を読めない")
            exc.partial = {"repository": {github_pulls.alias(i): got[k] for i, k in enumerate(selections)}}
            exc.paths = tuple(paths)
            raise exc
        return got

    def _unreadable(self, sel: str) -> bool:
        m = re.search(r"issueOrPullRequest\(number: (\d+)\)", sel)
        return m is not None and int(m.group(1)) in self.unreadable

    def _one(self, sel: str) -> Any:
        if m := re.search(r'file\(path: "(.*?)"\)', sel):
            tip = self.tip.get(m.group(1))
            head = re.search(r'compare\(headRef: "([0-9a-f]+)"\)', sel)
            at = re.search(r'object\(expression: "([0-9a-f]+):(.*?)"\)', sel)
            assert head is not None and at is not None, sel
            oid = self.blobs.get((at.group(1), at.group(2)))
            return {
                "target": {"file": {"oid": tip} if tip else None},
                "compare": {"status": "BEHIND" if head.group(1) in self.history else "DIVERGED"},
                "at": {"object": {"oid": oid} if oid else None},
            }
        if m := re.search(r"issueOrPullRequest\(number: (\d+)\)", sel):
            n = int(m.group(1))
            body = self.bodies.get(n)
            return {"kind": self.kinds.get(n, "Issue"), "body": body} if body is not None else None
        raise AssertionError(sel)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    path = tmp_path / "r"
    path.mkdir()
    git_sandbox.sh(path, "init", "-q", "-b", "main")
    git_sandbox.sh(path, "remote", "add", "origin", "https://github.com/o/r.git")
    (path / "README.md").write_text("x\n", encoding="utf-8")
    git_sandbox.sh(path, "add", "-A")
    git_sandbox.sh(path, "commit", "-qm", "root", identity=True)
    monkeypatch.chdir(path)
    monkeypatch.delenv("NDF_MACHINE_ID", raising=False)
    places.forget()
    yield path
    places.forget()


def _sprint(capsys: pytest.CaptureFixture[str], last_result: Any, name: str = "s1") -> str:
    assert finishing.main(["new", name, "--mode", "light", "--issues", "5300"]) == 0
    return last_result(capsys.readouterr().out)["metrics"]["machine_id"]


@pytest.fixture
def sprint(root: Path, capsys: pytest.CaptureFixture[str], last_result: Any) -> str:
    return _sprint(capsys, last_result)


@pytest.fixture
def st(root: Path, sprint: str) -> Iterator[store.Store]:
    state = places.prepare(places.STATE, root)
    with store.open_existing(store.default_url(state), state) as opened:
        yield opened


def _memo(root: Path, rel: str = "issues/7/memo.md", text: str = "memo\n") -> str:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")
    return rel


def _propose(
    st: store.Store, root: Path, hub: FakeHub, paths: list[str], dest: dict[str, str], ver: dict[str, str], **kw: Any
) -> dict[str, Any]:
    kw.setdefault("machine", None)
    kw.setdefault("machine_env", None)
    req = issues_ask.Proposal("cleanup", paths, dest, ver, kw["machine"], kw["machine_env"])
    got = issues_ask.propose_list(st, root, req, hub=lambda _repo: hub)  # type: ignore[arg-type,return-value]
    assert result.errors(got, result.code_for(got)) == []
    return got


def _cleanup(st: store.Store, root: Path, sprint: str, hub: FakeHub | None = None, rel: str | None = None) -> dict[str, Any]:
    rel = rel or _memo(root)
    return _propose(st, root, hub or FakeHub(), [rel], {rel: SPEC}, {rel: f"commit:{C1},blob:{BLOB}"}, machine=sprint)


def _lists(root: Path) -> list[Path]:
    folder = root / ".ndf" / "var" / "issues-lists"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def _answer(st: store.Store, root: Path, got: dict[str, Any], value: str = "approved", **kw: Any) -> dict[str, Any]:
    kw.setdefault("by", "u")
    kw.setdefault("via", "chat")
    kw.setdefault("answer_id", None)
    kw.setdefault("machine_env", None)
    reply = issues_ask.Reply(got["metrics"]["list"], kw.pop("sha", got["metrics"]["sha256"]), value, kw["by"], kw["via"], kw["answer_id"])
    out = issues_ask.answer(st, reply, machine_env=kw["machine_env"], main_dir=root)
    assert result.errors(out, result.code_for(out)) == []
    return out


def _events(st: store.Store, machine_id: str, kind: str) -> list[model.Event]:
    with store.transaction(st) as conn:
        return [e for e in store.read_events(conn, machine_id) if e.draft.kind == kind]


# --- propose ---------------------------------------------------------------------------------------


def test_propose_saves_the_cleanup_list_and_returns_its_id_and_file_digest(root: Path, st: store.Store, sprint: str) -> None:
    hub = FakeHub()
    got = _cleanup(st, root, sprint, hub)
    assert got["status"] == "ok" and (hub.calls, hub.aliases) == (1, 1)  # 確定仕様の行も 1 行 1 つのエイリアス
    [saved] = _lists(root)
    assert saved.stem == got["metrics"]["list"]
    assert got["metrics"]["sha256"] == hashlib.sha256(saved.read_bytes()).hexdigest()
    assert saved.stat().st_mode & 0o777 == 0o600
    listed = json.loads(saved.read_text(encoding="utf-8"))
    assert (listed["repo"], listed["machine_id"], listed["root"]) == ("o/r", sprint, str(root))
    [row] = listed["rows"]
    assert (row["path"], row["condition"], row["destination"]) == ("issues/7/memo.md", "closed_with_destination", SPEC)
    assert row["destination_version"] == {"commit": C1, "blob": BLOB}
    assert row["sha256"] == hashlib.sha256(b"memo\n").hexdigest()
    [item] = got["items"]
    assert (item["path"], item["destination"], item["condition"]) == ("issues/7/memo.md", SPEC, "closed_with_destination")


def test_propose_records_the_version_the_ai_read_even_after_unrelated_commits_on_the_default_branch(
    root: Path, st: store.Store, sprint: str
) -> None:
    hub = FakeHub()
    hub.history = {C1, C2}  # 最新のコミットは C1 より進んだが、確定仕様のパスの blob は同じ
    got = _cleanup(st, root, sprint, hub)
    assert got["status"] == "ok"
    listed = json.loads(_lists(root)[0].read_text(encoding="utf-8"))
    assert listed["rows"][0]["destination_version"] == {"commit": C1, "blob": BLOB}


@pytest.mark.parametrize(
    "arrange",
    [
        lambda h: h.tip.update({SPEC: OTHER_BLOB}),  # AI が確かめた後に確定仕様が編集された
        lambda h: h.history.clear(),  # 渡したコミットが既定のブランチの履歴に無い
        lambda h: h.blobs.clear(),  # そのコミットにパスが無い
    ],
)
def test_propose_does_not_save_when_the_given_version_does_not_match_now(root: Path, st: store.Store, sprint: str, arrange: Any) -> None:
    hub = FakeHub()
    arrange(hub)
    got = _cleanup(st, root, sprint, hub)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "invalid")
    assert _lists(root) == []


def test_propose_does_not_save_when_a_row_lacks_a_destination_or_its_version(root: Path, st: store.Store, sprint: str) -> None:
    a, b = _memo(root), _memo(root, "issues/8/memo.md")
    no_dest = _propose(st, root, FakeHub(), [a, b], {a: SPEC}, {a: f"commit:{C1},blob:{BLOB}"}, machine=sprint)
    assert (no_dest["status"], no_dest["cause"]["kind"]) == ("stopped", "invalid")
    no_ver = _propose(st, root, FakeHub(), [a], {a: SPEC}, {}, machine=sprint)
    assert (no_ver["status"], no_ver["cause"]["kind"]) == ("stopped", "invalid")
    bad = _propose(st, root, FakeHub(), [a], {a: SPEC}, {a: f"blob:{BLOB},commit:{C1}"}, machine=sprint)
    assert (bad["status"], bad["cause"]["kind"]) == ("stopped", "invalid")
    assert _lists(root) == []


def test_propose_checks_an_issue_destination_by_the_body_digest_and_refuses_another_repository(
    root: Path, st: store.Store, sprint: str
) -> None:
    rel = _memo(root)
    hub = FakeHub()
    hub.bodies[9] = "本文"
    url = "https://github.com/o/r/issues/9"
    digest = hashlib.sha256("本文".encode()).hexdigest()
    ok = _propose(st, root, hub, [rel], {rel: url}, {rel: f"body-sha256:{digest}"}, machine=sprint)
    assert ok["status"] == "ok"
    stale = _propose(st, root, hub, [rel], {rel: url}, {rel: f"body-sha256:{'0' * 64}"}, machine=sprint)
    assert stale["cause"]["kind"] == "invalid"
    other = "https://github.com/x/y/pull/9"
    elsewhere = _propose(st, root, hub, [rel], {rel: other}, {rel: f"body-sha256:{digest}"}, machine=sprint)
    assert elsewhere["cause"]["kind"] == "invalid"
    assert len(_lists(root)) == 1


def test_propose_refuses_a_url_whose_kind_differs_from_github(root: Path, st: store.Store, sprint: str) -> None:
    rel = _memo(root)
    hub = FakeHub()
    hub.bodies[9], hub.kinds[9] = "本文", "Issue"
    digest = hashlib.sha256("本文".encode()).hexdigest()
    got = _propose(st, root, hub, [rel], {rel: "https://github.com/o/r/pull/9"}, {rel: f"body-sha256:{digest}"}, machine=sprint)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "invalid")
    assert _lists(root) == []


@pytest.mark.parametrize("given", ["./issues/7/memo.md", "issues//7/memo.md", "issues/7/memo.md/"])
def test_propose_refuses_a_path_that_is_not_normalized(root: Path, st: store.Store, sprint: str, given: str) -> None:
    _memo(root)
    got = _propose(st, root, FakeHub(), [given], {given: SPEC}, {given: f"commit:{C1},blob:{BLOB}"}, machine=sprint)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "invalid")
    assert _lists(root) == []


def test_propose_does_not_read_a_file_through_a_linked_parent_directory(root: Path, st: store.Store, sprint: str, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _memo(outside, "7/memo.md")
    (root / "issues").mkdir()
    (root / "issues" / "linked").symlink_to(outside)
    rel = "issues/linked/7/memo.md"
    got = _propose(st, root, FakeHub(), [rel], {rel: SPEC}, {rel: f"commit:{C1},blob:{BLOB}"}, machine=sprint)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "invalid")


def test_propose_resent_checks_the_version_again_and_returns_the_saved_rows(root: Path, st: store.Store, sprint: str) -> None:
    hub = FakeHub()
    first = _cleanup(st, root, sprint, hub)
    again = _cleanup(st, root, sprint, hub)
    assert again["metrics"] == first["metrics"] and again["items"] == first["items"] and "target" in again["items"][0]
    hub.tip[SPEC] = OTHER_BLOB  # 移した先が編集された後の再実行には、前の一覧を返さない
    stale = _cleanup(st, root, sprint, hub)
    assert (stale["status"], stale["cause"]["kind"]) == ("stopped", "invalid")


def test_propose_resent_returns_the_saved_list_with_a_warning_when_github_is_down(root: Path, st: store.Store, sprint: str) -> None:
    hub = FakeHub()
    first = _cleanup(st, root, sprint, hub)
    hub.failing = True
    again = _cleanup(st, root, sprint, hub)
    assert again["status"] == "ok" and again["metrics"] == first["metrics"] and again["warnings"]
    _answer(st, root, first)
    after = _cleanup(st, root, sprint, hub)  # 新しく保存する一覧は、照らせなければ保存しない
    assert after["status"] == "stopped" and len(_lists(root)) == 1


def test_propose_resent_refuses_when_a_read_row_changed_even_if_another_row_was_unread(root: Path, st: store.Store, sprint: str) -> None:
    a, b = _memo(root), _memo(root, "issues/8/memo.md")
    hub = FakeHub()
    hub.bodies[9] = "本文"
    url = "https://github.com/o/r/issues/9"
    args = ([a, b], {a: SPEC, b: url}, {a: f"commit:{C1},blob:{BLOB}", b: f"body-sha256:{hashlib.sha256('本文'.encode()).hexdigest()}"})
    first = _propose(st, root, hub, *args, machine=sprint)
    assert first["status"] == "ok"
    hub.unreadable = {9}  # Issue は読めず、確定仕様は読めて変わっている
    hub.tip[SPEC] = OTHER_BLOB
    mixed = _propose(st, root, hub, *args, machine=sprint)
    assert (mixed["status"], mixed["cause"]["kind"]) == ("stopped", "invalid")
    hub.tip[SPEC] = BLOB  # 読めた行が合っていれば、読めなかった行だけを警告にして前の一覧を返す
    again = _propose(st, root, hub, *args, machine=sprint)
    assert again["metrics"] == first["metrics"] and len(again["warnings"]) == 1 and "issues/8/memo.md" in again["warnings"][0]


def test_propose_resent_refuses_a_changed_blob_even_if_the_history_comparison_failed(root: Path, st: store.Store, sprint: str) -> None:
    hub = FakeHub()
    first = _cleanup(st, root, sprint, hub)
    assert first["status"] == "ok"
    hub.no_compare = True  # 履歴の比較だけが読めない
    unread = _cleanup(st, root, sprint, hub)
    assert unread["metrics"] == first["metrics"] and unread["warnings"]
    hub.tip[SPEC] = OTHER_BLOB  # 同じ応答で最新のコミットの blob が違うと分かる
    changed = _cleanup(st, root, sprint, hub)
    assert (changed["status"], changed["cause"]["kind"]) == ("stopped", "invalid")


def test_propose_stops_asking_github_once_the_result_cannot_change(
    root: Path, st: store.Store, sprint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = limits.value
    monkeypatch.setattr(limits, "value", lambda name, key: 1 if name == "github.graphql-batch" else real(name, key))
    a, b = _memo(root), _memo(root, "issues/8/memo.md")
    hub = FakeHub()
    hub.bodies[9] = "本文"
    digest = hashlib.sha256("本文".encode()).hexdigest()
    args = ([a, b], {a: "https://github.com/o/r/issues/9", b: SPEC}, {a: f"body-sha256:{digest}", b: f"commit:{C1},blob:{BLOB}"})
    first = _propose(st, root, hub, *args, machine=sprint)
    assert first["status"] == "ok" and hub.calls == 2  # 1 件ずつ 2 回
    hub.unreadable, hub.calls = {9}, 0
    resent = _propose(st, root, hub, *args, machine=sprint)  # 再実行は、残りの照会で違いが見つかりうるので続ける
    assert resent["metrics"] == first["metrics"] and hub.calls == 2
    _answer(st, root, first)
    hub.calls = 0
    fresh = _propose(st, root, hub, *args, machine=sprint)  # 新しい一覧は保存できないと決まった時点で止める
    assert (fresh["status"], fresh["cause"]["kind"], hub.calls) == ("stopped", "github", 1)


def test_propose_does_not_resend_a_list_answered_while_asking_github(root: Path, st: store.Store, sprint: str) -> None:
    hub = FakeHub()
    first = _cleanup(st, root, sprint, hub)
    hub.during = lambda: _answer(st, root, first)  # 照会の間に回答が記録された
    again = _cleanup(st, root, sprint, hub)
    assert again["status"] == "ok" and again["metrics"]["list"] != first["metrics"]["list"]
    assert len(_lists(root)) == 2


def test_propose_asks_github_once_for_rows_with_the_same_destination(root: Path, st: store.Store, sprint: str) -> None:
    a, b = _memo(root), _memo(root, "issues/8/memo.md")
    ver = f"commit:{C1},blob:{BLOB}"
    hub = FakeHub()
    got = _propose(st, root, hub, [a, b], {a: SPEC, b: SPEC}, {a: ver, b: ver}, machine=sprint)
    assert got["status"] == "ok" and (hub.calls, hub.aliases) == (1, 1)


def test_propose_resent_without_an_answer_returns_the_same_list_and_a_new_one_after_an_answer(
    root: Path, st: store.Store, sprint: str
) -> None:
    first = _cleanup(st, root, sprint)
    again = _cleanup(st, root, sprint)
    assert again["metrics"] == first["metrics"] and len(_lists(root)) == 1
    _answer(st, root, first, "refused")
    after = _cleanup(st, root, sprint)
    assert after["metrics"]["list"] != first["metrics"]["list"] and len(_lists(root)) == 2


def test_propose_takes_the_sprint_from_the_environment_and_refuses_a_mismatch(root: Path, st: store.Store, sprint: str) -> None:
    rel = _memo(root)
    args = ([rel], {rel: SPEC}, {rel: f"commit:{C1},blob:{BLOB}"})
    assert _propose(st, root, FakeHub(), *args, machine_env=sprint)["status"] == "ok"
    for kw in ({}, {"machine": sprint, "machine_env": "sprint:x:other"}, {"machine": "sprint:x:missing"}):
        got = _propose(st, root, FakeHub(), *args, **kw)
        assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition"), kw


def test_propose_refuses_a_sprint_of_another_checkout(root: Path, st: store.Store, sprint: str) -> None:
    (root / ".ndf" / "var" / "checkout-id").write_text("f" * 32 + "\n", encoding="utf-8")
    got = _cleanup(st, root, sprint)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _lists(root) == []


def test_propose_refuses_a_sprint_of_another_repository(root: Path, st: store.Store, sprint: str) -> None:
    git_sandbox.sh(root, "remote", "set-url", "origin", "https://github.com/o/other.git")
    got = _cleanup(st, root, sprint)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")


def test_propose_refuses_a_worktree_that_is_not_the_sprint_worktree(root: Path, st: store.Store, sprint: str, tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    git_sandbox.sh(root, "worktree", "add", "-q", "-b", "w", str(wt))
    rel = _memo(wt)
    got = _propose(st, wt, FakeHub(), [rel], {rel: SPEC}, {rel: f"commit:{C1},blob:{BLOB}"}, machine=sprint)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")


# --- answer ----------------------------------------------------------------------------------------


def test_answer_records_the_route_and_a_resend_writes_nothing(root: Path, st: store.Store, sprint: str) -> None:
    got = _cleanup(st, root, sprint)
    first = _answer(st, root, got, via="lane", answer_id="q1")
    again = _answer(st, root, got, via="lane", answer_id="q1")
    assert first["status"] == "ok" and again["metrics"]["seqs"] == first["metrics"]["seqs"]
    [ev] = _events(st, sprint, "issues_answered")
    assert ev.draft.payload is not None
    assert (ev.draft.payload["via"], ev.draft.payload["answer_id"], ev.draft.payload["list_id"]) == ("lane", "q1", got["metrics"]["list"])


@pytest.mark.parametrize("kw", [{"via": None, "by": "human"}, {"via": "human", "by": "human"}, {"via": "lane"}])
def test_answer_without_a_route_writes_nothing(root: Path, st: store.Store, sprint: str, kw: dict[str, Any]) -> None:
    got = _cleanup(st, root, sprint)
    out = _answer(st, root, got, **kw)
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")
    assert _events(st, sprint, "issues_answered") == []


def test_answer_does_not_approve_a_list_rewritten_after_the_question(root: Path, st: store.Store, sprint: str) -> None:
    got = _cleanup(st, root, sprint)
    saved = _lists(root)[0]
    listed = json.loads(saved.read_text(encoding="utf-8"))
    listed["rows"][0]["path"] = "issues/9/other.md"
    saved.write_text(json.dumps(listed), encoding="utf-8")
    out = _answer(st, root, got)
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")
    forged = _answer(st, root, got, sha=hashlib.sha256(saved.read_bytes()).hexdigest())  # 一覧に合わせた値は質問の値でない
    answers = issues_ask.recorded_answers(st, sprint)
    assert issues_decide.latest_approval(answers, got["metrics"]["list"], got["metrics"]["sha256"]) is None
    assert forged["status"] == "ok"  # 書き換えた一覧への回答は、質問に添えた値と合わないので承認に数えない


def test_answer_refuses_a_sprint_of_another_checkout(root: Path, st: store.Store, sprint: str) -> None:
    got = _cleanup(st, root, sprint)
    (root / ".ndf" / "var" / "checkout-id").write_text("f" * 32 + "\n", encoding="utf-8")
    out = _answer(st, root, got)
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")
    assert _events(st, sprint, "issues_answered") == []


def test_refusal_secret_refuses_a_key_of_the_wrong_length(root: Path, st: store.Store, sprint: str) -> None:
    got = _cleanup(st, root, sprint)
    key = places.prepare_file("issues-refusal-key", root)
    key.write_bytes(b"")
    out = _answer(st, root, got, "refused")
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")
    assert _events(st, sprint, "issues_answered") == []


def test_answer_refuses_another_sprint_in_the_environment(root: Path, st: store.Store, sprint: str) -> None:
    got = _cleanup(st, root, sprint)
    out = _answer(st, root, got, machine_env="sprint:x:other")
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")


def test_refusal_is_read_by_the_next_sprint_and_does_not_hit_another_worktree_or_show_paths(
    root: Path, st: store.Store, sprint: str, capsys: pytest.CaptureFixture[str], last_result: Any
) -> None:
    got = _cleanup(st, root, sprint)
    _answer(st, root, got, "refused")
    assert finishing.main(["cancel", sprint, "--reason", "終えた"]) == 0
    capsys.readouterr()
    _sprint(capsys, last_result, "s2")
    keys = issues_ask.refusal_keys(st, places.repo_id(root))
    secret = issues_ask.refusal_secret(root)
    sha = hashlib.sha256(b"memo\n").hexdigest()
    assert issues_decide.refusal_found(keys, issues_decide.refusal_key(secret, "o/r", str(root), "cleanup", "issues/7/memo.md", sha))
    assert not issues_decide.refusal_found(keys, issues_decide.refusal_key(secret, "o/r", "/elsewhere", "cleanup", "issues/7/memo.md", sha))
    [ev] = _events(st, model.repo_machine_id(places.repo_id(root)), "issues_refused")
    assert "memo" not in json.dumps(ev.draft.payload) and str(root) not in json.dumps(ev.draft.payload)


def test_answer_writes_both_records_or_neither(root: Path, st: store.Store, sprint: str, monkeypatch: pytest.MonkeyPatch) -> None:
    got = _cleanup(st, root, sprint)
    real = store.append_latest

    def broken(conn: Any, machine_id: str, drafts: list[model.EventDraft]) -> list[int]:
        if drafts and drafts[0].kind == "issues_refused":
            raise OSError("止まった")
        return real(conn, machine_id, drafts)

    monkeypatch.setattr(store, "append_latest", broken)
    with pytest.raises(OSError):
        reply = issues_ask.Reply(got["metrics"]["list"], got["metrics"]["sha256"], "refused", "u", "chat")
        issues_ask.answer(st, reply, machine_env=None, main_dir=root)
    assert _events(st, sprint, "issues_answered") == []
    monkeypatch.setattr(store, "append_latest", real)
    assert _answer(st, root, got, "refused")["status"] == "ok"
    assert len(_events(st, sprint, "issues_answered")) == 1
    assert len(issues_ask.refusal_keys(st, places.repo_id(root))) == 1


def test_answer_retries_when_another_sprint_made_the_repository_record_first(
    root: Path, st: store.Store, sprint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    got = _cleanup(st, root, sprint)
    real = store.create_machine
    raced: list[str] = []

    def first_loses(conn: Any, key: tuple[str, str, str], *rest: Any) -> str:
        if not raced:  # 1 回目は、別のスプリントが同じ記録を先に作ったときと同じ断り方をする
            raced.append(model.machine_id(*key))
            raise model.Refused("同じステートマシンが既にある", current_id=raced[0])
        return real(conn, key, *rest)

    monkeypatch.setattr(store, "create_machine", first_loses)
    assert _answer(st, root, got, "refused")["status"] == "ok"
    assert len(_events(st, sprint, "issues_answered")) == 1
    assert len(issues_ask.refusal_keys(st, places.repo_id(root))) == 1


def test_resent_approval_after_a_refusal_keeps_the_refusal_latest(root: Path, st: store.Store, sprint: str) -> None:
    got = _cleanup(st, root, sprint)
    _answer(st, root, got)
    _answer(st, root, got, "refused")
    _answer(st, root, got)  # 元の承認の再送
    answers = issues_ask.recorded_answers(st, sprint)
    assert [a.value for a in answers] == ["approved", "refused"]
    assert issues_decide.latest_approval(answers, got["metrics"]["list"], got["metrics"]["sha256"]) is None


def test_propose_migrate_lists_the_untracked_legacy_files_without_asking_github(root: Path, st: store.Store, sprint: str) -> None:
    _memo(root, "issues/issue-7-design.md", "設計\n")
    hub = FakeHub()
    got = issues_ask.propose_list(st, root, issues_ask.Proposal("migrate", machine=sprint), hub=lambda _repo: hub)  # type: ignore[arg-type,return-value]
    assert result.errors(got, result.code_for(got)) == [] and got["status"] == "ok" and hub.calls == 0
    [item] = got["items"]
    assert (item["path"], item["target"], item["sha256"]) == (
        "issues/issue-7-design.md",
        "issues/7/design.md",
        hashlib.sha256("設計\n".encode()).hexdigest(),
    )


def test_cli_registers_propose_and_answer(
    root: Path, sprint: str, capsys: pytest.CaptureFixture[str], last_result: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ndf.domains.records import cli as records_cli

    _memo(root, "issues/issue-7-design.md", "設計\n")
    monkeypatch.setenv("NDF_MACHINE_ID", sprint)
    records_cli.main(["issues", "propose", "--operation", "migrate"])
    got = last_result(capsys.readouterr().out)
    assert got["status"] == "ok", got
    records_cli.main(
        [
            "issues",
            "answer",
            "--list",
            got["metrics"]["list"],
            "--sha256",
            got["metrics"]["sha256"],
            "--value",
            "approved",
            "--by",
            "u",
            "--via",
            "chat",
        ]
    )
    out = last_result(capsys.readouterr().out)
    assert out["status"] == "ok" and out["metrics"]["seqs"], out
