"""`ndf document-rebuild gate` が欠けで止まるときの、作業場所の外に残す記録（#5392 の決定 2、受け入れ条件 4・5）。

git・GitHub・worker は `test_docrebuild_gate` の偽物を使う。
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ndf.adapters import git
from ndf.contracts import worker_paths
from ndf.domains.docrebuild import cli, held_fix

from .test_docrebuild_gate import DESIGN, H1, PLAN, FakeGit, FakeHub, FakeWorker, World, _failing_once, release_material, state

__all__ = ["state"]  # 状態の保存先を test ごとに分ける autouse の fixture を、この module でも効かせる

REQUIREMENTS = "issues/issue-1-requirements.md"
STRAY = "memo/社外秘の案件.txt"
DOCS = {REQUIREMENTS: "# 要求\n\n要求の段落。\n", DESIGN: "# 設計\n\n第 1 の段落。\n", PLAN: "# 計画\n"}
C1, C2, C3, C4 = (c * 32 for c in "1234")  # 確認の id
RECORD = held_fix.CheckRecord(C1, "design", 7, H1, "/work/x", (DESIGN, "/state/material.md"), (DESIGN,), ("100644 b 0\t" + DESIGN,))

FOUND = held_fix.Outside(C1, "design", 7, (STRAY,))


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


def _records(state_dir: Path) -> list[held_fix.CheckRecord]:
    return held_fix.records_for(state_dir, 7, "design")


# --- 確認の記録と詳細のファイル ---------------------------------------------------------------------------------


@pytest.mark.parametrize("hold", [None, held_fix.Hold("masked", (DESIGN,))], ids=["no-hold", "hold"])
def test_a_check_record_comes_back_as_written_and_only_the_owner_can_read_it(tmp_path: Path, hold: Any) -> None:
    rec = replace(RECORD, hold=hold, withdrawn=hold is not None)
    held_fix.write_check_record(tmp_path, RECORD)
    held_fix.write_check_record(tmp_path, rec)  # 書き直しは置き換え
    assert held_fix.read_check_record(tmp_path, C1) == rec and held_fix.read_check_record(tmp_path, C2) is None
    assert [p.name for p in tmp_path.iterdir()] == [f"reading-hold-{C1}.json"]
    assert stat.S_IMODE((tmp_path / f"reading-hold-{C1}.json").stat().st_mode) == 0o600


def test_records_are_chosen_by_pr_and_gate_in_the_order_written(tmp_path: Path) -> None:
    for n, rec in enumerate(
        [
            replace(RECORD, check=C2),
            replace(RECORD, check=C1),
            replace(RECORD, check=C3, pr=8),
            replace(RECORD, check=C4, gate="release"),
        ]
    ):
        held_fix.write_check_record(tmp_path, rec)
        os.utime(tmp_path / f"reading-hold-{rec.check}.json", ns=(n, n))
    assert [r.check for r in _records(tmp_path)] == [C2, C1]
    assert _records(tmp_path / "missing") == []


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
def test_a_record_of_a_wrong_shape_is_treated_as_absent_and_named(tmp_path: Path, change: Any) -> None:
    held_fix.write_check_record(tmp_path, RECORD)
    path = tmp_path / f"reading-hold-{C1}.json"
    path.write_text(change(json.loads(path.read_text(encoding="utf-8"))), encoding="utf-8")
    assert held_fix.read_check_record(tmp_path, C1) is None and _records(tmp_path) == []
    assert held_fix.broken_records(tmp_path) == [C1]


def test_a_file_whose_name_holds_no_check_id_is_not_named(tmp_path: Path) -> None:
    """確認の id の形でない名前のファイルは記録として扱わず、名前を返さない（返した id は共有される）。"""
    (tmp_path / "reading-hold-社外秘の案件.json").write_text("{", encoding="utf-8")
    assert held_fix.broken_records(tmp_path) == [] and _records(tmp_path) == []


def test_files_are_not_written_through_a_link(tmp_path: Path) -> None:
    """置き先がリンクなら先へ書かず、保存先の絶対パスを持たない `OSError` を上げる。"""
    target = tmp_path / "target"
    target.write_text("元の中身", encoding="utf-8")
    (tmp_path / f"outside-paths-{C1}.json").symlink_to(target)
    with pytest.raises(OSError) as got:
        held_fix.write_outside(tmp_path, FOUND)
    assert target.read_text(encoding="utf-8") == "元の中身" and str(tmp_path) not in str(got.value)


def test_the_reason_of_an_unsafe_place_does_not_hold_its_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def replaced(directory: Path) -> Any:
        raise worker_paths.EntryUnsafe(str(directory), "replaced")

    monkeypatch.setattr(worker_paths, "open_or_create", replaced)
    with pytest.raises(OSError) as got:
        held_fix.write_check_record(tmp_path, RECORD)
    assert "replaced" in str(got.value) and str(tmp_path) not in str(got.value)


@pytest.mark.parametrize("text", ["利用者のメモ", "[]", json.dumps({**FOUND._asdict(), "check": C2})])
def test_a_file_of_the_user_under_a_known_name_is_neither_replaced_nor_removed(tmp_path: Path, text: str) -> None:
    """確認の id は共有されるので、同じ名前でも、その確認の中身でないファイルは置き換えず、消さない。"""
    paths = [tmp_path / held_fix.outside_name(C1), tmp_path / f"reading-hold-{C1}.json"]
    for path in paths:
        path.write_text(text, encoding="utf-8")
    with pytest.raises(OSError) as got:
        held_fix.write_outside(tmp_path, FOUND)
    held_fix.drop_files(tmp_path, C1, record=True, outside=True)
    assert [p.read_text(encoding="utf-8") for p in paths] == [text, text] and str(tmp_path) not in str(got.value)
    assert len(list(tmp_path.iterdir())) == 2  # 一時ディレクトリを残さない


def test_a_file_that_cannot_be_put_back_is_named_by_its_relative_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """移したファイルを元の名前へ戻せないときは、保存先の絶対パスを載せずに、回収先を相対名で知らせる。"""
    path = tmp_path / held_fix.write_outside(tmp_path, FOUND)
    real = os.rename

    def replaced_around_the_move(src: str, dst: str, **fds: int) -> None:
        path.unlink()
        path.write_text("利用者のメモ", encoding="utf-8")
        real(src, dst, **fds)
        path.write_text("後から保存したメモ", encoding="utf-8")

    monkeypatch.setattr(os, "rename", replaced_around_the_move)
    with pytest.raises(OSError) as got:
        held_fix.drop_files(tmp_path, C1, record=False, outside=True)
    (kept,) = tmp_path.glob(".ndf-*/*")
    assert kept.read_text(encoding="utf-8") == "利用者のメモ" and path.read_text(encoding="utf-8") == "後から保存したメモ"
    assert str(kept.relative_to(tmp_path)) in str(got.value) and str(tmp_path) not in str(got.value)


def test_a_listed_file_that_is_gone_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """列挙した後に別の処理が消したファイルは読み飛ばす。ほかの失敗の文は、保存先の絶対パスを持たない。"""
    held_fix.write_outside(tmp_path, FOUND)
    real = os.listdir
    monkeypatch.setattr(os, "listdir", lambda where: [*real(where), held_fix.outside_name(C2)])
    assert held_fix.outside_ref(tmp_path, 7, "design") == FOUND

    def denied(where: Any) -> list[str]:
        raise PermissionError(13, "Permission denied", str(tmp_path))

    monkeypatch.setattr(os, "listdir", denied)
    with pytest.raises(OSError) as got:
        held_fix.outside_ref(tmp_path, 7, "design")
    assert "Permission denied" in str(got.value) and str(tmp_path) not in str(got.value)


def test_drop_leaves_the_detail_of_another_check(tmp_path: Path) -> None:
    held_fix.write_outside(tmp_path, FOUND)
    later = FOUND._replace(check=C2)
    held_fix.write_outside(tmp_path, later)
    held_fix.drop_files(tmp_path, C1, record=True, outside=True)
    assert held_fix.outside_ref(tmp_path, 7, "design") == later
    assert [p.name for p in tmp_path.iterdir()] == [f"outside-paths-{C2}.json"]


def test_the_reference_is_the_last_detail_of_the_same_pr_and_gate(tmp_path: Path) -> None:
    """確認の記録が無くても、詳細のファイルだけから引く。別の PR・ゲートの詳細と、形の違う詳細は指さない。"""
    last = FOUND._replace(check=C2)
    for n, found in enumerate([FOUND, last, FOUND._replace(check=C3, pr=8)]):
        os.utime(tmp_path / held_fix.write_outside(tmp_path, found), ns=(n, n))
    (tmp_path / f"outside-paths-{C4}.json").write_text(json.dumps({"check": C4, "paths": [STRAY]}), encoding="utf-8")
    assert held_fix.outside_ref(tmp_path, 7, "design") == last and held_fix.outside_ref(tmp_path, 7, "release") is None


def test_drop_removes_only_the_named_kinds(tmp_path: Path) -> None:
    held_fix.write_check_record(tmp_path, RECORD)
    held_fix.write_check_record(tmp_path, replace(RECORD, check=C2))
    held_fix.write_outside(tmp_path, FOUND)
    held_fix.drop_files(tmp_path, C1, record=True, outside=False)
    assert held_fix.read_check_record(tmp_path, C1) is None and held_fix.outside_ref(tmp_path, 7, "design") == FOUND
    held_fix.drop_files(tmp_path, C1, record=True, outside=True)  # 記録はもう無い
    assert [p.name for p in tmp_path.iterdir()] == [f"reading-hold-{C2}.json"]
    held_fix.drop_files(tmp_path / "missing", C1, record=True, outside=True)
    assert not (tmp_path / "missing").exists()


# --- 範囲の外の変更（決定 2） -------------------------------------------------------------------------------------


def test_outside_changes_stay_and_their_paths_are_only_in_the_detail_file(tmp_path: Path) -> None:
    """決定 2: 範囲の外の変更は同じ中身で残り、共有される結果には件数・確認の id・相対名だけが載る。"""
    w = _world(tmp_path)
    got = w.run(FakeWorker(edit=_touch_outside))
    assert got["cause"]["kind"] == "incomplete" and w.git.head == H1 and w.git.pushed == []
    assert (tmp_path / STRAY).read_text(encoding="utf-8") == "秘密の差分\n"
    assert (tmp_path / PLAN).read_text(encoding="utf-8") == "# 計画を直した\n"
    (rec,) = _records(tmp_path / "state")
    assert (rec.head, rec.worktree, rec.candidates) == (H1, str(tmp_path), ())
    (gap,) = got["gaps"]
    assert (
        (gap["kind"], gap["name"]) == ("outside", f"outside-paths-{rec.check}.json")
        and "2 件" in gap["reason"]
        and rec.check in gap["reason"]
    )
    assert all(part in got["cause"]["detail"] for part in ("2 件", rec.check, gap["name"]))
    shared = json.dumps(got, ensure_ascii=False)
    assert not any(hidden in shared for hidden in (PLAN, STRAY, str(tmp_path), "秘密の差分"))
    detail = (tmp_path / "state" / gap["name"]).read_text(encoding="utf-8")
    assert (
        json.loads(detail) == {"check": rec.check, "gate": "design", "pr": 7, "paths": [PLAN, STRAY]}
        and STRAY in detail
        and "秘密の差分" not in detail
    )
    assert cli.adopt(got)[0] == got


def test_no_detail_file_without_outside_changes(tmp_path: Path) -> None:
    w = _world(tmp_path)
    got = w.run(FakeWorker(_failing_once(DESIGN, "第 1 の段落。")))
    assert [g["kind"] for g in got["gaps"]] == ["reader"], got
    assert held_fix.outside_ref(tmp_path / "state", 7, "design") is None and not list((tmp_path / "state").glob("outside-paths*"))


def test_a_retry_stopped_by_outside_changes_points_at_the_detail_file(tmp_path: Path) -> None:
    """決定 2（外だけ）: `retry` の `same_tree` の停止の理由に、確認の記録が指す詳細の参照が載る。形の違う記録は warnings に載る。"""
    w = _world(tmp_path)
    w.run(FakeWorker(edit=_touch_outside))
    (rec,) = _records(tmp_path / "state")
    (tmp_path / "state" / f"reading-hold-{C1}.json").write_text("{", encoding="utf-8")
    worker = FakeWorker()
    got = w.run(worker)
    assert got["cause"]["kind"] == "precondition" and worker.calls == 0
    assert all(part in got["cause"]["detail"] for part in ("変更が残っている", f"outside-paths-{rec.check}.json", "2 件"))
    assert not any(hidden in json.dumps(got, ensure_ascii=False) for hidden in (PLAN, STRAY, str(tmp_path)))
    assert len(got["warnings"]) == 1 and C1 in got["warnings"][0]
    assert cli.adopt(got)[0] == got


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
    assert held_fix.records_for(tmp_path / "state", 7, "release") == [] and PLAN not in json.dumps(got, ensure_ascii=False)


# --- 保存先の検査 -----------------------------------------------------------------------------------------------


class TreeGit(UntrackedGit):
    """確認の保存先が worktree の中にある git の偽物。`ignored` は保存先を無視するか、`asked` はそれを確かめた回数。"""

    ignored = False
    asked = 0

    def attempt(self, *args: str) -> git.Completed:
        if args[0] == "check-ignore":
            self.asked += 1
            names = args[args.index("--") + 1 :]
            return git.Completed(0, "".join(f"{n}\n" for n in names), "") if self.ignored else git.Completed(1, "", "")
        return super().attempt(*args)


def test_a_place_that_git_would_add_stops_before_the_reader(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    worker = FakeWorker()
    got = World(tmp_path, TreeGit(tmp_path, DOCS), FakeHub()).run(worker)
    assert got["cause"]["kind"] == "precondition" and "--state-dir" in got["cause"]["detail"]
    assert worker.calls == 0 and str(tmp_path) not in json.dumps(got, ensure_ascii=False)


def test_a_place_that_the_reader_made_addable_gets_no_private_file(tmp_path: Path) -> None:
    """読み手役が .gitignore を変えて保存先が追跡の対象になったら、範囲の外のパスを書かずに止まる。"""
    (tmp_path / ".git").mkdir()
    fake = TreeGit(tmp_path, DOCS)
    fake.ignored = True

    def edit(state_dir: Path) -> None:
        _touch_outside(state_dir)
        fake.ignored = False

    got = World(tmp_path, fake, FakeHub()).run(FakeWorker(edit=edit))
    assert got["cause"]["kind"] == "precondition" and ".gitignore" in got["cause"]["detail"] and fake.asked == 2
    assert _records(tmp_path / "state") == [] and held_fix.outside_ref(tmp_path / "state", 7, "design") is None
    assert not any(hidden in json.dumps(got, ensure_ascii=False) for hidden in (PLAN, STRAY, str(tmp_path)))


def test_an_ignored_place_is_asked_only_when_the_reader_starts(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    fake = TreeGit(tmp_path, DOCS)
    fake.ignored = True
    w = World(tmp_path, fake, FakeHub())
    first, again = FakeWorker(), FakeWorker()
    assert w.run(first)["status"] == "ok" and (first.calls, fake.asked) == (1, 1)
    assert w.run(again)["status"] == "ok" and (again.calls, fake.asked) == (0, 1)


# --- 直してよいファイルの扱いが指示と検査でそろう（受け入れ条件 4） --------------------------------------------------


def test_the_requirements_are_fixable_both_in_the_prompt_and_in_the_gap_check(tmp_path: Path) -> None:
    w = _world(tmp_path)
    worker = FakeWorker(_failing_once(REQUIREMENTS, "要求の段落。"))
    got = w.run(worker)
    assert f"- `{REQUIREMENTS}`" in worker.prompts[0].splitlines()
    assert got["cause"]["kind"] == "incomplete"
    assert [(g["name"], "2 回の確かめ" in g["reason"]) for g in got["gaps"]] == [(REQUIREMENTS, True)], got
