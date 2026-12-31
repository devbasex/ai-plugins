"""`ndf supervisor --debt`（`queue.debt_run`）: バージョンを出さずに、前に測ったコミットから先頭までの負債を版上げと同じ物差しで測り、上限を超えたら
起票するか、開いている負債の Issue へ追記する（#6685）。本物の git と、偽の GitHub（`test_run_release` の `Hub`）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.domains.queue import cli, debt_run
from ndf.domains.queue.world import World
from ndf.domains.release import ndf_settings
from ndf.domains.run import debt, lock
from ndf.domains.run import release as run_release
from ndf.domains.run.issues import GitHubIssues

from . import test_run_release
from .test_run_release import OLD_DEBT, _debt_over_the_limit, _develop_to_main, _write

made = test_run_release.made  # 版上げのテストと同じ、1.2.3 を出した後のリポジトリと偽の GitHub の fixture
TRIGGER = "マージ 10 本"


def _head(made: SimpleNamespace) -> str:
    return git_sandbox.sh(made.origin, "rev-parse", "main", strip=True)


def _patrol(made: SimpleNamespace) -> dict:
    git_sandbox.sh(made.work, "remote", "set-head", "origin", "main")
    return debt_run.patrol(made.work, TRIGGER)


def _record(made: SimpleNamespace) -> dict | None:
    return debt.read_measured(debt_run.patrol_folder(made.work))


def test_記録が無ければ最後のバージョンから測り_上限を超えたら巡回の題で起票し_本文に範囲とコミット数と_PR_の数と契機が出る(
    made: SimpleNamespace,
) -> None:
    _debt_over_the_limit(made)
    got = _patrol(made)
    head = _head(made)
    since = git_sandbox.sh(made.origin, "rev-parse", "sample--v1.2.3^{commit}", strip=True)
    (issue,) = made.hub.issues
    assert got["status"] == "ok" and got["metrics"]["debt"]["filed"] == [issue["html_url"]]
    assert issue["title"] == f"リファクタリング: main {head[:12]} までに溜まった複雑さと重複を減らす"
    assert (
        f"前に測ったコミット（{since[:12]}）から main の先頭（{head[:12]}）までの 2 コミット・2 本の PR（契機: {TRIGGER}）" in issue["body"]
    )
    assert _record(made)["commit"] == head  # 次の測りの起点


def test_記録があればその_コミットから測る(made: SimpleNamespace) -> None:
    start = _head(made)
    debt.write_measured(debt_run.patrol_folder(made.work), start, debt.PATROLLED, "")
    _debt_over_the_limit(made)
    _patrol(made)
    (issue,) = made.hub.issues
    assert f"前に測ったコミット（{start[:12]}）から main の先頭（{_head(made)[:12]}）までの 1 コミット・1 本の PR" in issue["body"]


def test_記録もバージョンも無ければ測らずに今の先頭を起点として記録するだけにする(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _debt_over_the_limit(made)
    monkeypatch.setattr(debt_run.gather, "measured_prev", lambda *_: None)
    got = _patrol(made)
    assert (got["status"], got["metrics"]["debt"]["filed"], made.hub.issues) == ("ok", [], [])
    assert _record(made)["commit"] == _head(made)


def test_上限を超えなければ起票せずに起点だけを進める(made: SimpleNamespace) -> None:
    got = _patrol(made)
    assert (got["metrics"]["debt"]["exceeded"], made.hub.issues) == ([], [])
    assert _record(made)["commit"] == _head(made)


def test_行数だけが上限を超え_減らせる指標が無ければ_巡回も版上げも起票せずに理由を返す(made: SimpleNamespace) -> None:
    """満たせない受け入れ条件の Issue を作らない（#7466）。"""
    made.patch.setitem(ndf_settings.DEBT_DEFAULTS, "max_net_lines", 10)
    _write(made.work, ".ndf/release.json", {"version": 1, "debt": {"paths": ["src"]}})
    (made.work / "src").mkdir()
    git_sandbox.sh(made.work, "add", ".ndf/release.json")
    _grow(made, 6)
    got = _patrol(made)
    assert got["metrics"]["debt"]["exceeded"] == ["コードの行数が +20 行（上限 10 行）"]
    assert got["metrics"]["debt"]["filed"] == [] and debt.NOTHING_TO_REDUCE in got["summary"]
    assert _record(made)["commit"] == _head(made)
    released = run_release.release("patch", made.work)["debt"]
    assert (released["exceeded"], released["issue"]) == (["コードの行数が +20 行（上限 10 行）"], "")
    assert released["unfiled"] == debt.NOTHING_TO_REDUCE and made.hub.issues == []


