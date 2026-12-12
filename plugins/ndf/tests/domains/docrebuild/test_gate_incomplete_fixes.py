"""`ndf document-rebuild gate` が欠けで止まるときの、直しの保存と作業場所の外に残す記録（#5392 の決定 1・2、受け入れ条件 1・2・4・5）。

git・GitHub・worker は `test_docrebuild_gate` の偽物を使う。コミット・bundle・インデックスは偽物で確かめられないので、一時の実リポジトリを使う。
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ndf.adapters import git
from ndf.adapters.publish import scrub
from ndf.domains.docrebuild import cli, gate_hold, held_fix
from ndf.domains.docrebuild.drive import Precondition
from ndf.domains.records import reading

from .test_docrebuild_gate import (
    BRANCH,
    DESIGN,
    H1,
    PLAN,
    REPO,
    FakeGit,
    FakeHub,
    FakeWorker,
    World,
    _failing_once,
    _fixing,
    release_material,
    state,
)

__all__ = ["state"]  # 状態の保存先を test ごとに分ける autouse の fixture を、この module でも効かせる

REQUIREMENTS = "issues/issue-1-requirements.md"
STRAY = "memo/社外秘の案件.txt"
DOCS = {REQUIREMENTS: "# 要求\n\n要求の段落。\n", DESIGN: "# 設計\n\n第 1 の段落。\n", PLAN: "# 計画\n"}
C1, C2, C3, C4 = (c * 32 for c in "1234")  # 確認の id
RECORD = held_fix.CheckRecord(C1, "design", 7, H1, "/work/x", (DESIGN, "/state/material.md"), (DESIGN,), ("100644 b 0\t" + DESIGN,))

FOUND = held_fix.Outside(C1, "design", 7, "/work/x", (STRAY,))


class UntrackedGit(FakeGit):
    """追跡していないファイル `STRAY` も未コミットの変更に数える git の偽物。"""

    def status_paths(self) -> list[str]:
        return sorted([*super().status_paths(), *([STRAY] if (self.cwd / STRAY).exists() else [])])


def _world(tmp_path: Path) -> World:
    return World(tmp_path, UntrackedGit(tmp_path, DOCS), FakeHub())


def _touch_outside(state_dir: Path) -> None:
    """直してよいファイルの外を 2 件（追跡している計画と、追跡していないファイル）変える。"""
    (state_dir.parent / PLAN).write_text("# 計画を直した\n", encoding="utf-8")
    (state_dir.parent / STRAY).parent.mkdir()
    (state_dir.parent / STRAY).write_text("秘密の差分\n", encoding="utf-8")


SCOPE = held_fix.HeldScope(REPO, "design", 7)


def _held(state: Path, check: str, name: str = "record.json", where: str = "design-7") -> Path:
    return state / "reading-held" / "o__r" / where / check / name


def _records() -> list[held_fix.CheckRecord]:
    return held_fix.records_for(SCOPE)


def _ref(worktree: str = FOUND.worktree) -> Any:
    return held_fix.outside_ref(SCOPE, worktree)


# --- 確認の記録と詳細のファイル ---------------------------------------------------------------------------------


@pytest.mark.parametrize("hold", [None, held_fix.Hold("masked", (DESIGN,))], ids=["no-hold", "hold"])
def test_a_check_record_comes_back_as_written_and_only_the_owner_can_read_it(state: Path, hold: Any) -> None:
    rec = replace(RECORD, hold=hold, withdrawn=hold is not None)
    held_fix.write_check_record(REPO, RECORD)
    held_fix.write_check_record(REPO, rec)  # 書き直しは置き換え
    assert held_fix.read_check_record(SCOPE, C1) == rec and held_fix.read_check_record(SCOPE, C2) is None
    path = _held(state, C1)
    assert list(path.parent.iterdir()) == [path] and stat.S_IMODE(path.stat().st_mode) == 0o600


def test_records_are_chosen_by_repo_pr_and_gate_in_the_order_written(state: Path) -> None:
    assert _records() == []
    others = [replace(RECORD, check=C3, pr=8), replace(RECORD, check=C4, gate="release")]
    for n, rec in enumerate([replace(RECORD, check=C2), RECORD, *others]):
        held_fix.write_check_record(REPO, rec)
        os.utime(_held(state, rec.check, where=f"{rec.gate}-{rec.pr}"), ns=(n, n))
    assert [r.check for r in _records()] == [C2, C1] and held_fix.records_for(SCOPE._replace(repo="o/other")) == []


@pytest.mark.parametrize(
    "change",
    [
        lambda raw: "{",
        lambda raw: "[]",
        lambda raw: json.dumps({k: v for k, v in raw.items() if k != "head"}),
        lambda raw: json.dumps({**raw, "pr": "7"}),
        lambda raw: json.dumps({**raw, "fixable": DESIGN}),
        lambda raw: json.dumps({**raw, "hold": {"kind": "masked"}}),
        lambda raw: json.dumps({**raw, "check": "other"}),
    ],
    ids=["not-json", "not-object", "no-head", "pr-type", "fixable-type", "hold-shape", "other-check"],
)
def test_a_record_of_a_wrong_shape_is_treated_as_absent_and_named(state: Path, change: Any) -> None:
    held_fix.write_check_record(REPO, RECORD)
    path = _held(state, C1)
    path.write_text(change(json.loads(path.read_text(encoding="utf-8"))), encoding="utf-8")
    assert held_fix.read_check_record(SCOPE, C1) is None and _records() == []
    assert held_fix.broken_records(SCOPE) == [C1]
    assert held_fix.broken_records(SCOPE._replace(pr=8)) == held_fix.broken_records(SCOPE._replace(gate="release")) == []


def test_a_file_whose_name_holds_no_check_id_is_not_named(state: Path) -> None:
    """確認の id の形でない名前のファイルは記録として扱わず、名前を返さない（返した id は共有される）。"""
    path = _held(state, "社外秘の案件")
    path.parent.mkdir(parents=True)
    path.write_text("{", encoding="utf-8")
    assert held_fix.broken_records(SCOPE) == [] and _records() == []


def test_a_failure_does_not_name_the_absolute_path(state: Path) -> None:
    """書けない・読めないときの例外の文は、保存先の絶対パスを持たない（停止の理由は共有される）。"""
    _held(state, C1).mkdir(parents=True)
    for act in (lambda: held_fix.write_check_record(REPO, RECORD), _records):
        with pytest.raises(OSError) as got:
            act()
        assert str(state) not in str(got.value)


def test_nothing_is_written_when_the_state_is_inside_a_worktree(state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """リンクをたどった保存先が worktree の中なら、非公開のパスを書かずに止まる。"""
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "repo" / "state").mkdir()
    (state / "link").symlink_to(tmp_path / "repo" / "state")
    monkeypatch.setenv("NDF_MVV_STATE_DIR", str(state / "link"))
    for write in (lambda: held_fix.write_check_record(REPO, RECORD), lambda: held_fix.write_outside(REPO, FOUND)):
        with pytest.raises(OSError, match="NDF_MVV_STATE_DIR") as got:
            write()
        assert str(tmp_path) not in str(got.value)
    assert list((tmp_path / "repo" / "state").iterdir()) == []


@pytest.mark.parametrize("where", ["reading-held", "reading-held/o__r/design-7", f"reading-held/o__r/design-7/{C1}"])
def test_nothing_is_written_when_a_directory_below_the_state_is_a_worktree(state: Path, where: str) -> None:
    """保存先そのものは worktree の外でも、その下の書き込み先が別の worktree の中なら書かない。"""
    (state / where / ".git").mkdir(parents=True)
    for write in (lambda: held_fix.write_check_record(REPO, RECORD), lambda: held_fix.write_outside(REPO, FOUND)):
        with pytest.raises(OSError, match="NDF_MVV_STATE_DIR") as got:
            write()
        assert str(state) not in str(got.value)
    assert not [p for p in state.rglob("*") if p.is_file()]


def test_the_worktree_is_looked_for_above_the_opened_directory_not_its_path(
    state: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """開いた後に worktree の中へ移された書き込み先は、元のパスに別のディレクトリがあっても断る。"""
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    moved = tmp_path / "repo" / "state"

    def move(wd: Any) -> None:
        state.rename(moved)
        state.mkdir()

    monkeypatch.setattr(held_fix.worker_paths, "check_unshared", move)
    with pytest.raises(OSError, match="NDF_MVV_STATE_DIR"):
        held_fix.write_outside(REPO, FOUND)
    assert not [p for p in (*state.rglob("*"), *moved.rglob("*")) if p.is_file()]


def _open_to_others(state: Path) -> None:
    state.chmod(0o777)


def _linked_check(state: Path) -> None:
    path = _held(state, C1).parent
    path.rename(state / "elsewhere")
    path.symlink_to(state / "elsewhere")


def _file_open_to_others(state: Path) -> None:
    _held(state, C1, "outside-paths.json").chmod(0o666)


@pytest.mark.parametrize("change", [_open_to_others, _linked_check, _file_open_to_others])
def test_a_detail_that_others_could_have_put_is_not_used(state: Path, change: Any) -> None:
    """ほかの利用者が差し替えられる場所・リンクの先・ほかの利用者が書けるファイルの詳細は、確認の結果として案内しない。"""
    held_fix.write_outside(REPO, FOUND)
    change(state)
    with pytest.raises(OSError) as got:
        _ref()
    assert str(state) not in str(got.value)


def test_nothing_is_written_where_others_can_replace_it(state: Path) -> None:
    state.chmod(0o777)
    with pytest.raises(OSError):
        held_fix.write_outside(REPO, FOUND)
    assert not list(state.rglob("outside-paths.json"))


def test_the_reference_is_the_last_detail_of_the_same_pr_gate_and_worktree(state: Path) -> None:
    """確認の記録が無くても、詳細のファイルだけから引く。別の PR・作業場所の詳細と、形の違う詳細は指さない。"""
    last = FOUND._replace(check=C2)
    for n, found in enumerate([FOUND, last, FOUND._replace(check=C3, pr=8)]):
        os.utime(state / held_fix.write_outside(REPO, found), ns=(n, n))
    (state / held_fix.write_outside(REPO, FOUND._replace(check=C4))).write_text(json.dumps({"check": C4}), encoding="utf-8")
    assert _ref() == last and _ref("/work/y") is None and held_fix.outside_ref(SCOPE._replace(gate="release"), "/work/x") is None


def test_files_under_the_state_dir_of_the_check_are_neither_used_nor_changed(tmp_path: Path) -> None:
    """利用者もファイルを置ける確認の `--state-dir` には書かず、そこにある記録と詳細のコピーも使わない。"""
    w = _world(tmp_path)
    copy = tmp_path / "state" / C1 / "outside-paths.json"
    copy.parent.mkdir(parents=True)
    copy.write_text(json.dumps({**FOUND._asdict(), "worktree": str(tmp_path)}), encoding="utf-8")
    before = copy.read_bytes()
    w.run(FakeWorker(edit=_touch_outside))
    (rec,) = _records()
    assert _ref(str(tmp_path)).check == rec.check != C1
    assert copy.read_bytes() == before and not list((tmp_path / "state").rglob("record.json"))


# --- 範囲の外の変更（決定 2） -------------------------------------------------------------------------------------


def test_outside_changes_stay_and_their_paths_are_only_in_the_detail_file(tmp_path: Path, state: Path) -> None:
    """決定 2: 範囲の外の変更は同じ中身で残り、共有される結果には件数・確認の id・相対名だけが載る。"""
    w = _world(tmp_path)
    got = w.run(FakeWorker(edit=_touch_outside))
    assert got["cause"]["kind"] == "incomplete" and w.git.head == H1 and w.git.pushed == []
    assert (tmp_path / STRAY).read_text(encoding="utf-8") == "秘密の差分\n"
    assert (tmp_path / PLAN).read_text(encoding="utf-8") == "# 計画を直した\n"
    (rec,) = _records()
    assert (rec.head, rec.worktree, rec.candidates) == (H1, str(tmp_path), ())
    (gap,) = got["gaps"]
    assert (
        (gap["kind"], gap["name"]) == ("outside", f"reading-held/o__r/design-7/{rec.check}/outside-paths.json")
        and "2 件" in gap["reason"]
        and rec.check in gap["reason"]
    )
    assert all(part in got["cause"]["detail"] for part in ("2 件", rec.check, gap["name"]))
    shared = json.dumps(got, ensure_ascii=False)
    assert not any(hidden in shared for hidden in (PLAN, STRAY, str(tmp_path), "秘密の差分"))
    detail = (state / gap["name"]).read_text(encoding="utf-8")
    assert (
        json.loads(detail) == {"check": rec.check, "gate": "design", "pr": 7, "worktree": str(tmp_path), "paths": [PLAN, STRAY]}
        and STRAY in detail
        and "秘密の差分" not in detail
    )
    assert cli.adopt(got)[0] == got


def test_no_detail_file_without_outside_changes(tmp_path: Path) -> None:
    w = _world(tmp_path)
    got = w.run(FakeWorker(_failing_once(DESIGN, "第 1 の段落。")))
    assert [g["kind"] for g in got["gaps"]] == ["reader"], got
    (rec,) = _records()
    assert _ref(str(tmp_path)) is None and rec.candidates == ()


def test_a_retry_stopped_by_outside_changes_points_at_the_detail_file(tmp_path: Path, state: Path) -> None:
    """決定 2（外だけ）: `retry` の `same_tree` の停止の理由に、確認の記録が指す詳細の参照が載る。形の違う記録は warnings に載る。"""
    w = _world(tmp_path)
    w.run(FakeWorker(edit=_touch_outside))
    (rec,) = _records()
    held_fix.write_check_record(REPO, RECORD)
    _held(state, C1).write_text("{", encoding="utf-8")
    worker = FakeWorker()
    got = w.run(worker)
    assert got["cause"]["kind"] == "precondition" and worker.calls == 0
    assert all(
        part in got["cause"]["detail"]
        for part in ("変更が残っている", f"reading-held/o__r/design-7/{rec.check}/outside-paths.json", "2 件")
    )
    assert not any(hidden in json.dumps(got, ensure_ascii=False) for hidden in (PLAN, STRAY, str(tmp_path)))
    assert len(got["warnings"]) == 1 and C1 in got["warnings"][0]
    assert cli.adopt(got)[0] == got


def test_a_failed_save_tells_that_the_changes_remain(tmp_path: Path, state: Path) -> None:
    """詳細を保存できずに止まった回は、変更が残っていることと片付けてから実行し直すことを伝える。片付けずに実行し直すと止まる。"""
    w = _world(tmp_path)

    def touch_then_break(state_dir: Path) -> None:
        _touch_outside(state_dir)
        shutil.rmtree(state / "reading-held")
        (state / "reading-held").write_text("", encoding="utf-8")  # 保存先のディレクトリを作れない

    got = w.run(FakeWorker(edit=touch_then_break))
    assert got["cause"]["kind"] == "precondition"
    assert all(part in got["cause"]["detail"] for part in ("2 件", "残っている", "git diff-files --name-only"))
    assert not any(hidden in json.dumps(got, ensure_ascii=False) for hidden in (PLAN, STRAY, str(tmp_path)))
    (state / "reading-held").unlink()
    worker = FakeWorker()
    assert "変更が残っている（2 件）" in w.run(worker)["cause"]["detail"] and worker.calls == 0


def test_the_worker_is_not_started_when_the_record_cannot_be_written(tmp_path: Path, state: Path) -> None:
    """次の確認が検査していない直しを git に読ませないための記録を、worker が文書を直す前に確保する。"""
    (state / "reading-held").write_text("", encoding="utf-8")
    worker = FakeWorker()
    assert _world(tmp_path).run(worker)["cause"]["kind"] == "precondition" and worker.calls == 0


def test_the_record_made_for_the_worker_is_dropped_when_nothing_was_fixed(tmp_path: Path, state: Path) -> None:
    assert _world(tmp_path).run(FakeWorker())["status"] == "ok"
    assert _records() == [] and not list(state.glob("reading-held/*/*/*"))


def test_a_failed_save_at_the_release_gate_tells_that_a_retry_does_not_stop(tmp_path: Path, state: Path) -> None:
    """リリースの確認は、片付けずに実行し直すと残った変更で止まらない。詳細を保存できずに止まった回の文で、それを伝える。"""
    w = _world(tmp_path)
    material = tmp_path / "material.md"
    material.write_text(release_material(), encoding="utf-8")
    (state / "reading-held").write_text("", encoding="utf-8")
    got = w.run(FakeWorker(edit=_touch_outside), "release", pr=7, material=material)
    assert got["cause"]["kind"] == "precondition"
    assert all(part in got["cause"]["detail"] for part in ("2 件", "git diff-files --name-only", "止まらずに進む"))
    worker = FakeWorker()
    again = w.run(worker, "release", pr=7, material=material)
    assert worker.calls == 1 and "直してよいファイルの外" not in json.dumps(again, ensure_ascii=False)


def test_a_retry_counts_only_the_outside_changes_that_remain(tmp_path: Path) -> None:
    """解消した変更は数えない。詳細のファイルの変更がどれも残っていなければ、参照を載せない。"""
    w = _world(tmp_path)
    w.run(FakeWorker(edit=_touch_outside))
    (tmp_path / STRAY).unlink()
    assert "1 件残っている" in w.run(FakeWorker())["cause"]["detail"]
    (tmp_path / PLAN).write_text(DOCS[PLAN], encoding="utf-8")
    (tmp_path / DESIGN).write_text("# 人が直した\n", encoding="utf-8")
    got = w.run(FakeWorker())
    assert "変更が残っている（1 件）" in got["cause"]["detail"] and "outside-paths" not in got["cause"]["detail"]


def test_a_dirty_tree_without_a_record_stops_as_before(tmp_path: Path) -> None:
    w = _world(tmp_path)
    (tmp_path / PLAN).write_text("# 人が直した\n", encoding="utf-8")
    got = w.run(FakeWorker())
    assert got["cause"]["detail"] == f"作業場所の HEAD {H1} が PR の head {H1} と違うか、変更が残っている（1 件）" and "warnings" not in got


def test_a_release_gate_leaves_no_check_record(tmp_path: Path) -> None:
    """リリースの確認は欠けをそのまま返し、設計の確認が引く記録を残さない（範囲の外のパスは同じく結果に載せない）。"""
    w = _world(tmp_path)
    material = tmp_path / "material.md"
    material.write_text(release_material(), encoding="utf-8")
    got = w.run(FakeWorker(edit=_touch_outside), "release", pr=7, material=material)
    assert got["cause"]["kind"] == "incomplete" and [g["kind"] for g in got["gaps"]] == ["outside"], got
    assert held_fix.records_for(SCOPE._replace(gate="release")) == [] and PLAN not in json.dumps(got, ensure_ascii=False)
    assert w.git.pushed == [] and w.git.head == H1 and reading.doc_rows() == []


# --- 直してよいファイルの扱いが指示と検査でそろう（受け入れ条件 4） --------------------------------------------------


def test_the_requirements_are_fixable_both_in_the_prompt_and_in_the_gap_check(tmp_path: Path) -> None:
    w = _world(tmp_path)
    worker = FakeWorker(_failing_once(REQUIREMENTS, "要求の段落。"))
    got = w.run(worker)
    assert f"- `{REQUIREMENTS}`" in worker.prompts[0].splitlines()
    assert got["cause"]["kind"] == "incomplete"
    assert [(g["name"], "2 回の確かめ" in g["reason"]) for g in got["gaps"]] == [(REQUIREMENTS, True)], got


# ---- 公開前の検査（決定 1 の手順 2）。変換と共有のオブジェクトストアは偽物で確かめられないので、一時の実リポジトリを使う

KNOWN_URL = "https://docs.example.com/guide"
HEAD_DOC = f"# 設計\n\n手順は {KNOWN_URL} にある。\n"


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, check=True)
    return done.stdout.decode()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`doc.md` を 1 回コミットしたリポジトリと、その隣の空の `scratch`。利用者の git の設定は読まない。"""
    (tmp_path / "scratch").mkdir()
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q")
    (path / "doc.md").write_bytes(HEAD_DOC.encode())
    _git(path, "add", "doc.md")
    _git(path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "first")
    return path


