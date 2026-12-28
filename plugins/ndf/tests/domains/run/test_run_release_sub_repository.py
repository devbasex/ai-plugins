"""サブリポジトリの版上げは、メインの設定で負債を選んでいなければ、出した後の負債の測定と起票をしない（#7103。本物の git と、偽の GitHub）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from ndf.core import places, sub_repository
from ndf.domains.run import release as run_release

from . import test_run_release
from .test_run_release import _debt_over_the_limit

made = test_run_release.made  # 1.2.3 を出した後のリポジトリと偽の GitHub の fixture


@pytest.mark.parametrize(("chosen", "issues"), [(True, 1), (False, 0)])
def test_メインの設定で決まるサブリポジトリでは_負債を選んだときだけ測る(made: SimpleNamespace, chosen: bool, issues: int) -> None:
    _debt_over_the_limit(made)
    sub_repository.write_rule(places.resolve("ndf-run", made.work), chosen)
    got = run_release.release("patch", made.work)
    assert (got["version"], len(made.hub.issues)) == ("1.2.4", issues)
    assert (got["debt"] == {"skipped": run_release.release_debt.UNCHOSEN}) is not chosen


def test_決まりの記録が壊れていても_バージョンは出し_測らない理由を返す(made: SimpleNamespace) -> None:
    folder = places.resolve("ndf-run", made.work)
    sub_repository.write_rule(folder, True)
    (folder / sub_repository.RULE).write_text("{", encoding="utf-8")
    got = run_release.release("patch", made.work)
    assert got["version"] == "1.2.4" and "error" in got["debt"] and made.hub.issues == []
