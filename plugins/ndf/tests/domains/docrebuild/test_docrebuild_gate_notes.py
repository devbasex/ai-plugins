"""`ndf document-rebuild gate` の承認資料の変更点のブロック（#4882 の受け入れ条件 2・不変条件 I1、詳細設計書の「承認資料の確認」）。

読み手役に渡すファイルはブロックを目印の行に置き換え、終わったら戻す。git・GitHub・worker は `test_docrebuild_gate` の偽物を使う。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from ndf.core import release_approval
from ndf.domains.docrebuild import gate
from ndf.domains.records import reading

from .test_docrebuild_gate import CONFIG, H1, FakeWorker, _check, _patched, failing, release_material, state, world

__all__ = ["state"]  # 状態の保存先を test ごとに分ける autouse の fixture を、この module でも効かせる


NOTES_BLOCK = (
    "<!-- ndf:release-notes ndf 11.0.60 #12 -->\n### ndf 11.0.60\n\n#### 利用者向けの変化\n\n- 速くなった（#12）\n"
    "<!-- ndf:release-notes-end -->"
)
NOTES_MARK = reading.notes_mark("ndf", "11.0.60")


def _notes_material(tmp_path: Path) -> tuple[Path, str]:
    material = tmp_path / "materials.md"
    lines = "\n".join(release_approval.material_lines(H1, "main", CONFIG))
    text = f"# リリース\n\n{lines}\n\n{NOTES_BLOCK}\n\n- 中身\n"
    material.write_text(text, encoding="utf-8")
    return material, text


def _seen_material(seen: list[str]) -> Callable[[Path], None]:
    def edit(state_dir: Path) -> None:
        seen.extend(p.read_text(encoding="utf-8") for p in (state_dir / gate.MATERIAL_FILE, state_dir / gate.PREVIOUS_FILE) if p.exists())

    return edit


def test_issue_4882_the_reader_does_not_get_the_notes_and_they_come_back_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """読み手役のファイルにブロックの中身が無く、終了後の資料のブロックは元と 1 字も変わらない。check は合い、ブロックを 1 字変えると合わない。"""
    w = _patched(world(tmp_path, {}), monkeypatch)
    material, text = _notes_material(tmp_path)
    seen: list[str] = []
    got = w.run(FakeWorker(failing(reading.MATERIAL, "中身"), edit=_seen_material(seen)), "release", pr=7, material=material)
    assert got["status"] == "ok", got
    assert seen and all("速くなった" not in s and NOTES_MARK in s for s in seen)
    final = Path(got["outputs"]["material"]["path"])
    assert NOTES_BLOCK in final.read_text(encoding="utf-8") and final.read_text(encoding="utf-8").startswith(text)
    assert _check(w, final, "release") == []
    changed = tmp_path / "changed.md"
    changed.write_text(final.read_text(encoding="utf-8").replace("速くなった", "速くなった。"), encoding="utf-8")
    assert _check(w, changed, "release") == ["material_changed"]
    # 同じ資料で打ち直すと読み直さない（読ませた本文のハッシュは目印の形で比べる）
    worker = FakeWorker()
    assert w.run(worker, "release", pr=7, material=material)["status"] == "ok"
    assert worker.calls == 0


def test_issue_4882_the_previous_material_is_given_with_the_mark(tmp_path: Path) -> None:
    """前の確認のコピーから読ませる 2 回目も、読み手役の前の資料にブロックの中身が無い。"""
    w = world(tmp_path, {})
    material, _ = _notes_material(tmp_path)
    assert w.run(FakeWorker(), "release", pr=7, material=material)["status"] == "ok"
    material.write_text(material.read_text(encoding="utf-8") + "\n- 足した\n", encoding="utf-8")
    seen: list[str] = []
    assert w.run(FakeWorker(edit=_seen_material(seen)), "release", pr=7, material=material)["status"] == "ok"
    assert len(seen) == 2 and all("速くなった" not in s and NOTES_MARK in s for s in seen)


def _change_mark(state_dir: Path) -> None:
    path = state_dir / gate.MATERIAL_FILE
    path.write_text(path.read_text(encoding="utf-8").replace(NOTES_MARK, "（変えた）"), encoding="utf-8")


def test_issue_4882_a_changed_mark_is_a_gap_and_the_file_keeps_the_notes(tmp_path: Path) -> None:
    w = world(tmp_path, {})
    material, text = _notes_material(tmp_path)
    got = w.run(FakeWorker(edit=_change_mark), "release", pr=7, material=material)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete", got
    assert {"kind": reading.MATERIAL, "name": reading.MATERIAL, "reason": "変更点の目印を変えた"} in got["gaps"]
    assert (w.cwd / "state" / gate.MATERIAL_FILE).read_text(encoding="utf-8") == text


@pytest.mark.parametrize("status", ["stopped", "ok"], ids=["worker-stopped", "sent-back"])
def test_issue_4882_the_file_keeps_the_notes_on_the_stopping_paths(tmp_path: Path, status: str) -> None:
    """worker が止まった後も、PR の本文を変えて変更要求で止まった後も、material.md はブロックを含む。"""
    w = world(tmp_path, {})
    w.hub.body = release_material() + "\n" + NOTES_BLOCK + "\n"

    def edit(state_dir: Path) -> None:
        path = state_dir / gate.MATERIAL_FILE
        path.write_text(path.read_text(encoding="utf-8").replace("- 中身", "- 別の中身"), encoding="utf-8")

    got = w.run(FakeWorker(edit=edit, status=status), "release", pr=7)
    assert got["status"] == "stopped", got
    if status == "ok":
        assert got["cause"]["kind"] == "precondition" and "変更要求" in got["cause"]["detail"]
    left = (w.cwd / "state" / gate.MATERIAL_FILE).read_text(encoding="utf-8")
    assert NOTES_BLOCK in left and NOTES_MARK not in left


def test_issue_4882_the_body_route_posts_the_notes_unchanged(tmp_path: Path) -> None:
    w = world(tmp_path, {})
    w.hub.body = release_material() + "\n" + NOTES_BLOCK + "\n"
    seen: list[str] = []
    got = w.run(FakeWorker(edit=_seen_material(seen)), "release", pr=7)
    assert got["status"] == "ok", got
    assert seen and "速くなった" not in seen[0]
    assert len(w.hub.posted) == 1 and NOTES_BLOCK in w.hub.posted[0]
    assert reading.sha256(w.hub.posted[0]) == got["outputs"]["material"]["file_sha256"]
    assert got["outputs"]["material"]["sha256"] == reading.sha256(reading.mask_notes(w.hub.body)[0])
