"""`ndf document-rebuild gate` の、worker が状態の保存先へ書いたもの（material.md・題の案）の確かめ（#6177 の現状固定）。

git・GitHub・worker は `test_docrebuild_gate` の偽物を使う。
"""

from __future__ import annotations

from pathlib import Path

from ndf.domains.docrebuild import gate
from ndf.domains.records import reading

from .test_docrebuild_gate import H1, FakeWorker, _title_proposal, release_material, state, world

__all__ = ["state"]  # 状態の保存先を test ごとに分ける autouse の fixture を、この module でも効かせる


def _add_secret(state_dir: Path) -> None:
    path = state_dir / gate.MATERIAL_FILE
    path.write_text(path.read_text(encoding="utf-8") + "\n- キーは ghp_" + "a1B2" * 9 + " にする\n", encoding="utf-8")


def test_stops_when_material_has_a_secret(tmp_path: Path) -> None:
    """現状固定（#6177 の verify_worker）: worker が承認資料へ秘密の値を書いたら、欠けの 1 件として止める。"""
    got = world(tmp_path).run(FakeWorker(edit=_add_secret))
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert got["gaps"] == [{"kind": reading.MATERIAL, "name": reading.MATERIAL, "reason": "PR へ書く前に伏せる値（秘密など）がある"}]


def test_stops_when_title_is_proposed_on_the_material_route(tmp_path: Path) -> None:
    """現状固定（#6177 の verify_worker）: 題の案を書いてよいと決めていない経路（`--material`）で worker が題の案を書いたら止める。"""
    w = world(tmp_path, {})
    material = tmp_path / "materials.md"
    material.write_text(release_material(H1), encoding="utf-8")
    got = w.run(FakeWorker(edit=_title_proposal), "release", material=material, pr=7)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert got["gaps"] == [{"kind": "title", "name": gate.TITLE_FILE, "reason": "題の案を書いてよいと決めていない"}]
