"""巻き直しの後の番号の規則と、修正の結果のマージ（#2770）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.domains.crossreview import cli, fixgate_decide, repo, store

from ._repos import run_cli

ORIGIN, CURRENT = 2767, 2769


def _layout(state_dir: Path) -> store.Layout:
    return store.layout_for(state_dir, "", Path())


def _state(state_dir: Path, **data) -> Path:
    """元の番号の状態ファイル。`current_pr` を渡せば、`state-file --current` と同じく番号の対応のファイルも書く。"""
    path = state_dir / store.STATE_NAME.format(pr=ORIGIN)
    if "current_pr" in data:
        data[store.CURRENT_SEQ] = 1
        store.write_object(_layout(state_dir).alias_path(data["current_pr"]), {"pr": ORIGIN, "seq": 1})
    store.write_object(path, {store.ORIGIN_KEY: ORIGIN, **data})
    return path


def _fix_result(state_dir: Path, name_pr: int, pr: int) -> Path:
    path = state_dir / store.FIX_RESULT_NAME.format(pr=name_pr)
    body = {"pr": pr, "commit": "abc1234", "findings": [{"id": "F1", "outcome": "fixed"}]}
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def test_issue_2770_state_file_is_found_from_the_number_after_reopening(tmp_path: Path) -> None:
    """#2770 の形 2: 巻き直しの後の番号 2769 から、番号の対応のファイルで元の番号 2767 の状態ファイルを引く。"""
    path = _state(tmp_path, current_pr=CURRENT)
    layout = _layout(tmp_path)
    assert store.resolve(layout, CURRENT) == store.StateRef(ORIGIN, CURRENT, path)
    assert store.state_pr(tmp_path, ORIGIN) == store.StateRef(ORIGIN, CURRENT, path)
    assert store.resolve(layout, 1).origin_pr == 1


def test_state_file_is_readable_only_by_its_owner(tmp_path: Path) -> None:
    """未公開の中身を持つので、umask や前のファイルの権限によらず所有者だけが読める権限で置き、一時のファイルを残さない。"""
    path = tmp_path / store.STATE_NAME.format(pr=ORIGIN)
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o644)
    for value in ({"pr": 1}, {"pr": 2}):
        store.write_object(path, value)
        assert path.stat().st_mode & 0o777 == 0o600 and store.read_object(path) == value
    with pytest.raises(TypeError):
        store.write_object(path, {"pr": object()})
    assert store.read_object(path) == {"pr": 2} and list(tmp_path.iterdir()) == [path]


