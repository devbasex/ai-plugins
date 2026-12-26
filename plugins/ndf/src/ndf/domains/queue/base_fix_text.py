"""デフォルトブランチの CI が落ちたときに開く Issue の本文を組む純粋な関数。開くのは `observe`。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

FAILED_HEADING = "## 落ちたチェック"


def _failed_list(names: Sequence[str]) -> str:
    return "\n".join(f"- {name}" for name in names)


def base_fix_body(red: Mapping[str, Any]) -> str:
    """デフォルトブランチを直す Issue の本文。"""
    return (
        f"デフォルトブランチ {red['branch']} の最新のコミット {red['commit']} の CI が落ちている。直るまで ndf supervisor はほかの "
        f"ndf run のマージを止めている。\n\n## 落ちたチェック\n\n{_failed_list(red['failed'])}\n"
    )


def loose_section(red: Mapping[str, Any], loose: Sequence[str]) -> str:
    """今の失敗（コミットと落ちたチェック）の章。開き直すたびにこの章を置き換える（#6504）。"""
    return f"{FAILED_HEADING}\n\nコミット {red['commit']} で落ちたチェック:\n\n{_failed_list(loose)}\n"


def loose_body(red: Mapping[str, Any], loose: Sequence[str]) -> str:
    """マージを止めない落ちたチェックの Issue の本文。"""
    return (
        f"デフォルトブランチ {red['branch']} の最新のコミットで、必須でないか定期実行（schedule）で動いたチェックが"
        f"落ちている。ndf supervisor はほかの ndf run のマージを止めない。\n\n{loose_section(red, loose)}"
    )