def _masking(texts: Any) -> list[str]:
    return [scrub(text, False, secrets=[]).text for text in texts]


def _raw(repo: Path, *paths: str) -> dict[str, bytes]:
    return {path: (repo / path).read_bytes() for path in paths}


def _check(repo: Path, text: str, known: tuple[str, ...] = (HEAD_DOC,), guard: Any = _masking, others: tuple[str, ...] = ()) -> Any:
    (repo / "doc.md").write_bytes(text.encode())
    scratch = repo.parent / "scratch"
    before = {path: HEAD_DOC.encode() if path == "doc.md" else None for path in ("doc.md", *others)}
    got = held_fix.public_check(held_fix.find_places(git.Git(repo)), scratch, _raw(repo, "doc.md", *others), before, known, guard)
    assert list(scratch.iterdir()) == []  # 一時のオブジェクトストアと一時ファイルは残らない
    return got


def _stored(repo: Path, content: bytes) -> bool:
    """`content` の blob が共有のオブジェクトストアにあるか。"""
    args = ["git", "hash-object", "--no-filters", "--stdin"]
    blob = subprocess.run(args, cwd=repo, input=content, capture_output=True, check=True).stdout.decode().strip()
    return subprocess.run(["git", "cat-file", "-e", blob], cwd=repo, capture_output=True, check=False).returncode == 0


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ("接続先は db.internal.example.net である。", "new_identifier"),
        ("clone は https://user:hunter2pass@example.com/x から。", "masked"),
    ],
)
def test_public_check_holds_without_writing_to_the_shared_store(repo: Path, line: str, kind: str) -> None:
    """中身を別のストアへ写すフィルタ（Git LFS など）も、保留にする中身では起動しない。"""
    copied = repo.parent / "filter-store"
    _git(repo, "config", "filter.store.clean", f"tee '{copied}'")
    (repo / ".git" / "info" / "attributes").write_text("doc.md filter=store\n", encoding="utf-8")
    text = f"{HEAD_DOC}{line}\n"
    assert _check(repo, text) == ({}, held_fix.Hold(kind, ("doc.md",)))
    assert not copied.exists()
    assert not _stored(repo, text.encode())