def test_record_current_writes_the_new_number(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _state(tmp_path)
    code, got = run_cli(capsys, "state-file", "--state-dir", str(tmp_path), "--pr", str(ORIGIN), "--current", str(CURRENT))
    assert code == 0
    items = got["items"]
    assert items[0]["current_pr"] == CURRENT
    # 修正担当へ渡す結果ファイルの名前は元の番号にそろえる
    assert items[1]["path"].endswith(store.FIX_RESULT_NAME.format(pr=ORIGIN))
    assert store.resolve(_layout(tmp_path), CURRENT).origin_pr == ORIGIN
    assert store.read_object(_layout(tmp_path).alias_path(CURRENT)) == {"pr": ORIGIN, "seq": 1}


def test_broken_state_file_of_another_pr_is_neither_opened_nor_set_aside(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """#4850 の I1: 番号を引くときにほかの PR の状態ファイルを開かないので、壊れていても止まらず、退避もしない。"""
    other = tmp_path / store.STATE_NAME.format(pr=9)
    other.write_text("{", encoding="utf-8")
    code, got = run_cli(capsys, "state-file", "--state-dir", str(tmp_path), "--pr", str(CURRENT))
    assert code == 0 and got["items"][0]["origin_pr"] == CURRENT
    assert other.read_text(encoding="utf-8") == "{" and "warnings" not in got
    # 状態ファイルを開かない内部の読み手は、今までどおり壊れた状態を空の状態へ倒さない
    with pytest.raises(store.StateBroken):
        store.state_pr(tmp_path, 9)


@pytest.mark.parametrize(("name_pr", "pr"), [(ORIGIN, ORIGIN), (CURRENT, CURRENT), (ORIGIN, CURRENT)])
def test_issue_2770_fix_result_written_with_either_number_is_merged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name_pr: int, pr: int
) -> None:
    """#2770 の形 3: 修正担当が今の番号で書いた結果ファイル（名前・中の pr）も、元の番号の状態へマージする。
    マージは `run` と同じ形（ジャーナルへ反映し、修正の記録は commit・reported・fixed、結果ファイルは移す。PR #3466 の指摘）。"""
    finding = {"id": "F1", "key": "k", "text": "直す", "round": 1, "outcome": "unresolved", "reason": None}
    _state(tmp_path, current_pr=CURRENT, rounds=[{"round": 1, "verdict": fixgate_decide.CHANGES_REQUIRED}], findings=[finding])
    pending = store.pending_fix_result(tmp_path, store.resolve(_layout(tmp_path), CURRENT))
    assert pending is None
    path = _fix_result(tmp_path, name_pr, pr)
    ref = store.resolve(_layout(tmp_path), CURRENT)
    assert store.pending_fix_result(tmp_path, ref) == path
    assert cli.main(["merge-fix", "--state-dir", str(tmp_path), "--pr", str(CURRENT), "--file", str(path)]) == 0
    capsys.readouterr()
    state = store.read_object(ref.path)
    assert state["rounds"][-1]["fix"] == {"commit": "abc1234", "reported": 1, "fixed": ["F1"]}
    assert state["findings"][0]["outcome"] == "fixed"
    assert store.pending_fix_result(tmp_path, ref) is None


def test_merge_fix_takes_in_decisions_on_handed_items(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """PR #3466 の指摘: fix-gate と merge-fix は run と同じ足すべき内容（--findings）を受け、その id の決定もジャーナルの行にする。"""
    _state(tmp_path, current_pr=CURRENT, rounds=[{"round": 1, "verdict": fixgate_decide.CHANGES_REQUIRED}])
    handed = tmp_path / "rebuild.json"
    handed.write_text(json.dumps({"items": [{"id": "R1", "text": "出すコミット"}]}), encoding="utf-8")
    ref = store.resolve(_layout(tmp_path), CURRENT)
    path = store.fix_result_path(tmp_path, ref)
    path.write_text(json.dumps({"pr": CURRENT, "commit": "abc1234", "findings": [{"id": "R1", "outcome": "fixed"}]}), encoding="utf-8")
    code, gate = run_cli(capsys, "fix-gate", "--state-dir", str(tmp_path), "--pr", str(CURRENT), "--findings", str(handed))
    assert code == 0 and gate["next"]["argv"][-2:] == ["--findings", str(handed)]
    assert cli.main(gate["next"]["argv"][2:]) == 0
    capsys.readouterr()
    state = store.read_object(ref.path)
    assert state["rounds"][-1]["fix"]["fixed"] == ["R1"]
    assert [(f["id"], f["outcome"]) for f in state["findings"]] == [("R1", "fixed")]


def test_fix_result_for_another_pr_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _state(tmp_path, current_pr=CURRENT)
    path = _fix_result(tmp_path, ORIGIN, 1)
    code, got = run_cli(capsys, "merge-fix", "--state-dir", str(tmp_path), "--pr", str(ORIGIN), "--file", str(path))
    assert code != 0
    assert got["cause"]["kind"] == "invalid" and "合わない" in got["summary"]
    assert path.is_file() and "fix" not in store.read_object(store.state_pr(tmp_path, ORIGIN).path)


def test_issue_2770_start_after_commits_outside_the_driver_takes_in_the_remaining_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """#2770 の形 1: 修正必須の判定に修正の記録が無くても、結果ファイルが残っていれば止めずにマージする 1 行を返す。"""
    rounds = [{"round": 1, "verdict": fixgate_decide.CHANGES_REQUIRED, "fix": {"commit": "x"}}]
    _state(tmp_path, current_pr=CURRENT, rounds=[*rounds, {"round": 2, "verdict": fixgate_decide.CHANGES_REQUIRED}])
    args = ["fix-gate", "--state-dir", str(tmp_path), "--pr", str(CURRENT)]
    code, stop = run_cli(capsys, *args)
    assert code != 0
    assert stop["cause"]["kind"] == "work_stopped" and "round 2" in stop["summary"]
    path = _fix_result(tmp_path, CURRENT, CURRENT)
    code, got = run_cli(capsys, *args)
    assert code == 0
    assert got["next"]["argv"][1:3] == ["cross-review", "merge-fix"] and str(path) in got["next"]["argv"]
    assert cli.main(got["next"]["argv"][2:]) == 0
    capsys.readouterr()
    code, got = run_cli(capsys, *args)
    assert code == 0
    assert got["summary"] == "次のラウンドへ進める"


@pytest.mark.parametrize(
    ("verdict", "fix", "pending", "kind"),
    [
        ("approved", None, None, fixgate_decide.OK),
        (fixgate_decide.CHANGES_REQUIRED, {"commit": "x"}, None, fixgate_decide.OK),
        (fixgate_decide.CHANGES_REQUIRED, None, "/p.json", fixgate_decide.INGEST),
        (fixgate_decide.CHANGES_REQUIRED, None, None, fixgate_decide.STOP),
    ],
)
def test_fix_gate_decision(verdict: str, fix, pending, kind: str) -> None:
    assert fixgate_decide.require_fix_for_changes(1, verdict, fix, pending).kind == kind


# --- #4850 の保存先の決定・状態のロック・読めない状態の退避（決定 1・12、不変条件 I1・I5・I6、受け入れ条件 10） ---


def test_issue_4850_default_layout_is_per_pr_under_the_main_directory(tmp_path: Path) -> None:
    """既定の配置は `<メインディレクトリ>/.ndf/cross-review/<所有者>/<リポジトリ>/`（小文字）の下に PR ごと。`--state-dir` を
    渡すと、PR の保存先はどの番号でもその値になる。"""
    layout = store.layout_for(None, "Octo/Repo", tmp_path)
    base = tmp_path / ".ndf" / "cross-review" / "octo" / "repo"
    assert layout.pr_dir(7) == base / "pr-7"
    assert layout.alias_path(7) == base / "aliases" / "pr-7.json"
    assert layout.lock_path(7) == base / "locks" / "pr-7.lock"
    explicit = store.layout_for(tmp_path / "st", "o/r", tmp_path)
    assert explicit.pr_dir(1) == explicit.pr_dir(2) == tmp_path / "st"
    assert explicit.lock_path(7) == tmp_path / "st" / "locks" / "pr-7.lock"


@pytest.mark.parametrize("slug", ["../..", "../x", "o/..", "./r", "o/r/x", "o\\x/r", "o/", "/r", "o r/x"])
def test_issue_4850_repository_that_points_outside_the_store_is_refused(tmp_path: Path, slug: str) -> None:
    """`--repo` の部品が `.`・`..`・パスの区切り・英数字と `-`・`_`・`.` の外の字を含むと、保存先の外へ書かないよう止まる。"""
    with pytest.raises(repo.RepoUnresolved, match="形"):
        store.layout_for(None, slug, tmp_path)
    with pytest.raises(repo.RepoUnresolved, match="形"):
        repo.resolve_target_repo(slug, None, tmp_path)
    assert store.layout_for(None, "my-org/repo.name_2", tmp_path).base.is_relative_to(tmp_path / ".ndf" / "cross-review")


def test_issue_4850_broken_alias_is_treated_as_absent_with_a_warning(tmp_path: Path) -> None:
    layout = store.layout_for(None, "o/r", tmp_path)
    layout.alias_path(CURRENT).parent.mkdir(parents=True)
    layout.alias_path(CURRENT).write_text("{", encoding="utf-8")
    notes: list[str] = []
    assert store.resolve(layout, CURRENT, notes) == store.StateRef(
        CURRENT, CURRENT, layout.pr_dir(CURRENT) / store.STATE_NAME.format(pr=CURRENT)
    )
    assert len(notes) == 1 and "番号の対応のファイル" in notes[0]
    # 対応のファイルが指す保存先に状態ファイルが無ければ、対応が無いものとして渡された番号で引く
    store.write_object(layout.alias_path(CURRENT), {"pr": ORIGIN, "seq": 1})
    assert store.resolve(layout, CURRENT).origin_pr == CURRENT


class _Clock:
    """待つ上限を本物の時間で待たない時計（`sleep` が時刻を進める）。`on_sleep` は待つたびに呼ぶ。"""

    def __init__(self) -> None:
        self.now = 0.0
        self.on_sleep = lambda: None

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.on_sleep()


def _hold_elsewhere(path: Path) -> int:
    """ほかのプロセスの代わりに、別に開いたファイルでロックを持つ（flock は開いたファイルごとに排他になる）。"""
    import fcntl
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    os.write(fd, json.dumps({"command": "run", "pid": 4242, "at": "2026-11-29T00:00:00+00:00"}).encode())
    return fd


def test_issue_4850_lock_waits_until_the_holder_releases(tmp_path: Path) -> None:
    import os

    layout = _layout(tmp_path)
    fd = _hold_elsewhere(layout.lock_path(ORIGIN))
    clock = _Clock()
    clock.on_sleep = lambda: os.close(fd) if clock.now >= 2 else None
    with store.state_lock(layout, ORIGIN, "report", clock, clock.sleep) as held:
        assert held.origin_pr == ORIGIN and clock.now >= 2
        assert json.loads(layout.lock_path(ORIGIN).read_text(encoding="utf-8"))["command"] == "report"


def test_issue_4850_lock_timeout_names_the_holder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    from ndf.contracts import limits

    layout = _layout(tmp_path)
    fd = _hold_elsewhere(layout.lock_path(ORIGIN))
    monkeypatch.setattr(limits, "value", lambda name, key: 3.0)
    clock = _Clock()
    try:
        with pytest.raises(store.LockTimeout, match="プロセス 4242") as exc:
            with store.state_lock(layout, ORIGIN, "report", clock, clock.sleep):
                pytest.fail("ロックを取った")
    finally:
        os.close(fd)
    assert "打ち直す" in str(exc.value) and 3.0 <= clock.now < 4.0


def test_issue_4850_taking_the_same_lock_twice_in_one_process_does_not_wait(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    clock = _Clock()
    with store.state_lock(layout, ORIGIN, "run", clock, clock.sleep):
        with pytest.raises(store.LockMisuse):
            with store.state_lock(layout, ORIGIN, "report", clock, clock.sleep):
                pytest.fail("ロックを取った")
    assert clock.now == 0


def test_issue_4850_waiter_on_a_removed_lock_file_reopens_it(tmp_path: Path) -> None:
    """掃除がロックのファイルを消した後に、消される前のファイルで待っていた処理は、開き直したファイルのロックを取る。"""
    import os

    layout = _layout(tmp_path)
    path = layout.lock_path(ORIGIN)
    fd = _hold_elsewhere(path)
    clock = _Clock()

    def swept() -> None:
        if path.exists():
            path.unlink()
            os.close(fd)

    clock.on_sleep = swept
    with store.state_lock(layout, ORIGIN, "run", clock, clock.sleep) as held:
        assert os.fstat(held.fd).st_ino == os.stat(path).st_ino


def _open(layout: store.Layout, pr: int) -> store.Opened:
    with store.state_lock(layout, pr, "test") as held:
        return store.open_state(held, layout, pr)


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{", "JSON として読めない"),
        ("[]", "オブジェクトでない"),
        (json.dumps({"pr": "x"}), "整数でない"),
        (json.dumps({"pr": ORIGIN, "rounds": {}}), "並びでない"),
        (json.dumps({"pr": ORIGIN, "rounds": [{"round": 1}, {"round": 2}, {"round": 4}]}), "1 つずつ増えていない"),
    ],
)
def test_issue_4850_10_unrecoverable_state_is_set_aside_and_starts_over(tmp_path: Path, content: str, reason: str) -> None:
    """受け入れ条件 10・I5: 進みを復元できない状態ファイルは退避し、空の状態（1 ラウンド目）から始め、理由を注意に載せる。"""
    path = tmp_path / store.STATE_NAME.format(pr=ORIGIN)
    path.write_text(content, encoding="utf-8")
    opened = _open(_layout(tmp_path), ORIGIN)
    assert opened.data == {"pr": ORIGIN} and not path.exists()
    [moved] = tmp_path.glob(f"cross-review-pr{ORIGIN}-state{store.BROKEN_MARK}*.json")
    assert moved.read_text(encoding="utf-8") == content
    [warning] = opened.warnings
    assert reason in warning and moved.name in warning and "1 ラウンド目" in warning


def test_issue_4850_10_readable_state_is_kept(tmp_path: Path) -> None:
    rounds = [{"round": 1, "verdict": "changes_required"}, {"round": 2, "verdict": "converged"}]
    path = _state(tmp_path, rounds=rounds)
    opened = _open(_layout(tmp_path), ORIGIN)
    assert opened.data["rounds"] == rounds and opened.warnings == () and path.is_file()


def test_issue_4850_10_state_that_cannot_be_opened_stops_without_setting_it_aside(tmp_path: Path) -> None:
    """一時的に開けない（`OSError`）状態ファイルは退避せず、前提の欠けで止まる。"""
    path = tmp_path / store.STATE_NAME.format(pr=ORIGIN)
    path.mkdir()
    with pytest.raises(store.StateUnreadable):
        _open(_layout(tmp_path), ORIGIN)
    assert path.is_dir() and not list(tmp_path.glob(f"*{store.BROKEN_MARK}*"))


def test_issue_4850_10_cli_reports_the_set_aside_state_in_warnings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / store.STATE_NAME.format(pr=ORIGIN)).write_text("{", encoding="utf-8")
    code, got = run_cli(capsys, "fix-gate", "--state-dir", str(tmp_path), "--pr", str(ORIGIN))
    assert code == 0 and got["summary"] == "次のラウンドへ進める"
    assert any("退避" in w for w in got["warnings"])


def test_issue_4850_record_current_stopped_between_its_writes_is_completed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """番号の対応のファイルを書いた後、状態ファイルを書く前に止まった更新は、新しい番号で開いたときに直り、注意に載る。"""
    layout = _layout(tmp_path)
    _state(tmp_path)
    real = store.write_locked
    monkeypatch.setattr(store, "write_locked", lambda *a: (_ for _ in ()).throw(OSError("止めた")))
    with store.state_lock(layout, ORIGIN, "state-file") as held:
        with pytest.raises(OSError):
            store.record_current(held, layout, store.open_state(held, layout, ORIGIN).ref, CURRENT)
    monkeypatch.setattr(store, "write_locked", real)
    assert "current_pr" not in store.read_object(tmp_path / store.STATE_NAME.format(pr=ORIGIN))
    opened = _open(layout, CURRENT)
    assert (opened.ref.origin_pr, opened.ref.current_pr) == (ORIGIN, CURRENT)
    assert (opened.data["current_pr"], opened.data[store.CURRENT_SEQ]) == (CURRENT, 1)
    assert any("今の番号の更新が途中で止まっていた" in w for w in opened.warnings)


def test_issue_4850_an_earlier_rewound_number_does_not_move_the_current_one(tmp_path: Path) -> None:
    layout = _layout(tmp_path)
    _state(tmp_path)
    later = CURRENT + 1
    for number in (CURRENT, later):
        with store.state_lock(layout, ORIGIN, "state-file") as held:
            store.record_current(held, layout, store.open_state(held, layout, ORIGIN).ref, number)
    opened = _open(layout, CURRENT)
    assert opened.ref.origin_pr == ORIGIN and opened.data["current_pr"] == later and opened.warnings == ()