def test_開いている負債の_Issue_があれば起票せず_番号の最も大きい_Issue_を書き直して範囲と超えた量をコメントに足す(
    made: SimpleNamespace,
) -> None:
    _debt_over_the_limit(made)
    hub = GitHubIssues.of(made.hub)
    hub.create(OLD_DEBT, "版上げの測り")
    newer = hub.create("リファクタリング: main 0123456789ab までに溜まった複雑さと重複を減らす", "前の巡回の測り")
    hub.create("リファクタリング: 別の題", "負債の題でない")
    got = _patrol(made)
    assert len(made.hub.issues) == 3  # 起票しない
    assert got["metrics"]["debt"]["filed"] == [newer["html_url"]]
    rewritten = next(i for i in made.hub.issues if i["number"] == newer["number"])
    assert rewritten["title"] == f"リファクタリング: main {_head(made)[:12]} までに溜まった複雑さと重複を減らす"
    (comment,) = made.hub.comments[newer["number"]]
    assert comment.startswith(f"main 0123456789ab の測定を main {_head(made)[:12]} の測定へ書き直した")
    assert f"契機: {TRIGGER}" in comment and "コードの行数が +18 行" in comment


def test_ほかの人が作成した負債の題の_Issue_は書き直さず_新しく起票する(made: SimpleNamespace) -> None:
    _debt_over_the_limit(made)
    GitHubIssues.of(made.hub).create(OLD_DEBT, "ほかの人の本文")
    made.hub.issues[0]["user"] = {"login": "octo-member", "id": 2}
    got = _patrol(made)
    others, filed = made.hub.issues
    assert (others["title"], others["body"], made.hub.comments) == (OLD_DEBT, "ほかの人の本文", {})
    assert got["metrics"]["debt"]["filed"] == [filed["html_url"]]


def test_流している最中の負債の_Issue_は書き直さずにコメントだけ足す(made: SimpleNamespace) -> None:
    _debt_over_the_limit(made)
    old = GitHubIssues.of(made.hub).create(OLD_DEBT, "前の測定")
    assert lock.take_lock(run_release.git.Git(made.work), "origin", old["number"], "other").lock is not None
    _patrol(made)
    (issue,) = made.hub.issues
    assert (issue["title"], issue["body"]) == (OLD_DEBT, "前の測定")
    (comment,) = made.hub.comments[old["number"]]
    assert comment.startswith(f"main {_head(made)[:12]} の測定（流している最中なので本文は v1.2.3 のまま）")


def _grow(made: SimpleNamespace, pull: int) -> None:
    """重複しない 20 行のコードを main へ足す。"""
    (made.work / f"src/more{pull}.py").write_text("".join(f"more_{pull}_{i} = {i}\n" for i in range(20)), encoding="utf-8")
    git_sandbox.sh(made.work, "add", "src")
    git_sandbox.sh(made.work, "commit", "-q", "-m", f"Merge pull request #{pull} from o/more")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")


def _growth(body: str) -> dict[str, list[str]]:
    """本文の積み重ねの表の、指標ごとの値（起票した時・今・起票からの差・直近の測りの増え）。"""
    lines = body.splitlines()
    start = lines.index("| 指標 | 起票した時 | 今 | 起票からの差 | 直近の測りの増え |") + 2
    rows = [line.strip("| ").split(" | ") for line in lines[start : lines.index("", start)]]
    return {label: values for label, *values in rows}


LINES = "コードの行数（空行を除く）"


def test_巡回と版上げのどちらが書き直しても_起票した時の値を引き継ぎ_起票からの差と直近の増えを本文の表に載せる(
    made: SimpleNamespace,
) -> None:
    _debt_over_the_limit(made)
    _patrol(made)
    (issue,) = made.hub.issues
    filed = _growth(issue["body"])
    assert filed[LINES] == ["18", "18", "+0", "+18"]
    _grow(made, 7)
    run_release.release("patch", made.work)  # 前のバージョンから比べるので、直近の増えは 38 行
    released = _growth(issue["body"])
    assert "v1.2.4" in issue["title"] and released[LINES] == ["18", "38", "+20", "+38"]
    git_sandbox.sh(made.work, "fetch", "-q", "origin")
    git_sandbox.sh(made.work, "reset", "-q", "--hard", "origin/main")
    _grow(made, 8)
    _patrol(made)  # 版上げのマージから比べるので、直近の増えは 20 行
    patrolled = _growth(issue["body"])
    assert _head(made)[:12] in issue["title"] and patrolled[LINES] == ["18", "58", "+40", "+20"]
    assert list(filed) == list(released) == list(patrolled) and len(made.hub.issues) == 1


OLD_TABLE = "| 指標 | 全体の前 | 全体の後 |\n| --- | --- | --- |\n| 重複の塊の数 | 1 | 2 |"