@pytest.mark.parametrize("link", ["docs/doc.md", "docs"])
def test_a_document_reached_through_a_link_is_not_read(tmp_path: Path, link: str) -> None:
    """候補か親のディレクトリがリンクなら、リンク先を読まずに、読めない理由を返す。"""
    outside, root = tmp_path / "outside", tmp_path / "repo"
    (outside / "docs").mkdir(parents=True)
    (outside / "docs" / "doc.md").write_text("利用者のファイル\n", encoding="utf-8")
    (root / link).parent.mkdir(parents=True)
    (root / link).symlink_to(outside / link)
    got = held_fix.read_docs(root, ["docs/doc.md"]).contents["docs/doc.md"]
    assert isinstance(got, Precondition) and "symlink" in got.detail and str(tmp_path) not in got.detail


def test_a_worktree_named_by_a_link_that_others_can_replace_is_not_opened(tmp_path: Path) -> None:
    shared, theirs = tmp_path / "shared", tmp_path / "theirs"
    shared.mkdir()
    shared.chmod(0o777)
    theirs.mkdir()
    (theirs / "doc.md").write_text("別の場所の文書\n", encoding="utf-8")
    (shared / "work").symlink_to(theirs)
    with pytest.raises(Precondition, match="symlink"):
        held_fix.read_docs(shared / "work", ["doc.md"])


