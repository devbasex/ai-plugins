"""依存の種類ごとの更新の担当（#7705 の決定 1・2）: 設定のファイルの有無でなく、動いた記録で決める。GitHub の応答は、実物を縮めた見本で置き換える。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest
from ndf.domains.queue.dependency_kinds import dependency_files
from ndf.domains.queue.dependency_owner import owners_of
from ndf.domains.queue.dependency_services import Repository, read_activities

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
NPM, WEB, ACTION, PY = "package.json", "web/package.json", ".github/workflows/ci.yml", "pyproject.toml"
RENOVATE_CI = {".github/workflows/renovate.yml": "steps:\n  - uses: renovatebot/github-action@v1\n"}
DEPENDABOT = {
    ".github/dependabot.yml": "updates:\n  - {package-ecosystem: npm, directory: /}\n  - {package-ecosystem: github-actions, directory: /}\n"
}
BOARD = """## Awaiting Schedule

 - [ ] <!-- unschedule-branch=renovate/lodash -->Update dependency lodash to v5

## Detected Dependencies

<details><summary>npm (1)</summary>
<blockquote>

<details><summary>package.json (2)</summary>

 - `chalk 4.0.0`
 - `lodash 4.0.0` → [Updates: `5.0.0`]
"""


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def item(number: int, login: str = "renovate[bot]", *, at: float, edits: tuple[tuple[float, str], ...] = (), **more: Any) -> dict[str, Any]:
    """bot か人が作った Issue か PR。`branch` があれば PR。`edits` は本文を書き換えた（何日前か・だれか）。"""
    return {"number": number, "login": login, "at": at, "edits": edits, "branch": None, "body": BOARD, "paths": [NPM], **more}


class Hub:
    """稼働の記録を持つ GitHub。`dependabot` と `renovate` は成功した実行（何日前か・名前かイベント）、`items` は Issue と PR。"""

    repo = "o/r"

    def __init__(self, dependabot: Any = (), renovate: Any = (), items: Any = ()) -> None:
        self.runs = {
            1: [{"name": f"{name} - Update #1", "created_at": ago(d), "event": "dynamic"} for d, name in dependabot],
            2: [{"name": "Renovate", "created_at": ago(d), "event": event} for d, event in renovate],
        }
        self.items = {i["number"]: i for i in items}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        assert method == "GET"
        if path.endswith("/actions/workflows"):
            paths = {1: "dynamic/dependabot/dependabot-updates", 2: ".github/workflows/renovate.yml"}
            return {"workflows": [{"id": n, "path": p} for n, p in paths.items()]}
        if path.endswith("/runs"):
            assert params["status"] == "success"  # 飛ばされた実行と失敗した実行は、GitHub が返さない
            return {"workflow_runs": self.runs[int(path.split("/")[-2])]}
        assert path == "/repos/o/r/issues"
        made = [i for i in self.items.values() if i["login"] == params["creator"]]
        return [
            {"number": n, "body": i["body"], "html_url": f"https://github.com/o/r/{'pull' if i['branch'] else 'issues'}/{n}"}
            for i in made
            if (n := i["number"])
        ]

    def nodes(self, numbers: Any, node: str, fields: str) -> dict[int, dict[str, Any]]:
        def one(i: dict[str, Any]) -> dict[str, Any]:
            who = [{"editedAt": ago(d), "editor": {"__typename": "Bot" if b == "renovate" else "User", "login": b}} for d, b in i["edits"]]
            return {
                **{"createdAt": ago(i["at"]), "body": i["body"], "userContentEdits": {"nodes": who}, "headRefName": i["branch"]},
                **{"author": {"login": i["login"].removesuffix("[bot]")}, "files": {"nodes": [{"path": p} for p in i["paths"]]}},
            }

        return {n: one(self.items[n]) for n in numbers}


def judge(
    hub: Hub,
    texts: Optional[dict[str, str]] = None,
    paths: tuple[str, ...] = (NPM, ACTION),
    before: Any = None,
    upgradable: Any = None,
    pulls: Any = (),
) -> dict[str, dict[str, Any]]:
    repo = Repository(dependency_files(paths), {} if texts is None else texts)
    return owners_of(repo.files, read_activities(hub, repo, pulls), {} if before is None else before, NOW, upgradable)  # type: ignore[arg-type]


def owners(rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    return {kind: row["owner"] for kind, row in rows.items()}


def config(**more: Any) -> dict[str, str]:
    return {"renovate.json": json.dumps(more)}


WEEKLY = [(d, "github_actions in /.") for d in (2, 9, 16)]


def test_PR_が無くても成功した実行のある種類だけを_外部サービスの担当にする() -> None:
    rows = judge(Hub(dependabot=WEEKLY), DEPENDABOT)
    assert owners(rows) == {"npm": "supervisor", "github-actions": "service"}  # 設定に npm があっても、動いた記録が無い
    assert (rows["github-actions"]["service"], rows["github-actions"]["last"]) == ("Dependabot", ago(2))
    assert "動いた記録が無い" in rows["npm"]["reason"] and "2026-12-28" in rows["github-actions"]["reason"]


def test_特定の依存の_PR_の作り直しは_種類の稼働に数えない() -> None:
    assert owners(judge(Hub(dependabot=[(1, "github_actions in / for actions/checkout")]), DEPENDABOT))["github-actions"] == "supervisor"


def test_飛ばされただけの_Renovate_は_設定があっても担当にしない() -> None:
    assert owners(judge(Hub(), {**config(), **RENOVATE_CI})) == {"npm": "supervisor", "github-actions": "supervisor"}


def test_Renovate_のワークフローが成功していれば担当にし_PR_のイベントの実行は数えない() -> None:
    texts = {**config(), **RENOVATE_CI}
    assert owners(judge(Hub(renovate=[(1, "schedule")]), texts)) == {"npm": "service", "github-actions": "service"}
    assert owners(judge(Hub(renovate=[(1, "pull_request")]), texts))["npm"] == "supervisor"


def test_外部サービスを使っていなければ_設定を足さなくても_ndf_supervisor_が受け持つ() -> None:
    rows = judge(Hub())
    assert owners(rows) == {"npm": "supervisor", "github-actions": "supervisor"}
    assert rows["npm"]["reason"] == "外部サービスを使っていない"


def test_依存の一覧に載る種類だけを_Renovate_の担当にする() -> None:
    board = item(5, at=40, edits=((1, "renovate"), (8, "renovate")))
    rows = judge(Hub(items=[board]), config())
    assert owners(rows) == {"npm": "service", "github-actions": "supervisor"} and rows["npm"]["last"] == ago(1)


def test_一覧の_Issue_が無ければ_bot_の_PR_で担当を決め_導入の提案は数えない() -> None:
    assert owners(judge(Hub(items=[item(6, at=2, branch="renovate/lodash")]), config()))["npm"] == "service"
    assert owners(judge(Hub(items=[item(6, at=2, branch="renovate/configure")]), config()))["npm"] == "supervisor"


def test_ほかの人が似せて作った一覧と_PR_と_一覧への書き込みは_稼働に数えない() -> None:
    faked = [item(5, "outsider", at=1), item(6, "outsider", at=1, branch="renovate/lodash")]
    assert owners(judge(Hub(items=faked), config()))["npm"] == "supervisor"
    touched = judge(Hub(items=[item(7, at=60, edits=((1, "outsider"),))]), config())
    assert touched["npm"]["last"] == ago(60)  # 人が書き換えた時刻では、動いたことにならない


def test_記録の無いディレクトリは_ndf_supervisor_の側に数える() -> None:
    rows = judge(Hub(dependabot=[(d, "npm_and_yarn in /.") for d in (1, 8)]), DEPENDABOT, (NPM, WEB))
    assert (rows["npm"]["owner"], rows["npm"]["uncovered"]) == ("service", ["/web"])


# --- 止まったかの判定 ---


@pytest.mark.parametrize(
    ("beats", "overdue"),
    [((13.9, 20.9), False), ((14.1, 21.1), True), ((34, ), False), ((36, ), True), ((2.9, 3.9), False), ((3.1, 4.1), True)],
)  # fmt: skip
def test_期限は記録の最も長い間隔の_2_倍で_3_日を下回らず_1_件だけなら_35_日とする(beats: tuple[float, ...], overdue: bool) -> None:
    rows = judge(Hub(dependabot=[(d, "npm_and_yarn in /.") for d in beats]), DEPENDABOT)
    assert rows["npm"]["overdue"] is overdue


def _silent(before: Optional[str] = "service", upgradable: Any = None, items: Any = ()) -> dict[str, Any]:
    past = {"owner": before, "service": "Renovate", "at": ago(50), "last": ago(40), "reason": "", "overdue": False, "uncovered": []}
    found = items or [item(5, at=50, edits=((40, "renovate"), (45, "renovate")))]
    return judge(Hub(items=found), config(), before={"npm": past} if before else None, upgradable=upgradable)["npm"]


@pytest.mark.parametrize(("before", "owner"), [("service", "service"), ("supervisor", "supervisor"), (None, "unknown")])
def test_期限を過ぎても_探した結果を渡されるまでは前の担当を変えない(before: Optional[str], owner: str) -> None:
    row = _silent(before)
    assert (row["owner"], row["last"]) == (owner, ago(40))
    if before == owner:
        assert row["at"] == ago(50)  # 決めた時刻も前のまま


def test_期限を過ぎて_出していない更新があるときだけ_止まったとみなして受け持つ() -> None:
    assert _silent(upgradable={"npm": []})["owner"] == "service"  # 上げられるバージョンが無い
    assert _silent(upgradable={"npm": ["lodash"]})["owner"] == "service"  # 一覧の更新の行にある
    stopped = _silent(upgradable={"npm": ["lodash", "chalk"]})  # chalk は一覧にあるが、更新の行が無い
    assert stopped["owner"] == "supervisor" and "chalk" in stopped["reason"] and stopped["at"] == NOW.isoformat()


def test_動き始めたサービスには_次に見るときに担当を渡す() -> None:
    assert _silent("supervisor", items=[item(5, at=1)])["owner"] == "service"


# --- 人が外した種類 ---


@pytest.mark.parametrize(
    "texts",
    [
        config(npm={"enabled": False}),
        config(packageRules=[{"matchManagers": ["npm"], "enabled": False}]),
        config(ignorePaths=["package.json"]),
        config(enabledManagers=["pep621"]),
        {"renovate.json5": "{\n  // npm は人が上げる\n  npm: {enabled: false,},\n}"},
        {".github/dependabot.yml": "updates:\n  - {package-ecosystem: npm, directory: /, ignore: [{dependency-name: '*'}]}\n"},
        {".github/dependabot.yml": "updates:\n  - {package-ecosystem: npm, directory: /, open-pull-requests-limit: 0}\n"},
    ],
)
def test_人が外した種類は_サービスが動いていなくても受け持たない(texts: dict[str, str]) -> None:
    row = judge(Hub(), texts, (NPM,))["npm"]
    assert row["owner"] == "excluded" and "人が対象から外した" in row["reason"]


def test_一部の依存だけの除外では_種類を外したとみなさない() -> None:
    texts = config(packageRules=[{"matchManagers": ["npm"], "matchPackageNames": ["chalk"], "enabled": False}])
    assert owners(judge(Hub(), texts))["npm"] == "supervisor"


def test_ほかのサービスの設定に載る種類は_除外でなく分担と読む() -> None:
    texts = {**config(enabledManagers=["npm"]), **DEPENDABOT}
    assert owners(judge(Hub(dependabot=WEEKLY), texts))["github-actions"] == "service"
    assert owners(judge(Hub(), texts))["github-actions"] == "supervisor"  # Dependabot が動いていなければ受け持つ


def test_設定か実行の名前を読めなければ_動いていないと決めず_前の担当のままにする() -> None:
    assert owners(judge(Hub(), {"renovate.json": "{"})) == {"npm": "unknown", "github-actions": "unknown"}
    assert owners(judge(Hub(dependabot=[(1, "新しい形の名前")]), DEPENDABOT))["npm"] == "unknown"


def test_ファイルの無い種類は担当を決めない() -> None:
    assert judge(Hub(), DEPENDABOT, ("README.md",)) == {}