@pytest.mark.parametrize("body", [OLD_TABLE, None], ids=["前の形の表", "空の本文"])
@pytest.mark.parametrize("measure", [_patrol, lambda made: run_release.release("patch", made.work)], ids=["巡回", "版上げ"])
def test_起票した時の値が本文に無い_Issue_も_題と本文を今回の測定に書き直す(
    made: SimpleNamespace, measure: Callable[[SimpleNamespace], object], body: str | None
) -> None:
    _debt_over_the_limit(made)
    old = GitHubIssues.of(made.hub).create(OLD_DEBT, "")
    (issue,) = made.hub.issues
    issue["body"] = body
    measure(made)
    assert issue["title"] != OLD_DEBT and issue["number"] == old["number"]
    assert _growth(issue["body"])[LINES] == ["—", "18", "—", "+18"]


def test_測れなければ記録を書かずに理由を返す(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object) -> None:
        raise run_release.git.GitError("取得できない")

    monkeypatch.setattr(debt_run.base_span, "refresh_base", broken)
    got = debt_run.patrol(made.work, TRIGGER)
    assert got["status"] == "stopped" and "取得できない" in got["metrics"]["debt"]["error"]
    assert _record(made) is None


def test_版上げの測りの後は_その版上げのマージが巡回の起点になる(made: SimpleNamespace) -> None:
    run_release.release("patch", made.work)
    merged = next(p for p in made.hub.prs if p.merged).merge_sha
    assert _record(made)["commit"] == merged


def test_終わった測りの結果を読む(tmp_path: Path) -> None:
    (tmp_path / debt_run.OUT).write_text(
        'ログ\n{"tool": "supervisor", "status": "ok", "summary": "測った", "metrics": {"debt": {"filed": ["u"], "error": null}}}\n'
    )
    assert debt_run.patrol_ended(tmp_path) == {"filed": ["u"], "error": None, "summary": "測った"}
    (tmp_path / debt_run.OUT).write_text("")
    (tmp_path / debt_run.ERR).write_text("Traceback\nKeyError: x\n")
    got = debt_run.patrol_ended(tmp_path)
    assert got["filed"] == [] and "KeyError: x" in got["error"]


def _merge_code(made: SimpleNamespace, branch: str) -> None:
    """本数の数え方と同じ題のマージで、上限（既定 300 行）を超え、重複のあるコードを `branch` へ入れる。"""
    (made.work / "app.py").write_text("".join(f"value_{i} = {i}\n" for i in range(200)) * 2, encoding="utf-8")
    git_sandbox.sh(made.work, "add", "app.py")
    git_sandbox.sh(made.work, "commit", "-q", "-m", "Merge pull request #7 from o/app")
    git_sandbox.sh(made.work, "push", "-q", "origin", f"HEAD:{branch}")


def test_ブランチ戦略もバージョンも持たないリポジトリで_1_回目は起点を記録し_2_回目に測って起票する(made: SimpleNamespace) -> None:
    git_sandbox.sh(made.work, "rm", "-q", "-r", ".ndf", ".claude-plugin", "plugins")
    git_sandbox.sh(made.work, "commit", "-q", "-m", "設定の無いリポジトリ")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    assert (_patrol(made)["status"], made.hub.issues) == ("ok", [])
    start = _record(made)["commit"]
    assert start == _head(made)
    _merge_code(made, "main")
    assert _patrol(made)["status"] == "ok"
    (issue,) = made.hub.issues
    assert f"前に測ったコミット（{start[:12]}）" in issue["body"] and "1 本の PR" in issue["body"]


def test_既定ブランチでなくブランチ戦略のベースブランチを測る(made: SimpleNamespace) -> None:
    _develop_to_main(made)
    debt.write_measured(debt_run.patrol_folder(made.work), _head(made), debt.PATROLLED, "")
    _merge_code(made, "develop")
    got = _patrol(made)
    develop = git_sandbox.sh(made.origin, "rev-parse", "develop", strip=True)
    assert (got["status"], _record(made)["commit"]) == ("ok", develop), got["summary"]
    assert made.hub.issues[0]["title"].startswith(f"リファクタリング: develop {develop[:12]} ")


def test_計画の外の口が記録とコードの変更とマージの数を読み_子プロセスのオプションを受ける(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    git_sandbox.sh(made.work, "remote", "set-head", "origin", "main")
    world, main = World(1), str(made.work)
    start, asked = _head(made), []
    debt.write_measured(debt_run.patrol_folder(made.work), start, debt.PATROLLED, "")
    assert world.debt_lines(main, start) == 0
    _merge_code(made, "main")
    assert world.debt_lines(main, start) == 400
    monkeypatch.setattr(debt_run.base_span, "pulls_merged_after", lambda hub, branch, at: asked.append(branch) or [{}, {}])
    assert [world.debt_merged(main, "t"), world.debt_merged(main, "t")] == [2, 2]
    assert asked == ["main"]  # 先頭が変わらない間は、周ごとに GitHub の検索を使わない
    before = world.debt_record(main)
    world.touch_debt_record(main)
    assert world.debt_record(main)["commit"] == before["commit"]
    assert cli._parser().parse_args([debt_run.OPTION]).debt is True