def test_a_worktree_replaced_while_the_worker_runs_is_not_read(tmp_path: Path) -> None:
    root = tmp_path / "work"
    root.mkdir()
    before = held_fix.read_docs(root, [])
    root.rename(tmp_path / "moved")
    root.mkdir()
    with pytest.raises(Precondition, match="差し替わった"):
        held_fix.read_docs(root, [], before.root)


@pytest.mark.parametrize(
    ("line", "known"),
    [
        (f"詳しくは {KNOWN_URL} を読む。", (HEAD_DOC,)),
        ("接続先は db.internal.example.net である。", (HEAD_DOC, "- db.internal.example.net へ接続する\n")),
    ],
)
def test_public_check_passes_identifiers_already_public(repo: Path, line: str, known: tuple[str, ...]) -> None:
    text = f"{HEAD_DOC}{line}\n"
    blobs, hold = _check(repo, text, known)
    assert hold is None
    assert _git(repo, "cat-file", "blob", blobs["doc.md"]) == text


@pytest.mark.parametrize("setting", ["autocrlf", "clean"])
def test_public_check_inspects_the_converted_blob(repo: Path, setting: str) -> None:
    """決定 1 の手順 2: 通常の `git add` と同じ変換の後の中身を検査し、同じ blob を書く。フィルタが中身を変えるなら、変える前も検査する。

    フィルタの名前が、属性の指定が無いことを表す git の出力（`unspecified`）と同じでも変換する。"""
    others: tuple[str, ...] = ()
    if setting == "autocrlf":
        _git(repo, "config", "core.autocrlf", "true")
        written, converted = f"{HEAD_DOC}追記。\n".replace("\n", "\r\n"), f"{HEAD_DOC}追記。\n"
        inspected = [converted]
    else:
        _git(repo, "config", "filter.unspecified.clean", "sed s/draft/final/")
        (repo / ".git" / "info" / "attributes").write_text("doc.md filter=unspecified\n", encoding="utf-8")
        written, converted = f"{HEAD_DOC}draft\n", f"{HEAD_DOC}final\n"
        others = ("other.md",)  # 2 件以上なら、変換の要否を属性で見分ける
        (repo / "other.md").write_text("ほかの文書\n", encoding="utf-8")
        inspected = [written, "ほかの文書\n", converted]
    seen: list[str] = []

    def guard(texts: Any) -> list[str]:
        seen.extend(texts)
        return list(texts)

    blobs, hold = _check(repo, written, guard=guard, others=others)
    assert (hold, seen) == (None, inspected)
    assert _git(repo, "cat-file", "blob", blobs["doc.md"]) == converted
    assert _git(repo, "ls-files", "-s").split()[1] != blobs["doc.md"]  # インデックスは動かさない


