"""範囲外の Issue の決まりの SSOT（#7568）: 1 つのファイルに 10 行以内で置き、どの役にも同じ文を渡す。"""

from __future__ import annotations

from pathlib import Path

from ndf import identity
from ndf.domains.hooks import out_of_scope

# 写しを見つけるための、決まりの選択肢の並び。前後の言い回しを変えた写しも見つける（#7626）
FIRST = "「すぐ直す・起票する・範囲に入れる・何もしない」"


def test_SSOT_は_10_行以内で_指示にもコードにも写しが無い() -> None:
    root = identity.load().root
    assert len(out_of_scope.rule_text().splitlines()) <= 10
    assert FIRST in out_of_scope.rule_text()
    texts = [p for top in ("contracts", "src", "skills", "hooks") for p in (root / top).rglob("*") if p.suffix in (".md", ".py", ".json")]
    assert [p for p in texts if FIRST in p.read_text(encoding="utf-8")] == [Path(root / out_of_scope.RULE_FILE)]


def test_レフェリーの指示に足す文は_設定を読まずに_SSOT_と同じ文を持つ() -> None:
    assert out_of_scope.rule_text() in out_of_scope.referee_section()
