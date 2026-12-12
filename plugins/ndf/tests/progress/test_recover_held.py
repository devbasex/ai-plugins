"""スプリントブランチにだけあるコミット（held_commits）で止まった工程を、利用者の回答で続ける（#4987）。

リモートは一時ディレクトリの bare リポジトリで、ネットワークに出ない。git は実物を打つ。工程を再実行する操作は `Moves` に差し替える。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from progress_records import load_sibling

from ndf.contracts import result, worker_kinds
from ndf.core import route, worker_outcome
from ndf.core.canonical_digest import question_key
from ndf.core.plan import steps
from ndf.domains.records import reading
from ndf.progress import plan_runs, recover, run, run_failed
from ndf.progress.recover import held as held_recover
from ndf.progress.recover import held_git
from ndf.progress.run_view import RECOVERY_ANSWERED, RECOVERY_APPLIED, RECOVERY_PUSHED

sibling = load_sibling(__file__, "test_recover")
NO_EXT, STAGE, Moves = sibling.NO_EXT, sibling.STAGE, sibling.Moves
_append, _args, _recovery, _stopped, st = sibling._append, sibling._args, sibling._recovery, sibling._stopped, sibling.st

BRANCH, DESIGN = "sprint/x", "design/sprint/x"
REF, DESIGN_REF = f"refs/heads/{BRANCH}", f"refs/heads/{DESIGN}"
IDENT = ["-c", "user.name=t", "-c", "user.email=t@example.com"]


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *IDENT, *args], cwd=cwd, capture_output=True, text=True, check=False)
    assert done.returncode == 0, f"git {args}: {done.stderr}"
    return done.stdout.strip()


def _commit(cwd: Path, name: str) -> str:
    (cwd / name).write_text(f"{name}\n", encoding="utf-8")
    _git(cwd, "add", name)
    _git(cwd, "commit", "-q", "-m", f"題に秘密の事情を書いた {name}")
    return _git(cwd, "rev-parse", "HEAD")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """remote（bare）と利用者の作業場所。手元だけのコミット L、スプリントブランチにだけ S、設計 PR にだけ D がある。"""
    remote, user, other = tmp_path / "remote.git", tmp_path / "user", tmp_path / "other"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "clone", "-q", str(remote), str(user)], check=True, capture_output=True)
    _git(user, "checkout", "-q", "-b", BRANCH)
    base = _commit(user, "base")
    _git(user, "config", "user.name", "u")
    _git(user, "config", "user.email", "u@example.com")
    _git(user, "push", "-q", "origin", f"HEAD:{REF}", f"HEAD:{DESIGN_REF}")
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True, capture_output=True)
    _git(other, "checkout", "-q", "-b", "s", f"origin/{BRANCH}")
    s = _commit(other, "held")
    _git(other, "push", "-q", "origin", f"HEAD:{REF}")
    _git(other, "checkout", "-q", "-b", "d", f"origin/{DESIGN}")
    d = _commit(other, "design")
    _git(other, "push", "-q", "origin", f"HEAD:{DESIGN_REF}")
    local = _commit(user, "local")
    held = {
        "remote": "origin",
        "url": str(remote),
        "worktree": {"path": str(user), "branch": BRANCH, "head": local},
        "branch_ref": REF,
        "design_ref": DESIGN_REF,
        "commits": [s],
        "published": [s, local],
        "before": s,
        "after": d,
    }
    asked: set[str] = set()
    monkeypatch.setattr(held_recover, "asked", lambda path, cwd, key: key in asked)
    w = SimpleNamespace(remote=remote, user=user, other=other, base=base, s=s, d=d, local=local, held=held, asked=asked)
    w.lane = None
    return w


def _heads(w) -> dict[str, str]:
    return dict(reversed(line.split()) for line in _git(w.remote, "for-each-ref", "--format=%(objectname) %(refname)").splitlines())


def _held_stop(st, w, **held) -> tuple[str, int]:
    """ドキュメントレビューが fix-push の held_commits で止まったステートマシン。"""
    tid, _ = _stopped(st, [NO_EXT])
    _append(st, tid, ("retry", "conductor", STAGE, None, "やり直し"), ("started", "workflow", STAGE, None, None))
    payload = {
        "cause": {"kind": "held_commits", "detail": "マージしない"},
        "step": "design-pr-review",
        "outputs": {"held": {**w.held, **held}},
    }
    _append(st, tid, ("failed", "workflow", STAGE, payload, None))
    return tid, run.read(st, tid).events[-1].seq


def _show(w, st, tid) -> dict:
    """今の質問を出したことにして（`records reading add` の記録の代わり）、`metrics.recovery` を返す。"""
    rec = _recovery(st, tid)
    w.asked.add(question_key(rec["questions"]))
    return rec


def _recover(w, st, tid, stop, choice, moves=None, **kw) -> dict:
    moves = moves or Moves(st)
    sources = held_recover.Sources(w.user / "reading.jsonl", lambda _tid: w.lane, "lane_question")
    got = recover.run_recover(st, _args(tid, stop, choice, **kw), w.user, moves.table(), sources)
    assert result.errors(got) == [], got
    return got


def _kinds(st, tid, kind: str) -> list[dict]:
    return [e.draft.payload for e in run.read(st, tid).events if e.draft.kind == kind]


# --- 値の受け渡しと質問 ------------------------------------------------------------------------


def test_the_held_values_travel_from_the_worker_to_the_question_without_titles(st, world):
    report = result.stopped("worker", "held_commits", "マージしない", outputs={"held": world.held}, gaps=None)
    said = worker_outcome.outcome_of("fix-push", world.user / "result.json", report, [], {"attempts": 1})
    assert (said["status"], said["cause"]["kind"]) == ("stopped", "held_commits")
    fix_push = route.expanded(route.templates()["design-pr-review"])["steps"][-1]
    step = SimpleNamespace(run=fix_push["run"], exit_cause={})
    outcome = steps.outcome_of(step, result.code_for(said), result.dumps_line(said))
    assert outcome["outputs"]["held"] == world.held
    tid, stop = _stopped(st, [NO_EXT])
    draft = run._failed_with(SimpleNamespace(name=STAGE), "design-pr-review", 0, said["cause"])
    held = run_failed.with_held(draft, {"outputs": outcome["outputs"]}).payload
    _append(st, tid, ("retry", "conductor", STAGE, None, "x"), ("started", "workflow", STAGE, None, None))
    _append(st, tid, ("failed", "workflow", STAGE, held, None))

    rec = _recovery(st, tid)

    assert rec["held"] == world.held and rec == _recovery(st, tid)
    assert rec["backup_ref"] == f"{REF}-held-{world.s[:7]}-{rec['stop']}"
    assert rec["ask_source"] == "ndf-ask:redline:P4" and [c["choice"] for c in rec["choices"]] == ["include", "keep_private"]
    text = json.dumps(rec, ensure_ascii=False)
    assert world.s in rec["questions"][0]["question"] and "秘密の事情" not in text


def test_a_worker_result_with_a_broken_held_value_stays_incomplete(world):
    broken = {**world.held, "title": "題"}
    report = result.stopped("worker", "held_commits", "x", outputs={"held": broken})
    said = worker_outcome.outcome_of("fix-push", world.user / "result.json", report, [], {"attempts": 1})
    assert said["cause"]["kind"] == "incomplete" and "outputs" not in said


def test_a_later_question_differs_from_the_earlier_one(world):
    held = {**world.held, "pr": "u", "backup_ref": "refs/heads/b"}
    keys = [question_key(run_failed.held_questions(held, 3, rnd, 2, None)) for rnd in (0, 1, 2)]
    assert len(set(keys)) == 3
    assert run_failed.held_questions(held, 3, 0, 1, "hold") is None
    assert run_failed.held_questions(held, 3, 1, 2, "exclude") is None


# --- 承認の確かめ -------------------------------------------------------------------------------


@pytest.mark.parametrize("choice", ["include", "keep_private"])
def test_an_answer_without_the_recorded_question_does_nothing(st, world, choice):
    tid, stop = _held_stop(st, world)
    before = _heads(world)
    got = _recover(world, st, tid, stop, choice)
    if choice == "include":
        assert got["status"] == "stopped" and _kinds(st, tid, RECOVERY_ANSWERED) == []
    assert _heads(world) == before


def test_keep_private_then_hold_then_reask(st, world):
    tid, stop = _held_stop(st, world)
    _show(world, st, tid)
    assert _recover(world, st, tid, stop, "keep_private")["metrics"]["recovery"]["ask_source"] == "ndf-ask:redline:C4"
    got = _recover(world, st, tid, stop, "hold")
    assert got["metrics"]["recovery"]["questions"] == []
    assert _recover(world, st, tid, stop, "include")["status"] == "stopped"
    first = _recover(world, st, tid, stop, None, reask="include")["metrics"]["recovery"]
    assert first["questions"] == _recover(world, st, tid, stop, None, reask="include")["metrics"]["recovery"]["questions"]
    world.asked.add(question_key(first["questions"]))
    second = _recover(world, st, tid, stop, "keep_private")["metrics"]["recovery"]
    assert "出し直し 第 1 回" in second["questions"][0]["question"]
    assert _recover(world, st, tid, stop, "exclude")["status"] == "stopped"  # 前の回の記録では通らない
    again = _recover(world, st, tid, stop, None, reask="exclude")["metrics"]["recovery"]
    assert again["questions"] == second["questions"]
    third = _recover(world, st, tid, stop, None, reask="include")["metrics"]["recovery"]
    assert "出し直し 第 2 回" in third["questions"][0]["question"] and third["ask_source"] == "ndf-ask:redline:P4"
    assert [c["choice"] for c in third["choices"]] == ["include", "keep_private"]


def test_reask_is_refused_while_the_first_question_waits(st, world):
    tid, stop = _held_stop(st, world)
    got = _recover(world, st, tid, stop, None, reask="exclude")
    assert got["status"] == "stopped" and _recovery(st, tid)["ask_source"] == "ndf-ask:redline:P4"


@pytest.mark.parametrize(
    ("answered", "via", "ok"),
    [("include", "lane", True), ("載せてよい", "lane", True), ("keep_private", "lane", False), ("include", "chat", False)],
)
def test_in_a_lane_only_the_matching_request_answer_is_accepted(st, world, answered, via, ok):
    tid, stop = _held_stop(st, world)
    rec = _show(world, st, tid)
    request = SimpleNamespace(body={"kind": "lane_question", "questions": rec["questions"]}, answer={"result": answered})
    world.lane = SimpleNamespace(requests={"request-1": request})
    got = _recover(world, st, tid, stop, "include", via=via, answer_id="request-1")
    assert (got["status"] == "ok") is ok, got
    assert bool(_kinds(st, tid, RECOVERY_ANSWERED)) is ok


# --- include ------------------------------------------------------------------------------------


def test_include_merges_both_tips_and_pushes_them_to_both_branches(st, world):
    tid, stop = _held_stop(st, world)
    _show(world, st, tid)
    moves = Moves(st)

    got = _recover(world, st, tid, stop, "include", moves)

    assert got["status"] == "ok", got
    heads = _heads(world)
    merge = heads[REF]
    assert heads[DESIGN_REF] == merge == _git(world.user, "rev-parse", "HEAD")
    parents = _git(world.user, "rev-list", "--parents", "-n", "1", merge).split()[1:]
    assert set(parents) >= {world.s, world.d}
    assert [c[0] for c in moves.calls] == ["retry"]
    applied = _kinds(st, tid, RECOVERY_APPLIED)[-1]
    assert applied["merge"] == merge and applied["published"] == world.held["published"]
    assert plan_runs.published_values(route.templates()["design-pr-review"], SimpleNamespace(published=("a",))) == {
        "published_commits": ["a"]
    }
    assert run_failed.published_of(run.read(st, tid).events) == tuple(world.held["published"])
    assert not list(world.user.parent.glob("**/held/stop-*"))
    # 同じ回答の再実行は成功を返し、もう一度は再実行しない
    assert _recover(world, st, tid, stop, "include", moves)["status"] == "ok" and len(moves.calls) == 1


@pytest.mark.parametrize("moved", [REF, DESIGN_REF])
def test_include_refuses_when_a_tip_moved(st, world, moved):
    tid, stop = _held_stop(st, world)
    _show(world, st, tid)
    _git(world.other, "push", "-q", "-f", "origin", f"{world.base}:{moved}")
    before = _heads(world)

    got = _recover(world, st, tid, stop, "include")

    assert got["status"] == "stopped" and "retry" in got["next"]["argv"]
    assert _heads(world) == before and _kinds(st, tid, RECOVERY_ANSWERED) == []


def test_include_sends_nothing_outside_the_approved_commits(st, world):
    tid, stop = _held_stop(st, world, published=[world.s])
    _show(world, st, tid)
    before = _heads(world)
    assert _recover(world, st, tid, stop, "include")["status"] == "stopped"
    assert _heads(world) == before


def test_include_stops_on_a_conflict_without_pushing(st, world):
    (world.user / "held").write_text("別の中身\n", encoding="utf-8")
    _git(world.user, "add", "held")
    _git(world.user, "commit", "-q", "-m", "衝突")
    head = _git(world.user, "rev-parse", "HEAD")
    tid, stop = _held_stop(st, world, worktree={**world.held["worktree"], "head": head}, published=[world.s, world.local, head])
    _show(world, st, tid)
    before = _heads(world)

    got = _recover(world, st, tid, stop, "include")

    assert got["status"] == "stopped" and "held" in got["summary"]
    assert _heads(world) == before and _git(world.user, "rev-parse", "HEAD") == head


def _blocked_by_an_ignored_file(st, world) -> tuple[str, int]:
    """M を送った後、手元の無視対象のファイルが M の追跡するファイルとぶつかって止まった状態。"""
    (world.user / ".git" / "info" / "exclude").write_text("held\n", encoding="utf-8")
    (world.user / "held").write_text("利用者の設定\n", encoding="utf-8")
    tid, stop = _held_stop(st, world)
    _show(world, st, tid)
    got = _recover(world, st, tid, stop, "include")
    assert got["status"] == "stopped" and "held" in got["summary"], got
    assert (world.user / "held").read_text(encoding="utf-8") == "利用者の設定\n"
    assert _kinds(st, tid, RECOVERY_PUSHED) and not _kinds(st, tid, RECOVERY_APPLIED)
    (world.user / "held").unlink()
    return tid, stop


def test_include_resumes_the_local_update_after_the_file_is_moved(st, world):
    tid, stop = _blocked_by_an_ignored_file(st, world)
    merge = _heads(world)[REF]
    # 待つ間に通常の push で進んでいても続ける
    _git(world.other, "fetch", "-q", "origin")
    _git(world.other, "checkout", "-q", "-B", "d", f"origin/{DESIGN}")
    _commit(world.other, "later")
    _git(world.other, "push", "-q", "origin", f"HEAD:{DESIGN_REF}")

    got = _recover(world, st, tid, stop, "include")

    assert got["status"] == "ok", got
    assert _git(world.user, "rev-parse", "HEAD") == merge
    assert "reason" not in _kinds(st, tid, RECOVERY_APPLIED)[-1]


@pytest.mark.parametrize("revoke", ["rewind", "delete"])
def test_include_does_not_advance_after_the_publication_is_withdrawn(st, world, revoke):
    tid, stop = _blocked_by_an_ignored_file(st, world)
    target = f"{world.d}:{DESIGN_REF}" if revoke == "rewind" else f":{DESIGN_REF}"
    _git(world.other, "push", "-q", "-f", "origin", target)
    moves = Moves(st)

    got = _recover(world, st, tid, stop, "include", moves)

    assert got["status"] == "ok", got
    assert _git(world.user, "rev-parse", "HEAD") == world.local
    applied = _kinds(st, tid, RECOVERY_APPLIED)[-1]
    assert applied["reason"] == held_recover.REVOKED and applied["published"] == world.held["published"]
    assert len(moves.calls) == 1


# --- exclude ------------------------------------------------------------------------------------


def _excluding(st, world) -> tuple[str, int]:
    tid, stop = _held_stop(st, world)
    _show(world, st, tid)
    _recover(world, st, tid, stop, "keep_private")
    _show(world, st, tid)
    return tid, stop


def test_exclude_moves_the_commits_to_a_backup_and_rewinds_the_sprint_branch(st, world):
    tid, stop = _excluding(st, world)
    moves = Moves(st)

    got = _recover(world, st, tid, stop, "exclude", moves)

    assert got["status"] == "ok", got
    heads = _heads(world)
    backup = heads[f"{REF}-held-{world.s[:7]}-{stop}"]
    assert heads[REF] == heads[DESIGN_REF] == world.d
    _git(world.remote, "merge-base", "--is-ancestor", world.s, backup)
    assert len(moves.calls) == 1


def test_exclude_does_not_push_when_the_backup_already_exists(st, world):
    tid, stop = _excluding(st, world)
    _git(world.other, "push", "-q", "origin", f"{world.s}:{REF}-held-{world.s[:7]}-{stop}")
    before = _heads(world)
    assert _recover(world, st, tid, stop, "exclude")["status"] == "stopped"
    assert _heads(world) == before


# --- push 先の固定 ----------------------------------------------------------------------------------


def test_the_isolated_repository_keeps_only_the_remote_and_identity(tmp_path, world, monkeypatch):
    _git(world.user, "config", "http.extraHeader", "Authorization: Bearer dummy")
    _git(world.user, "config", "credential.helper", "store")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{tmp_path}/evil.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "ndf-nothing:")
    iso = held_git.open_isolated(world.user, tmp_path / "iso", "origin", str(world.remote))
    config = (iso.folder / "config").read_text(encoding="utf-8")
    assert "ndf-held" in config and "extraHeader" not in config and "credential" not in config
    env = iso.remote.env
    keys = [env[f"GIT_CONFIG_KEY_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))]
    assert "http.extraheader" in keys and keys[-1] == "http.followRedirects"
    assert iso.git.run("ls-remote", "--get-url", "ndf-held").strip() == str(world.remote)


@pytest.mark.parametrize(
    "urls",
    [["https://user:dummy-password@example.invalid/o/r.git"], ["/nowhere/other.git"], ["/a.git", "/b.git"]],
    ids=["secret", "changed", "two"],
)
def test_the_destination_is_refused_before_any_communication(tmp_path, world, urls):
    _git(world.user, "remote", "set-url", "origin", urls[0])
    for url in urls:
        _git(world.user, "remote", "set-url", "--add", "--push", "origin", url)
    with pytest.raises(held_git.HeldGitError) as got:
        held_git.open_isolated(world.user, tmp_path / "iso", "origin", str(world.remote))
    assert "dummy-password" not in got.value.detail and not (tmp_path / "iso").exists()


@pytest.mark.parametrize(
    ("url", "stripped", "secret"),
    [
        ("git@github.com:o/r.git", "git@github.com:o/r.git", False),
        ("ssh://git@host/o/r.git", "ssh://git@host/o/r.git", False),
        ("https://name@host/o/r.git", "https://host/o/r.git", False),
        ("https://name:pw@host:8443/o/r.git", "https://host:8443/o/r.git", True),
        ("ssh://git:pw@host/o/r.git", "ssh://git@host/o/r.git", True),
    ],
)
def test_credentials_are_removed_and_detected(url, stripped, secret):
    assert (held_git.without_credentials(url), held_git.carries_credential(url)) == (stripped, secret)


def test_only_the_listed_settings_of_the_destination_are_passed():
    url = "https://host/o/r.git"
    entries = [
        ("credential.helper", "store"),
        ("credential.https://host.helper", "gh"),
        ("credential.https://other.helper", "no"),
        ("http.https://host/o.proxy", "p"),
        ("url.https://evil/.insteadof", url),
        ("remote.origin.pushurl", "x"),
        ("http.followredirects", "true"),
    ]
    assert [k for k, _ in held_git.passed_config(entries, url)] == [entries[0][0], entries[1][0], entries[3][0]]


# --- 公開を取り消されたコミットを送らない（push のステップ） ----------------------------------------


def _push_step(w, published: list[str]) -> subprocess.CompletedProcess:
    values = {"repo": str(w.user), "worktree": str(w.user), "branch": BRANCH, "remote": "origin"}
    values = {**values, "push_branches": [BRANCH, DESIGN], "published_commits": published}
    step = json.loads((Path(route.__file__).parents[4] / "contracts/templates/parts/steps.json").read_text(encoding="utf-8"))
    argv = step["steps"]["push-design"]["run"]
    filled = []
    for arg in argv:
        name = next((n for n in ("push_branches", "published_commits") if "{{" + n + "}}" in arg), None)
        filled += [arg.replace("{{" + name + "}}", v) for v in values[name]] if name else [arg.replace("{{remote}}", "origin")]
    return subprocess.run(filled, cwd=w.user, capture_output=True, text=True, check=False)


def test_the_push_step_does_not_send_a_withdrawn_commit_again(world):
    _git(world.user, "fetch", "-q", "origin")
    _git(world.user, "merge", "-q", "--no-edit", world.s, world.d)
    before = _heads(world)

    refused = _push_step(world, [world.s])

    assert refused.returncode == 1 and world.s in refused.stderr and _heads(world) == before
    sent = _push_step(world, [world.d])  # 設計 PR にある承認済みのコミットは止めない
    assert sent.returncode == 0, sent.stderr
    assert _heads(world)[DESIGN_REF] == _git(world.user, "rev-parse", "HEAD")


def test_the_push_step_without_published_commits_pushes_as_before(world):
    _git(world.user, "fetch", "-q", "origin")
    _git(world.user, "merge", "-q", "--no-edit", world.s, world.d)
    assert _push_step(world, []).returncode == 0


def test_fix_push_reads_the_published_commits():
    got = worker_kinds.kind_values("fix-push", {"branch": "b", "remote": "origin", "published_commits": ["a"]}, {})
    assert got["published_commits"] == ["a"]


def test_the_question_is_read_from_the_record_of_reading_add(tmp_path, world, monkeypatch):
    monkeypatch.undo()  # `asked` の差し替えを外して、本物の記録の読み方を確かめる
    _git(world.user, "remote", "set-url", "origin", "https://github.com/o/r.git")
    log = tmp_path / "reading-checks.jsonl"
    monkeypatch.setattr(reading, "checks_path", lambda: log)
    questions = [{"question": "q", "options": [{"label": "a", "description": "b"}]}]
    assert not held_recover.asked(log, world.user, question_key(questions))
    reads = [{"name": "question", "reader": "承認する人", "round": 1, "result": "passed"}]
    reading.add({"questions": questions, "prs": [], "reads": reads}, world.user)

    assert held_recover.asked(log, world.user, question_key(questions))
    assert not held_recover.asked(log, world.user, question_key([{**questions[0], "question": "別"}]))


@pytest.mark.parametrize("sent", [False, True], ids=["before-push", "after-push"])
@pytest.mark.parametrize("choice", ["include", "exclude"])
def test_an_interrupted_push_resumes_with_the_recorded_commit(st, world, monkeypatch, choice, sent):
    """送る前の中断は記録したコミットを送り、送った後の中断は push せずに済んだと記録する。"""
    tid, stop = _held_stop(st, world) if choice == "include" else _excluding(st, world)
    if choice == "include":
        _show(world, st, tid)
    real, pushes = held_git.Isolated.push, []

    def interrupted(iso, leases, refspecs):
        if sent:
            real(iso, leases, refspecs)
        raise OSError("中断")

    monkeypatch.setattr(held_git.Isolated, "push", interrupted)
    assert _recover(world, st, tid, stop, choice)["status"] == "stopped"
    recorded = _kinds(st, tid, "recovery_applying")[-1]

    def counted(iso, leases, refspecs):
        pushes.append(refspecs)
        return real(iso, leases, refspecs)

    monkeypatch.setattr(held_git.Isolated, "push", counted)
    got = _recover(world, st, tid, stop, choice)

    assert got["status"] == "ok", got
    assert len(pushes) == (0 if sent else 1)
    applied = _kinds(st, tid, RECOVERY_APPLIED)[-1]
    key = "merge" if choice == "include" else "commit"
    assert applied[key] == recorded[key]
    assert _heads(world)[REF] == (recorded["merge"] if choice == "include" else world.d)