def test_public_check_writes_nothing_when_the_visibility_cannot_be_read(repo: Path) -> None:
    def guard(texts: Any) -> list[str]:
        raise Precondition("照会できない")

    text = f"{HEAD_DOC}追記。\n"
    with pytest.raises(Precondition):
        _check(repo, text, guard=guard)
    assert not _stored(repo, text.encode())
    assert list((repo.parent / "scratch").iterdir()) == []


# --- 欠けで止まる前の直しの保存（決定 1、受け入れ条件 1・2）。コミットと push は偽物で確かめられないので、一時の実リポジトリを使う

FIRST_DOC = f"# 設計\n\n第 1 の段落。\n\n手順は {KNOWN_URL} にある。\n"
FIXED_DOC = f"# 設計\n\n第 1 の段落を読み手役の指摘で直した。\n\n手順は {KNOWN_URL} にある。\n"
REQUIRED_HOST = "db.internal.example.net"


class LocalGit(git.Git):
    """手元の bare をリモートに持つ実リポジトリの git。GitHub の owner/name だけを決める。"""

    def remote_repo(self, remote: Any = None) -> str:
        return REPO


def _commit_all(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)


@pytest.fixture
def real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """設計 PR のブランチ `BRANCH` をチェックアウトした実リポジトリと、その bare のリモート。"""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
        _git(work, "config", key, value)
    (work / ".git" / "info" / "exclude").write_text("state/\n", encoding="utf-8")
    (work / "issues").mkdir()
    (work / REQUIREMENTS).write_text(f"# 要求\n\n接続先は {REQUIRED_HOST} である。\n", encoding="utf-8")
    _commit_all(work, "first")
    _git(work, "push", "-q", "origin", "HEAD:main")
    _git(work, "switch", "-qc", BRANCH)
    (work / DESIGN).write_text(FIRST_DOC, encoding="utf-8")
    (work / PLAN).write_text("# 計画\n", encoding="utf-8")
    _commit_all(work, "design")
    _git(work, "push", "-q", "-u", "origin", BRANCH)
    return World(work, LocalGit(work), FakeHub(head=_head(work)))  # type: ignore[arg-type]


def _head(repo: Path, ref: str = "HEAD") -> str:
    return _git(repo, "rev-parse", ref).strip()


def _head_blob(repo: Path, path: str) -> str:
    return _git(repo, "rev-parse", f"HEAD:{path}").strip()


def _pr_head(w: World) -> str:
    """PR の head のブランチの、リモートの今の先頭。"""
    return _head(w.cwd.parent / "origin.git", f"refs/heads/{BRANCH}")


def _gap_after_editing(text: str, path: str = DESIGN, *also: str) -> FakeWorker:
    """`path` を `text` に直し（`also` のファイルも変え）、`path` の 2 回目の確かめを書かずに終える worker。"""

    def edit(state_dir: Path) -> None:
        (state_dir.parent / path).write_text(text, encoding="utf-8")
        for other in also:
            (state_dir.parent / other).write_text("範囲の外の変更\n", encoding="utf-8")

    return FakeWorker(_failing_once(path, "第 1 の段落"), edit=edit)


def test_no_uncommitted_fix_is_left_after_a_stop_for_a_gap(real: World) -> None:
    """受け入れ条件 1: worker が直した文書は、欠けで止まった後の作業場所に未コミットで残らない。"""
    got = real.run(_gap_after_editing(FIXED_DOC))
    assert got["cause"]["kind"] == "incomplete", got
    assert real.git.status_paths() == []

    (rec,) = _records()
    assert rec.candidates == (DESIGN,)


def _pending() -> Any:
    return reading.pending_review(reading.doc_rows(), REPO, BRANCH)


def _owners(state: Path) -> list[Path]:
    """残っている、インデックスのロックの所有の記録。ロックを取る処理の排他のファイル（`*.lock`）は残すものなので数えない。"""
    return list(state.glob("reading-index-locks/*/*.json"))


def _bundles(state: Path) -> list[Path]:
    return sorted(state.glob("reading-held/*/design-7/*/fixes.bundle"))


@pytest.mark.parametrize("outside", [False, True], ids=["docs-only", "with-outside"])
def test_the_fix_is_kept_as_a_commit_and_sent_to_the_design_pr(real: World, state: Path, outside: bool) -> None:
    """受け入れ条件 2: 直した中身はコミットになって設計 PR へ届き、行と bundle が残る。CI は待たない。範囲の外の変更は送らない。"""
    old = _head(real.cwd)
    got = real.run(_gap_after_editing(FIXED_DOC, DESIGN, *([PLAN] if outside else [])))
    assert got["cause"]["kind"] == "incomplete", got
    commit = _head(real.cwd)
    (rec,) = _records()
    assert _head(real.cwd, "HEAD~1") == old and _pr_head(real) == commit and commit in got["cause"]["detail"]
    assert _git(real.cwd, "show", f"{commit}:{DESIGN}") == FIXED_DOC
    assert _git(real.cwd, "diff", "--name-only", old, commit).split() == [DESIGN]
    assert f"NDF-Reading-Check: {rec.check}" in _git(real.cwd, "log", "-1", "--format=%B").splitlines()
    assert real.git.status_paths() == ([PLAN] if outside else [])
    assert real.ci == [] and not (real.cwd / ".git" / "index.lock").exists()
    assert not list((real.cwd / "state").glob("hold-*")) and _owners(state) == []
    row = _pending()
    assert (row["commit"], row["pr"], row["gate"], row["docs"]) == (commit, 7, "design", [DESIGN])
    (bundle,) = _bundles(state)
    assert stat.S_IMODE(bundle.stat().st_mode) == 0o600
    fresh = real.cwd.parent / "fresh"  # マージ先だけを持つ clone でも、bundle から直しを読み出せる
    _git(real.cwd.parent, "clone", "-q", "--single-branch", "-b", "main", str(real.cwd.parent / "origin.git"), str(fresh))
    _git(fresh, "fetch", "-q", str(bundle), "HEAD")
    assert _head(fresh, "FETCH_HEAD") == commit
    if not outside:
        real.hub.head = commit
        worker = FakeWorker()
        again = real.run(worker)
        assert again["outputs"]["review_again"]["commit"] == commit and worker.calls == 0, again


def _edit_material(state_dir: Path) -> None:
    path = state_dir / "material.md"
    path.write_text(path.read_text(encoding="utf-8") + "\n読み手役の指摘で足した行。\n", encoding="utf-8")


