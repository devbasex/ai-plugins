"""サブリポジトリ（個人設定 `queue.sub_repository`）の版上げは、出した後の負債の測定と起票をしない（#7103。本物の git と、偽の GitHub）。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from ndf.core import places
from ndf.domains.run import debt
from ndf.domains.run import release as run_release
from ndf.domains.settings import write

from . import test_run_release
from .test_run_release import _debt_over_the_limit

made = test_run_release.made  # 1.2.3 を出した後のリポジトリと偽の GitHub の fixture


def test_サブリポジトリでは負債が上限を超えていても測らず_バージョンだけを出す(made: SimpleNamespace) -> None:
    _debt_over_the_limit(made)
    assert write.set_value(made.work, "queue.sub_repository", "true", "local", None, None)["status"] == "ok"
    got = run_release.release("patch", made.work)
    assert (got["version"], got["debt"], made.hub.issues) == ("1.2.4", {"skipped": run_release.SUB_REPOSITORY}, [])


@pytest.mark.parametrize(("chosen", "issues"), [(True, 1), (False, 0)])
def test_メインの設定で決まるサブリポジトリでは_個人設定によらず負債を選んだときだけ測る(
    made: SimpleNamespace, chosen: bool, issues: int
) -> None:
    _debt_over_the_limit(made)
    assert write.set_value(made.work, "queue.sub_repository", json.dumps(chosen), "local", None, None)["status"] == "ok"
    debt.write_rule(places.resolve("ndf-run", made.work), chosen)
    got = run_release.release("patch", made.work)
    assert (got["version"], len(made.hub.issues)) == ("1.2.4", issues)
    assert (got["debt"] == {"skipped": run_release.UNCHOSEN}) is not chosen