@pytest.mark.parametrize("edit", [None, _edit_material], ids=["nothing", "material-only"])
def test_no_commit_is_made_without_a_fixed_document(real: World, state: Path, edit: Any) -> None:
    """文書の直しが無い欠けは、コミットも行も作らず、やり直しは読み手役へ進む。"""
    old = _head(real.cwd)
    got = real.run(FakeWorker(_failing_once(DESIGN, "第 1 の段落"), edit=edit))
    assert got["cause"]["kind"] == "incomplete", got
    assert _head(real.cwd) == old == _pr_head(real) and _pending() is None and _bundles(state) == []
    assert [r.candidates for r in _records()] == [()]
    worker = FakeWorker()
    assert real.run(worker)["status"] == "ok" and worker.calls == 1


@pytest.mark.parametrize(
    ("line", "kind", "value"),
    [
        ("接続先は db.prod.example.net である。", "new_identifier", "db.prod.example.net"),
        ("clone は https://user:hunter2pass@example.com/x から。", "masked", "hunter2pass"),
    ],
    ids=["new-identifier", "masked"],
)
def test_a_fix_that_must_not_be_published_stays_only_in_the_worktree(real: World, state: Path, line: str, kind: str, value: str) -> None:
    """決定 1 の手順 2: 公開前の検査で保留にした直しは、コミットも push もせず、値を結果に載せない。"""
    old = _head(real.cwd)
    text = f"{FIXED_DOC}\n{line}\n"
    got = real.run(_gap_after_editing(text))
    assert got["cause"]["kind"] == "incomplete", got
    assert kind in got["cause"]["detail"] and DESIGN in got["cause"]["detail"]
    assert value not in json.dumps(got, ensure_ascii=False)
    assert _head(real.cwd) == old == _pr_head(real) and (real.cwd / DESIGN).read_text(encoding="utf-8") == text
    assert _pending() is None and _bundles(state) == []
    (rec,) = _records()
    assert rec.hold == held_fix.Hold(kind, (DESIGN,))


def test_a_held_fix_never_reaches_a_filter_that_copies_the_content(real: World) -> None:
    """中身を別のストアへ写すフィルタ（Git LFS など）の対象の文書でも、公開前の検査で保留にした直しは写らない。"""
    copied = real.cwd.parent / "filter-store"
    _git(real.cwd, "config", "filter.store.clean", f"tee -a '{copied}'")
    (real.cwd / ".git" / "info" / "attributes").write_text("*.md filter=store\n", encoding="utf-8")
    got = real.run(_gap_after_editing(f"{FIXED_DOC}\nclone は https://user:hunter2pass@example.com/x から。\n"))
    assert got["cause"]["kind"] == "incomplete" and "masked" in got["cause"]["detail"], got
    assert not copied.exists() or "hunter2pass" not in copied.read_text(encoding="utf-8")


def _fix(text: str) -> Any:
    return lambda state_dir: (state_dir.parent / DESIGN).write_text(text, encoding="utf-8")


def test_a_reported_fix_without_a_gap_is_committed_from_the_checked_content(real: World) -> None:
    """欠けの無い回は、公開前の検査を通った blob を記録とコミットの両方に使い、作業場所に変更もロックの記録も残さない。"""
    old = _head(real.cwd)
    real.hub.on_fetch = lambda hub: setattr(hub, "head", _head(real.cwd))
    got = real.run(FakeWorker(_fixing, edit=_fix(FIXED_DOC)))
    assert got["status"] == "ok" and got["outputs"]["review_again"]["commit"] == _head(real.cwd) == _pr_head(real), got
    assert _head(real.cwd, "HEAD~1") == old and _git(real.cwd, "show", f"HEAD:{DESIGN}") == FIXED_DOC
    rows = [r["hash"] for r in reading.doc_rows() if r["kind"] == "read" and r["name"] == DESIGN]
    assert rows[-1] == _head_blob(real.cwd, DESIGN) and real.git.status_paths() == []


def test_a_secret_in_a_reported_fix_without_a_gap_is_not_published(real: World) -> None:
    """報告のハッシュが文書と合っていても、公開前の検査で保留になる直しは、コミットせず、フィルタにも渡さない。"""
    copied = real.cwd.parent / "filter-store"
    _git(real.cwd, "config", "filter.store.clean", f"tee -a '{copied}'")
    (real.cwd / ".git" / "info" / "attributes").write_text("*.md filter=store\n", encoding="utf-8")
    old = _head(real.cwd)
    got = real.run(FakeWorker(_fixing, edit=_fix(f"{FIXED_DOC}\nclone は https://user:hunter2pass@example.com/x から。\n")))
    assert got["cause"]["kind"] == "incomplete" and [(g["kind"], g["name"]) for g in got["gaps"]] == [("masked", DESIGN)], got
    assert "hunter2pass" not in json.dumps(got, ensure_ascii=False) and _head(real.cwd) == old == _pr_head(real)
    assert not copied.exists() or "hunter2pass" not in copied.read_text(encoding="utf-8")
    assert [r.hold for r in _records()] == [held_fix.Hold("masked", (DESIGN,))]


@pytest.mark.parametrize("status", ["ok", "stopped"])
def test_a_retry_does_not_show_an_unchecked_fix_to_git(real: World, status: str) -> None:
    """保留にした直しと、worker が途中で止まった回の直しは、やり直しの作業場所の確かめでもフィルタに渡さない。変更が残ることは伝える。"""
    copied = real.cwd.parent / "filter-store"
    _git(real.cwd, "config", "filter.store.clean", f"tee -a '{copied}'")
    (real.cwd / ".git" / "info" / "attributes").write_text("*.md filter=store\n", encoding="utf-8")
    real.run(FakeWorker(_fixing, edit=_fix(f"{FIXED_DOC}\nclone は https://user:hunter2pass@example.com/x から。\n"), status=status))
    worker = FakeWorker()
    got = real.run(worker)
    assert "変更が残っている（1 件）" in got["cause"]["detail"] and worker.calls == 0, got
    assert not copied.exists() or "hunter2pass" not in copied.read_text(encoding="utf-8")
    assert [r.withdrawn for r in _records()] == [status != "ok"]
    (real.cwd / DESIGN).write_text(FIRST_DOC, encoding="utf-8")
    assert real.run(FakeWorker())["status"] == "ok"  # 元の中身に戻せば、変更は残っていない


def _hook(work: Path, name: str, script: str) -> None:
    path = work / ".git" / "hooks" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    path.chmod(0o755)


@pytest.mark.parametrize(
    ("name", "script"),
    [
        ("pre-commit", "! git diff --cached | grep -q 読み手役の指摘で直した"),
        ("commit-msg", '! grep -q NDF-Reading-Check "$1"'),
        ("pre-commit", f"echo x > extra.md && git add extra.md && git rm -q --cached {PLAN}"),
        ("commit-msg", 'echo "host db.prod.example.net" >> "$1"'),
        ("commit-msg", 'sed -i.bak "s/NDF-Reading-Check: /NDF-Reading-Check:/" "$1"'),
    ],
    ids=["content", "message", "rewrites-index", "adds-identifier", "breaks-trailer"],
)
def test_a_fix_refused_by_a_commit_hook_is_not_sent(real: World, name: str, script: str) -> None:
    """プロジェクトのフックが拒んだ直しと、フックが中身を書き換えた直しは、コミットも push もせず、作業場所に残す。

    フックがメッセージに未公開の識別子を足したときと、確認の id の行を変えたときも同じである。"""
    old = _head(real.cwd)
    _hook(real.cwd, name, script)
    got = real.run(FakeWorker(_fixing, edit=_fix(FIXED_DOC)))
    assert got["cause"]["kind"] == "precondition" and name in got["cause"]["detail"], got
    assert "db.prod.example.net" not in json.dumps(got, ensure_ascii=False)
    assert _head(real.cwd) == old == _pr_head(real) and (real.cwd / DESIGN).read_text(encoding="utf-8") == FIXED_DOC


def test_a_hook_sees_the_checked_tree_and_the_ignored_tools_but_not_the_other_changes(real: World) -> None:
    """候補の外の文書に検査していない変更が残っていても、フックの中の `git status` はそれをフィルタに渡さない。

    管理から外したコマンドは使え、`#!` の無いフックも動き、フックが足した作者の `Signed-off-by` の行はコミットに残る。"""
    copied = real.cwd.parent / "filter-store"
    _git(real.cwd, "config", "filter.store.clean", f"tee -a '{copied}'")
    with (real.cwd / ".git" / "info" / "exclude").open("a", encoding="utf-8") as excluded:
        excluded.write("node_modules/\n")
    _hook(real.cwd, "pre-commit", "node_modules/tool && grep -q 読み手役の指摘で直した " + DESIGN + " && git status && git diff")
    _hook(real.cwd, "commit-msg", 'echo "Signed-off-by: t <t@example.com>" >> "$1"')
    hook = real.cwd / ".git" / "hooks" / "commit-msg"
    hook.write_text(hook.read_text(encoding="utf-8").removeprefix("#!/bin/sh\n"), encoding="utf-8")

    def edit(state_dir: Path) -> None:
        (real.cwd / "node_modules").mkdir()
        (real.cwd / "node_modules" / "tool").write_text("#!/bin/sh\n", encoding="utf-8")
        (real.cwd / "node_modules" / "tool").chmod(0o755)
        (real.cwd / DESIGN).write_text(FIXED_DOC, encoding="utf-8")

    seen = gate_hold.DocState.places

    def leave_a_secret(self: Any, run: Any) -> Any:  # 範囲の外の変更を調べ終えた後、フックを起動する前に変更が残る形を作る
        (real.cwd / PLAN).write_text("hunter2pass\n", encoding="utf-8")
        (real.cwd / ".git" / "info" / "attributes").write_text("*.md filter=store\n", encoding="utf-8")
        return seen(self, run)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(gate_hold.DocState, "places", leave_a_secret)
        got = real.run(FakeWorker(_failing_once(DESIGN, "第 1 の段落"), edit=edit))
    assert got["cause"]["kind"] == "incomplete" and "送った" in got["cause"]["detail"], got
    assert "hunter2pass" not in copied.read_text(encoding="utf-8")
    assert "Signed-off-by: t <t@example.com>" in _git(real.cwd, "log", "-1", "--format=%B").splitlines()


def test_a_held_fix_left_behind_a_commit_of_the_user_is_not_shown_to_git(real: World) -> None:
    """保留した中身を作業ファイルに残したまま、利用者がステージした中身をコミットしても、次の確認はその中身をフィルタに渡さない。

    作業ファイルをコミットの中身に戻せば、変更は残っていない。"""
    copied = real.cwd.parent / "filter-store"
    _git(real.cwd, "config", "filter.store.clean", f"tee -a '{copied}'")
    held = f"{FIXED_DOC}\nclone は https://user:hunter2pass@example.com/x から。\n"
    real.run(FakeWorker(_fixing, edit=_fix(held)))
    (real.cwd / DESIGN).write_text(FIXED_DOC, encoding="utf-8")
    _commit_all(real.cwd, "利用者が直した")
    (real.cwd / DESIGN).write_text(held, encoding="utf-8")
    (real.cwd / ".git" / "info" / "attributes").write_text("*.md filter=store\n", encoding="utf-8")
    real.hub.head = _head(real.cwd)
    worker = FakeWorker()
    got = real.run(worker)
    assert "変更が残っている（1 件）" in got["cause"]["detail"] and worker.calls == 0, got
    assert not copied.exists() or "hunter2pass" not in copied.read_text(encoding="utf-8")
    (real.cwd / DESIGN).write_text(FIXED_DOC, encoding="utf-8")
    assert real.run(FakeWorker())["status"] == "ok"


def test_the_same_record_is_not_written_twice(real: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """確認の記録を書くのは、worker を起動する前と、直した文書が決まった後の 2 回だけである。"""
    written, write = [], held_fix.write_check_record

    def count(repo: str, rec: held_fix.CheckRecord) -> None:
        written.append(rec.withdrawn)
        write(repo, rec)

    monkeypatch.setattr(held_fix, "write_check_record", count)
    real.run(_gap_after_editing(FIXED_DOC))
    assert written == [True, False]


def test_a_fix_without_a_gap_is_made_from_the_tree_already_read(real: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """候補のモードと blob は、始めに読んだ tree の結果を使い回し、コミットのために読み直さない。"""
    monkeypatch.setattr(git.Git, "tree_entries", _fail)
    real.hub.on_fetch = lambda hub: setattr(hub, "head", _head(real.cwd))
    assert real.run(FakeWorker(_fixing, edit=_fix(FIXED_DOC)))["status"] == "ok"


def _make_executable(work: Path) -> None:
    (work / DESIGN).chmod(0o755)


def _stage_another_version(work: Path) -> None:
    (work / DESIGN).write_text("# 別の中身\n", encoding="utf-8")
    _git(work, "add", DESIGN)
    (work / DESIGN).write_text(FIRST_DOC, encoding="utf-8")


@pytest.mark.parametrize("no_doc_fix", [False, True], ids=["fixable", "not-fixable"])
@pytest.mark.parametrize("change", [_make_executable, _stage_another_version])
def test_a_document_changed_beyond_its_content_is_an_outside_change(real: World, state: Path, change: Any, no_doc_fix: bool) -> None:
    """中身が同じでも、実行ビットかインデックスの変わった文書が残れば、確認を完了にしない。"""
    got = real.run(FakeWorker(edit=lambda state_dir: change(state_dir.parent)), no_doc_fix=no_doc_fix)
    assert got["cause"]["kind"] == "incomplete" and [g["kind"] for g in got["gaps"]] == ["outside"], got
    assert json.loads((state / got["gaps"][0]["name"]).read_text(encoding="utf-8"))["paths"] == [DESIGN]


def test_the_known_tip_of_the_base_is_not_resolved_again() -> None:
    """マージ先の追跡参照があれば、取得も 2 回目の解決もしない（どちらも無い偽の git で確かめる）。"""
    run = SimpleNamespace(remote="origin", pr=SimpleNamespace(base_ref="main"), g=SimpleNamespace(commit_or_none=lambda ref: H1))
    assert gate_hold._merge_target_tip(run) == H1


def test_a_converted_document_is_recorded_by_its_committed_blob(real: World) -> None:
    """worker が変換前の中身のハッシュを書いても、記録の行は head の blob になる（次の確認が差分の元に使う）。"""
    _git(real.cwd, "config", "core.autocrlf", "true")
    (real.cwd / DESIGN).unlink()
    _git(real.cwd, "checkout", "--", DESIGN)
    assert b"\r\n" in (real.cwd / DESIGN).read_bytes()
    assert real.run(FakeWorker())["status"] == "ok"
    rows = [r["hash"] for r in reading.doc_rows() if r["kind"] == "read" and r["name"] == DESIGN]
    assert rows == [_head_blob(real.cwd, DESIGN)]


def test_a_version_staged_while_the_worker_runs_is_not_overwritten(real: World) -> None:
    """worker が動いている間に利用者がステージした中身を、インデックスの基準にしない。"""
    theirs = f"{FIRST_DOC}\n利用者がステージした行。\n"

    def stage_then_fix(state_dir: Path) -> None:
        (real.cwd / DESIGN).write_text(theirs, encoding="utf-8")
        _git(real.cwd, "add", DESIGN)
        (real.cwd / DESIGN).write_text(FIXED_DOC, encoding="utf-8")

    old = _head(real.cwd)
    got = real.run(FakeWorker(_failing_once(DESIGN, "第 1 の段落"), edit=stage_then_fix))
    assert got["cause"]["kind"] == "precondition" and DESIGN in got["cause"]["detail"], got
    assert _head(real.cwd) == old == _pr_head(real) and _git(real.cwd, "show", f":{DESIGN}") == theirs


def test_the_fix_is_kept_without_the_tracking_branch_of_the_base(real: World, state: Path) -> None:
    """マージ先の追跡参照が無く、手元のマージ先で差分を求めた作業場所でも、マージ先を取得して直しを残す。"""
    _git(real.cwd, "branch", "-f", "main", "origin/main")
    _git(real.cwd, "update-ref", "-d", "refs/remotes/origin/main")
    got = real.run(_gap_after_editing(FIXED_DOC))
    assert got["cause"]["kind"] == "incomplete" and _pr_head(real) == _head(real.cwd), got
    assert len(_bundles(state)) == 1 and real.git.status_paths() == []


def test_identifiers_of_the_pr_documents_and_the_requirements_are_not_new(real: World) -> None:
    """PR の head の文書と要求仕様書にある識別子を使う直しは、保留にしない（要求仕様書は PR の差分に無くても既知）。"""
    old = _head(real.cwd)
    got = real.run(_gap_after_editing(f"{FIXED_DOC}\n接続先は {REQUIRED_HOST}、手順は {KNOWN_URL} を読む。\n"))
    assert got["cause"]["kind"] == "incomplete", got
    assert _head(real.cwd) != old and _pr_head(real) == _head(real.cwd)


def test_a_rejected_push_leaves_the_row_and_the_bundle(real: World, state: Path) -> None:
    hook = real.cwd.parent / "origin.git" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    old = _head(real.cwd)
    got = real.run(_gap_after_editing(FIXED_DOC))
    commit = _head(real.cwd)
    assert got["cause"]["kind"] == "incomplete" and commit != old == _pr_head(real), got
    assert commit in got["cause"]["detail"] and "送れていない" in got["cause"]["detail"]
    assert _pending()["commit"] == commit and len(_bundles(state)) == 1 and real.git.status_paths() == []


def _fail(*args: Any) -> None:
    raise git.GitError("ここで止める")


def test_a_stop_before_head_moves_leaves_the_fix_in_the_worktree(real: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """決定 1（中断）: bundle を書けなければ HEAD を進めず、直しは未コミットで残る。"""
    monkeypatch.setattr(held_fix, "write_bundle", _fail)
    old = _head(real.cwd)
    got = real.run(_gap_after_editing(FIXED_DOC))
    assert got["cause"]["kind"] == "precondition", got
    assert _head(real.cwd) == old == _pr_head(real) and _pending() is None
    assert _git(real.cwd, "status", "--porcelain").splitlines() == [f" M {DESIGN}"]


@pytest.mark.parametrize("gap", [True, False], ids=["gap", "no-gap"])
def test_a_stop_after_head_moves_leaves_what_a_retry_needs(real: World, state: Path, monkeypatch: pytest.MonkeyPatch, gap: bool) -> None:
    """決定 1（中断）: HEAD を進めた直後に止まると、候補のインデックスだけが古い。ロックは残らない。

    欠けの無い回も、NDF の直しだと見分けるための記録とコミットの行を残す。bundle は欠けで止まる回だけが作る。"""
    old = _head(real.cwd)
    move = held_fix.move_head

    def move_then_stop(*args: Any, **kwargs: Any) -> Any:
        done = move(*args, **kwargs)
        if "git_dir" not in kwargs:  # 作業場所の HEAD を進めた直後（bundle の一時のリポジトリの HEAD では止めない）
            _fail()
        return done

    monkeypatch.setattr(held_fix, "move_head", move_then_stop)
    got = real.run(_gap_after_editing(FIXED_DOC, DESIGN, PLAN) if gap else FakeWorker(_fixing, edit=_fix(FIXED_DOC)))
    assert got["cause"]["kind"] == "precondition", got
    assert len(_bundles(state)) == int(gap) and _pending() is None and not (real.cwd / ".git" / "index.lock").exists()
    (rec,) = _records()
    assert (rec.head, rec.candidates, len(rec.index), rec.withdrawn) == (old, (DESIGN,), 1, False)
    assert f"NDF-Reading-Check: {rec.check}" in _git(real.cwd, "log", "-1", "--format=%B").splitlines()
    assert _git(real.cwd, "diff", "--name-only", "HEAD").split() == ([PLAN] if gap else [])
    assert _git(real.cwd, "diff", "--cached", "--name-only").split() == [DESIGN]
