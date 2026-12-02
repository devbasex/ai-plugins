"""`ndf ci queue-setup` の読み取り・提示・許可の回答（#5099 の決定 4。受け入れ条件 3・4）。

偽の GitHub（`SetupHub`）でルールセット・規則・固定先・コメントを返し、ネットワークへ出ない。提示と回答では PUT が送られないことと、
提示・許可のコメントの形を確かめる。適用（`--apply`）は `test_ci_cli_queue_setup_apply.py` が確かめ、この偽物と世界を使う。
"""

from __future__ import annotations

import base64
import copy
import re
from types import SimpleNamespace
from typing import Any, Optional
from urllib.parse import quote

import pytest

from ndf import ci_cli, ci_queue_check, ci_setup, identity
from ndf.adapters import github
from ndf.adapters.github import GitHubError, Viewer
from ndf.contracts import causes
from ndf.core import ruleset_permission as rp
from ndf.core.merge_method import QUEUE_TEMPLATE

REPO, OTHER, PINNED = "o/r", "o/r2", "o/ci"
PIN_PATH = "ci/ndf-release-queue-check.yml"
PIN_SHA = "a" * 40
TAG = "ndf--v11.2.1"
NDF_REPO = "devbasex/ai-plugins"
BOT = Viewer("ndf-bot", 99)


def _b64(text: str) -> dict:
    return {"content": base64.b64encode(text.encode()).decode()}


def _copy_text(tag: str = TAG) -> str:
    return (identity.ROOT / QUEUE_TEMPLATE).read_text(encoding="utf-8").replace("NDF_TAG", tag)


def _queue_rule(ruleset: int, grouping: str, source: str = "Repository", owner: str = REPO) -> dict:
    params = {"grouping_strategy": grouping, "merge_method": "MERGE"}
    return {"type": "merge_queue", "ruleset_id": ruleset, "ruleset_source_type": source, "ruleset_source": owner, "parameters": params}


class World:
    """偽の GitHub の状態（リポジトリをまたいで共有する）。`routes` は (メソッド, パス) から応答（例外なら投げる）。"""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Any] = {}
        self.comments: dict[tuple[str, int], list[dict]] = {}
        self.visibility: dict[str, str] = {REPO: "PRIVATE", OTHER: "PRIVATE"}
        self.open: dict[tuple[str, str], list[tuple[int, str]]] = {}
        self.sent: list[tuple[str, str]] = []
        self.made = 1000
        # コメントの一覧が `github.list-pages` ページを超える件数（`pages` がこの件数を超えたら GitHubError。None は上限なし）
        self.cap: Optional[int] = None
        self.config = SimpleNamespace(base_url="https://api.github.com/")
        # ルールセットの書き込み（PUT）: `put_error` があれば投げ、無ければ GET の応答を書き換える。`after_put` は書き込みの後に
        # 別の管理者の変更を重ねる。`fail_post` はコメントの書き込みを、本文がその文字列で始まるときに失敗させる
        self.put_error: Optional[Exception] = None
        self.after_put: Optional[Any] = None
        self.fail_post: Optional[str] = None
        # コメントを書いた直後に呼ぶ（本文を受ける）。書き込みの直前までに別の管理者の変更を重ねるのに使う
        self.after_post: Optional[Any] = None
        # 管理者のアカウント（None なら全員）
        self.admins: Optional[set[str]] = None
        # 書き手の権限の照会（`permission_strict`）を失敗させる例外（None なら `admins` で判定する）
        self.permission_error: Optional[Exception] = None
        self.put_bodies: list[dict] = []
        # 書き込み（PUT）の順番を待つ間に呼ぶ（別の管理者の変更を待ちの間に重ねる）。`put_once` は PUT ごとに、送り直さない書き手で送ったか
        self.while_waiting: Optional[Any] = None
        self.put_once: list[bool] = []


class SetupHub:
    """`ndf ci queue-setup` が使う `GitHub` の部分だけを持つ偽物。`api` に `World` を受ける（`GitHub(repo, api)` と同じ並び）。"""

    def __init__(self, repo: str, api: World) -> None:
        self.repo, self.api = repo, api

    # `sending_once` が作った書き手だけが持つ、PUT を送る直前に呼ぶ突き合わせ
    before_send: Any = None

    def sending_once(self, before_send: Any) -> "SetupHub":
        once = SetupHub(self.repo, self.api)
        once.before_send = before_send
        return once

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None, headers: Any = None) -> Any:
        w = self.api
        if method == "PUT":  # 書き込みの順番を待ってから、送る直前に `before_send` を呼ぶ（`github_limits.once_client` と同じ順）
            w.put_once.append(self.before_send is not None)
            if w.while_waiting is not None:
                w.while_waiting()
            if self.before_send is not None:
                self.before_send()
        w.sent.append((method, path))
        if method == "POST" and path.startswith(f"/repos/{self.repo}/issues/") and path.endswith("/comments"):
            if w.fail_post is not None and payload["body"].startswith(w.fail_post):
                raise GitHubError(f"{method} {path}: Server Error", status=502)
            number = int(path.split("/")[-2])
            _add_comment(w, self.repo, number, payload["body"])
            made = {"id": w.made, "html_url": w.comments[(self.repo, number)][-1]["url"]}
            if w.after_post is not None:
                w.after_post(payload["body"])
            return made
        if method == "GET" and path.startswith(f"/repos/{self.repo}/issues/comments/"):
            cid = int(path.rsplit("/", 1)[-1])
            found = next(
                (_rest_comment(self.repo, n, c) for (r, n), cs in w.comments.items() if r == self.repo for c in cs if c["id"] == cid), None
            )
            if found is None:
                raise GitHubError(f"{method} {path}: Not Found", status=404)
            return found
        if method == "PUT" and "/rulesets/" in path:
            if w.put_error is not None:
                raise w.put_error
            w.put_bodies.append(copy.deepcopy(payload))
            stored = w.routes[("GET", path)]
            stored.update({k: copy.deepcopy(v) for k, v in payload.items()} | {"updated_at": "2026-12-02T03:00:00Z"})
            if w.after_put is not None:
                w.after_put(stored)
            return copy.deepcopy(stored)
        got = w.routes.get((method, path))
        if got is None:
            raise GitHubError(f"{method} {path}: Not Found", status=404)
        if isinstance(got, Exception):
            raise got
        return copy.deepcopy(got)

    def pages(self, path: str, query: Optional[dict] = None) -> list:
        m = re.fullmatch(rf"/repos/{re.escape(self.repo)}/issues/(\d+)/comments", path)
        if m is None:
            return self.rest("GET", path)
        self.api.sent.append(("GET", path))
        since = query["since"] if query is not None and "since" in query else ""
        rows = [_rest_comment(self.repo, int(m[1]), c) for c in self.api.comments.get((self.repo, int(m[1])), []) if c["at"] >= since]
        if self.api.cap is not None and len(rows) > self.api.cap:
            raise GitHubError(f"{path} が github.list-pages ページを超える")
        return rows

    def branch_rules(self, branch: str) -> list[dict]:
        return self.pages(f"/repos/{self.repo}/rules/branches/{quote(branch, safe='')}")

    def graphql(self, query: str, variables: dict) -> dict:
        self.api.sent.append(("GRAPHQL", "nodes"))
        every = {f"IC_{c['id']}": c for cs in self.api.comments.values() for c in cs}
        nodes = [
            {
                "comment_id": c["id"], "body": c["body"], "url": c["url"], "last_edited_at": c.get("edited"),
                "includes_created_edit": False, "created_at": c["at"],
                "author": {"login": c["author"].login, "databaseId": c["author"].account_id},
            }
            for c in (every.get(i) for i in variables["ids"]) if c is not None
        ]  # fmt: skip
        return {"nodes": nodes}

    def visibilities(self, repos: Any) -> dict[str, str]:
        return {r: self.api.visibility.get(r, "UNKNOWN") for r in repos}

    def viewer(self) -> Viewer:
        return BOT

    def comment(self, comment_id: int) -> Any:
        return self.rest("GET", f"/repos/{self.repo}/issues/comments/{comment_id}")

    def open_heads(self, base: str) -> list[tuple[int, str]]:
        return self.api.open.get((self.repo, base), [])

    def permission(self, login: str) -> str:
        return "admin" if self.api.admins is None or login in self.api.admins else "write"

    def permission_strict(self, login: str) -> str:
        if self.api.permission_error is not None:
            raise self.api.permission_error
        return self.permission(login)


def _add_comment(w: World, repo: str, number: int, body: str, author: Viewer = BOT, at: str = "") -> dict:
    """コメントを足す。`at`（作成時刻）を省けば、ルールセットの更新（`RULESET_UPDATED`）より後の、足した順に進む時刻にする。"""
    w.made += 1
    url = f"https://github.com/{repo}/issues/{number}#issuecomment-{w.made}"
    at = at if at else f"2026-12-02T01:{w.made // 60 % 60:02d}:{w.made % 60:02d}Z"
    c = {"id": w.made, "body": body, "url": url, "author": author, "at": at}
    w.comments.setdefault((repo, number), []).append(c)
    return c


def _rest_comment(repo: str, number: int, c: dict) -> dict:
    """REST の形のコメント（`GET /issues/comments/<id>`・`GET /issues/<n>/comments` の 1 件）。"""
    user = {"login": c["author"].login, "id": c["author"].account_id}
    issue = f"https://api.github.com/repos/{repo}/issues/{number}"
    return {
        "id": c["id"],
        "node_id": f"IC_{c['id']}",
        "body": c["body"],
        "html_url": c["url"],
        "user": user,
        "issue_url": issue,
        "created_at": c["at"],
    }


# ルールセットの最終更新の時刻。これより前のコメントは、提示の打ち直しの確かめで読まない
RULESET_UPDATED = "2026-12-02T00:30:00Z"


def _old_comments(w: World, count: int, number: int = 5) -> None:
    """ルールセットの更新より前の、ほかの人のコメントを `count` 件足す（履歴の長い PR を作る）。"""
    for i in range(count):
        _add_comment(w, REPO, number, f"old {i}", Viewer("carol", 7), f"2026-12-01T00:00:{i % 60:02d}Z")


def _world(grouping: str = "HEADGREEN", org: bool = False) -> World:
    """`o/r` の `main` に、リポジトリのルールセット 7（merge queue）が当たる。`org` なら組織 `o` のルールセット 70 も当たり、
    組織の `o/r`・`o/r2` に適用される。固定先 `o/ci` には、タグを置換した正しいコピーがある（B1〜B6 を全部満たす）。"""
    w = World()
    r = w.routes
    r[("GET", f"/repos/{REPO}")] = {"id": 1, "default_branch": "main", "visibility": "private"}
    project = (identity.ROOT.parents[1] / ".ndf" / "project.json").read_text(encoding="utf-8")  # production は main
    r[("GET", f"/repos/{REPO}/contents/.ndf/project.json")] = _b64(project)
    rules = [_queue_rule(7, grouping)]
    ruleset7 = {
        "id": 7,
        "updated_at": RULESET_UPDATED,
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": [_queue_rule(7, grouping)],
    }
    r[("GET", f"/repos/{REPO}/rulesets/7")] = ruleset7
    # リポジトリの根を読める（.github/workflows が無いのは、権限が無いからでなくディレクトリが無いから）
    r[("GET", f"/repos/{REPO}/contents")] = [{"type": "file", "path": "README.md"}]
    if org:
        rules.append(
            {"type": "pull_request", "ruleset_id": 70, "ruleset_source_type": "Organization", "ruleset_source": "o", "parameters": {}}
        )
        conditions = {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}, "repository_name": {"include": ["~ALL"], "exclude": []}}
        r[("GET", "/orgs/o/rulesets/70")] = {
            "id": 70,
            "updated_at": RULESET_UPDATED,
            "conditions": conditions,
            "rules": [{"type": "pull_request", "parameters": {}}],
        }
        r[("GET", "/orgs/o/repos")] = [{"name": "r", "id": 1, "default_branch": "main"}, {"name": "r2", "id": 2, "default_branch": "main"}]
        r[("GET", "/orgs/o")] = {"public_repos": 0, "total_private_repos": 2}
        r[("GET", f"/repos/{OTHER}/rules/branches/main")] = [_queue_rule(8, "ALLGREEN", owner=OTHER)]
        r[("GET", f"/repos/{OTHER}/contents")] = [{"type": "file", "path": "README.md"}]
    r[("GET", f"/repos/{REPO}/rules/branches/main")] = rules
    r[("GET", f"/repos/{PINNED}")] = {"id": 5, "visibility": "private"}
    r[("GET", f"/repos/{PINNED}/actions/permissions/access")] = {"access_level": "organization"}
    r[("GET", f"/repos/{PINNED}/commits")] = [{"sha": PIN_SHA}]
    r[("GET", f"/repos/{PINNED}/contents/{PIN_PATH}")] = _b64(_copy_text())
    r[("GET", f"/repos/{NDF_REPO}/git/ref/tags/{TAG}")] = {"ref": f"refs/tags/{TAG}"}
    source = ci_setup._QUEUE_CHECK_SOURCE
    r[("GET", f"/repos/{NDF_REPO}/contents/{source}")] = _b64(open(ci_queue_check.__file__, encoding="utf-8").read())
    return w


@pytest.fixture
def run(monkeypatch, capsys, last_result, tmp_path):
    """`ndf ci queue-setup <argv>` を偽の GitHub で打ち、（終了コード、結果 JSON）を返す関数。"""
    return make_run(monkeypatch, capsys, last_result, tmp_path)


def make_run(monkeypatch, capsys, last_result, tmp_path):
    """`run` の中身（適用のテストのフィクスチャも使う）。会話の回答の原文と変更前の JSON は `tmp_path` に置く。"""
    monkeypatch.setattr(ci_cli, "GitHub", SetupHub)
    monkeypatch.setattr(ci_setup, "_original_dir", lambda scope: tmp_path)
    holder: dict[str, World] = {}

    def go(world: World, *argv: str) -> tuple[int, dict]:
        monkeypatch.setattr(github, "client", lambda **_: world)
        holder["w"] = world
        code = ci_cli.main(["queue-setup", *argv])
        return code, last_result(capsys.readouterr().out)

    return go


ORG_ARGS = ("--repo", REPO, "--org", "o", "--workflow-repo", PINNED, "--workflow-path", PIN_PATH)


def _changes(out: dict) -> dict[str, str]:
    return {c["kind"]: c["change"] for c in out["outputs"]["changes"]}


def _codes(out: dict) -> dict[str, str]:
    return {m["code"]: m["state"] for m in out["outputs"]["missing"]}


def _writes(world: World) -> list[tuple[str, str]]:
    """書き込みの要求（POST・PUT など）。GET と、コメントの編集の情報の読み取り（GRAPHQL）は数えない。"""
    return [s for s in world.sent if s[0] not in ("GET", "GRAPHQL")]


# --- 読み取り ------------------------------------------------------------------------------------------------------------


def test_5099_the_repository_form_of_ai_plugins_reads_zero_changes_with_blocked_only_and_no_next(run) -> None:
    """ai-plugins の形（リポジトリのルールセットだけ・ALLGREEN）では、足せる変更は 0 件で、満たさない条件は blocked だけ、next は無い。"""
    world = _world("ALLGREEN")
    code, out = run(world, "--repo", REPO)
    assert code == 0
    assert out["outputs"]["changes"] == []
    assert set(_codes(out).values()) == {ci_setup.BLOCKED}
    assert "next" not in out
    assert _writes(world) == []


def test_5099_change_a_is_offered_for_a_headgreen_queue_and_next_presents_it_with_the_target(run) -> None:
    world = _world("HEADGREEN")
    code, out = run(world, "--repo", REPO)
    assert code == 0
    (change,) = out["outputs"]["changes"]
    assert change["kind"] == "A" and change["owner"] == "repository" and change["ruleset"] == 7
    assert change["added"][0]["parameters"]["grouping_strategy"] == "ALLGREEN"
    argv = out["next"]["argv"]
    assert argv[:5] == ["ndf", "ci", "queue-setup", "--permit", "--present"]
    assert ["--repo", REPO] == argv[argv.index("--repo") : argv.index("--repo") + 2]
    assert out["next"]["ask"] == ["on"]


def test_5099_change_b_is_offered_when_b1_to_b6_hold_and_has_a_different_identifier_from_a(run) -> None:
    """A と B は別の識別子で出る（A を出す世界と B を出す世界で識別子が違う。B は組織のルールセットを指す）。"""
    _, with_a = run(_world("HEADGREEN"), "--repo", REPO)
    code, with_b = run(_world("ALLGREEN", org=True), *ORG_ARGS)
    assert code == 0
    assert set(_changes(with_b)) == {"B"}
    (b,) = with_b["outputs"]["changes"]
    assert b["owner"] == "organization" and b["org"] == "o" and b["ruleset"] == 70 and b["repos"] == 2
    assert [r["type"] for r in b["added"]] == ["workflows", "required_status_checks"]
    assert b["added"][0]["parameters"]["workflows"] == [{"repository_id": 5, "path": PIN_PATH, "sha": PIN_SHA}]
    assert _changes(with_a)["A"] != b["change"]
    assert with_b["outputs"]["template"] == {"repo": PINNED, "path": PIN_PATH, "sha": PIN_SHA, "same": True}


def _lack_b1(w: World, monkeypatch) -> None:
    w.routes[("GET", f"/repos/{OTHER}/rules/branches/main")] = [_queue_rule(8, "HEADGREEN", owner=OTHER)]


def _lack_b2(w: World, monkeypatch) -> None:
    w.routes[("GET", f"/repos/{PINNED}/contents/ci/other.yml")] = _b64(_copy_text())


def _lack_b3(w: World, monkeypatch) -> None:
    w.routes[("GET", f"/repos/{PINNED}/contents/{PIN_PATH}")] = _b64(_copy_text("NDF_TAG"))


def _lack_b4(w: World, monkeypatch) -> None:
    w.routes[("GET", f"/repos/{PINNED}/actions/permissions/access")] = {"access_level": "none"}


def _lack_b5(w: World, monkeypatch) -> None:
    path = ".github/workflows/check.yml"
    w.routes[("GET", f"/repos/{OTHER}/contents/.github/workflows")] = [{"type": "file", "path": path, "name": "check.yml"}]
    w.routes[("GET", f"/repos/{OTHER}/contents/{path}")] = _b64(_copy_text())


def _lack_b6(w: World, monkeypatch) -> None:
    w.open[(OTHER, "main")] = [(3, "b" * 40)]
    monkeypatch.setattr(ci_setup, "_live_approval", lambda hub, number, base, head: hub.repo == OTHER and number == 3)


@pytest.mark.parametrize(
    ("code", "lack"),
    [("B1", _lack_b1), ("B2", _lack_b2), ("B3", _lack_b3), ("B4", _lack_b4), ("B5", _lack_b5), ("B6", _lack_b6)],
)
def test_5099_change_b_is_neither_offered_nor_presented_when_one_of_b1_to_b6_is_missing(run, monkeypatch, code, lack) -> None:
    """B1〜B6 を 1 つずつ欠くと、B は読み取りにも出ず、提示も送られない。B1・B5・B6 は --repo 以外のリポジトリ（o/r2）だけで欠かす。"""
    _, full = run(_world("ALLGREEN", org=True), *ORG_ARGS)
    b_id = _changes(full)["B"]
    world = _world("ALLGREEN", org=True)
    lack(world, monkeypatch)
    args = ORG_ARGS if code != "B2" else (*ORG_ARGS[:-1], "ci/other.yml")
    _, out = run(world, *args)
    assert "B" not in _changes(out)
    assert _codes(out)[code] == ci_setup.PENDING
    assert out["next"]["argv"][:3] == ["ndf", "ci", "queue-setup"]  # 準備の後の打ち直し
    got, shown = run(world, *args, "--permit", "--present", "--on", "5", "--change", b_id)
    assert got == causes.exit_code("precondition")
    assert _writes(world) == []


def test_5099_b5_finds_a_copy_named_by_its_job_id_and_stops_on_an_unreadable_definition(run) -> None:
    """ジョブの name が無くジョブ ID が ndf-release-config の定義も既存のコピーで、読めない定義があれば B を出さない。"""
    world = _world("ALLGREEN", org=True)
    path = ".github/workflows/check.yml"
    world.routes[("GET", f"/repos/{OTHER}/contents/.github/workflows")] = [{"type": "file", "path": path, "name": "check.yml"}]
    world.routes[("GET", f"/repos/{OTHER}/contents/{path}")] = _b64("on: [merge_group]\njobs:\n  ndf-release-config:\n    runs-on: x\n")
    _, out = run(world, *ORG_ARGS)
    assert "B" not in _changes(out) and "o/r2" in next(m["reason"] for m in out["outputs"]["missing"] if m["code"] == "B5")
    world.routes[("GET", f"/repos/{OTHER}/contents/{path}")] = _b64("jobs: [")
    _, out = run(world, *ORG_ARGS)
    assert "B" not in _changes(out) and _codes(out)["B5"] == ci_setup.PENDING


def test_5099_b5_stops_when_the_contents_of_a_repository_cannot_be_read(run) -> None:
    """.github/workflows も根も 404 なら、ディレクトリが無いのでなく読む権限が無いとして B を出さない。"""
    world = _world("ALLGREEN", org=True)
    del world.routes[("GET", f"/repos/{OTHER}/contents")]
    _, out = run(world, *ORG_ARGS)
    assert "B" not in _changes(out) and "o/r2" in next(m["reason"] for m in out["outputs"]["missing"] if m["code"] == "B5")


def test_5099_b5_stops_reading_definitions_once_it_finds_the_check(run) -> None:
    world = _world("ALLGREEN", org=True)
    _lack_b5(world, None)
    listing = world.routes[("GET", f"/repos/{OTHER}/contents/.github/workflows")]
    listing.append({"type": "file", "path": ".github/workflows/later.yml", "name": "later.yml"})
    run(world, *ORG_ARGS)
    assert ("GET", f"/repos/{OTHER}/contents/.github/workflows/later.yml") not in world.sent


def test_5099_b4_rejects_an_internal_repository_for_a_private_pinned_repository(run) -> None:
    world = _world("ALLGREEN", org=True)
    world.visibility[OTHER] = "INTERNAL"
    _, out = run(world, *ORG_ARGS)
    assert "B" not in _changes(out) and "o/r2" in next(m["reason"] for m in out["outputs"]["missing"] if m["code"] == "B4")


def test_5099_an_unresolved_reach_does_not_read_each_repository(run) -> None:
    """適用範囲を読み切れなければ、リポジトリごとの規則・ワークフロー・PR を読まない。"""
    world = _world("ALLGREEN", org=True)
    world.routes[("GET", "/orgs/o")] = {"public_repos": 0, "total_private_repos": 3}
    _, out = run(world, *ORG_ARGS)
    assert set(_codes(out)) == {"reach"}
    assert not [p for _, p in world.sent if p.startswith(f"/repos/{OTHER}/") or "/contents/.github" in p]


def test_5099_b4_rejects_a_pinned_repository_in_another_organization(run) -> None:
    world = _world("ALLGREEN", org=True)
    for (m, path), v in list(world.routes.items()):
        if path.startswith(f"/repos/{PINNED}"):
            world.routes[(m, path.replace(PINNED, "x/ci"))] = v
    _, out = run(world, *ORG_ARGS[:-3], "x/ci", *ORG_ARGS[-2:])
    assert "B" not in _changes(out) and _codes(out)["B4"] == ci_setup.PENDING


def test_5099_change_b_keeps_the_existing_required_checks_and_workflows_of_the_org_ruleset(run) -> None:
    world = _world("ALLGREEN", org=True)
    kept_check = {"context": "build", "integration_id": 1}
    kept_flow = {"repository_id": 9, "path": ".github/workflows/lint.yml", "sha": "c" * 40}
    world.routes[("GET", "/orgs/o/rulesets/70")]["rules"] += [
        {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": True, "required_status_checks": [kept_check]}},
        {"type": "workflows", "parameters": {"do_not_enforce_on_create": True, "workflows": [kept_flow]}},
    ]  # fmt: skip
    _, out = run(world, *ORG_ARGS)
    (b,) = out["outputs"]["changes"]
    flows, checks = (r["parameters"] for r in b["added"])
    assert flows["workflows"][0] == kept_flow and flows["do_not_enforce_on_create"] is True and len(flows["workflows"]) == 2
    assert checks["required_status_checks"][0] == kept_check and checks["strict_required_status_checks_policy"] is True


def test_5099_change_b_is_not_offered_when_the_token_cannot_list_every_repository_of_the_org(run) -> None:
    world = _world("ALLGREEN", org=True)
    world.routes[("GET", "/orgs/o")] = {"public_repos": 0, "total_private_repos": 3}
    _, out = run(world, *ORG_ARGS)
    assert "B" not in _changes(out) and _codes(out)["reach"] == ci_setup.PENDING


def test_5099_the_reach_lists_the_repositories_and_branches_with_the_digest_of_the_presentation(run) -> None:
    world = _world("ALLGREEN", org=True)
    _, out = run(world, *ORG_ARGS)
    (b,) = out["outputs"]["changes"]
    assert b["reach"]["branches"] == {REPO: ["main"], OTHER: ["main"]}
    _, shown = run(world, *out["next"]["argv"][3:], "--on", "5")
    assert shown["outputs"]["presentation"]["reach"] == b["reach"]
    assert b["reach"]["digest"] in world.comments[(REPO, 5)][0]["body"]


def test_5099_the_rerun_read_after_preparing_b_keeps_the_org_ruleset(run) -> None:
    world = _world("ALLGREEN", org=True)
    _lack_b3(world, None)
    _, out = run(world, *ORG_ARGS)
    argv = out["next"]["argv"]
    assert argv[argv.index("--ruleset") + 1] == "70"


def test_5099_a_presentation_stopped_by_a_new_unmet_condition_says_what_to_fix(run, monkeypatch) -> None:
    _, full = run(_world("ALLGREEN", org=True), *ORG_ARGS)
    world = _world("ALLGREEN", org=True)
    _lack_b6(world, monkeypatch)
    code, out = run(world, *ORG_ARGS, "--permit", "--present", "--on", "5", "--change", _changes(full)["B"])
    assert code == causes.exit_code("precondition")
    assert "B6" in out["cause"]["detail"] and "o/r2#3" in out["cause"]["detail"]
    assert out["next"]["argv"][:3] == ["ndf", "ci", "queue-setup"] and "--permit" not in out["next"]["argv"]


def test_5099_the_branch_rules_are_read_once_per_run(run) -> None:
    world = _world("ALLGREEN", org=True)
    run(world, *ORG_ARGS)
    assert world.sent.count(("GET", f"/repos/{REPO}/rules/branches/main")) == 1


def test_5099_b3_rejects_a_copy_whose_tag_does_not_resolve(run) -> None:
    world = _world("ALLGREEN", org=True)
    del world.routes[("GET", f"/repos/{NDF_REPO}/git/ref/tags/{TAG}")]
    _, out = run(world, *ORG_ARGS)
    assert _codes(out)["B3"] == ci_setup.PENDING
    assert out["outputs"]["template"]["same"] is False


@pytest.mark.parametrize(("path", "need"), [(f"/repos/{REPO}/rulesets/7", "リポジトリの管理者"), ("/orgs/o/rulesets/70", "組織の管理者")])
def test_5099_an_unreadable_ruleset_stops_with_the_permission_it_needs(run, path, need) -> None:
    world = _world("ALLGREEN", org=True)
    world.routes[("GET", path)] = GitHubError("Forbidden", status=403)
    code, out = run(world, *ORG_ARGS)
    assert code == causes.exit_code("github")
    assert need in out["cause"]["detail"]
    assert _writes(world) == []


# --- 空の差分 ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "step",
    [("--present",), ("--answer", "--presentation", "0" * 64, "--by", "alice", "--route", "design_gate", "--evidence", "https://x/1")],
)
def test_5099_permit_on_an_empty_diff_stops_with_nothing_to_change_and_writes_nothing(run, step) -> None:
    world = _world("ALLGREEN")
    if step[0] == "--answer":  # 提示は前の状態（HEADGREEN）で書いたもの
        _, read = run(_world("HEADGREEN"), "--repo", REPO)
        before = _world("HEADGREEN")
        _, shown = run(before, "--repo", REPO, "--permit", "--present", "--on", "5", "--change", _changes(read)["A"])
        world.comments = before.comments
        step = ("--answer", "--presentation", shown["outputs"]["presentation"]["hash"], *step[3:])
        change = _changes(read)["A"]
    else:
        change = "0123456789abcdef"
    sent = len(_writes(world))
    code, out = run(world, "--repo", REPO, "--permit", *step, "--on", "5", "--change", change)
    assert code == causes.exit_code("precondition")
    assert "nothing_to_change" in out["cause"]["detail"]
    assert len(_writes(world)) == sent


# --- 提示と回答 ----------------------------------------------------------------------------------------------------------


def _present_a(run) -> tuple[World, dict, str]:
    world = _world("HEADGREEN")
    _, read = run(world, "--repo", REPO)
    change = _changes(read)["A"]
    code, out = run(world, *read["next"]["argv"][3:], "--on", "5")
    assert code == 0
    return world, out, change


def test_5099_present_writes_the_presentation_and_next_answers_with_the_comment_url(run) -> None:
    world, out, change = _present_a(run)
    (comment,) = world.comments[(REPO, 5)]
    assert comment["body"].startswith(rp.PRESENTATION_MARK)
    shown = out["outputs"]["presentation"]
    assert {k: shown[k] for k in ("hash", "url")} == {"hash": rp.presentation_hash(comment["body"]), "url": comment["url"]}
    assert shown["reach"]["branches"] == {REPO: ["main"]}
    argv = out["next"]["argv"]
    assert argv[argv.index("--on") + 1] == comment["url"] and argv[argv.index("--change") + 1] == change
    assert argv[argv.index("--repo") + 1] == REPO
    assert out["next"]["ask"] == ["by", "route"]
    assert [s for s in world.sent if s[0] == "PUT"] == []


def _chat(shown: dict, change: str, lead: str = "") -> tuple[str, ...]:
    statement = rp.approval_statement(shown["outputs"]["presentation"]["hash"], change, rp.Scope(REPO, None, 7), "alice")
    return ("--by", "alice", "--route", "chat", "--quote", f"{lead}{statement}", "--answered-at", "2026-12-02T10:00:00+09:00")


def test_5099_rerunning_present_and_answer_returns_the_same_comment_without_writing_again(run) -> None:
    world, shown, change = _present_a(run)
    _, once = run(world, *shown["next"]["argv"][3:], *_chat(shown, change))
    _, twice = run(world, *shown["next"]["argv"][3:], *_chat(shown, change))
    assert once["outputs"]["permission"] == twice["outputs"]["permission"]
    _, read = run(world, "--repo", REPO)
    _, present_again = run(world, *read["next"]["argv"][3:], "--on", "5")
    assert present_again["outputs"]["presentation"] == shown["outputs"]["presentation"]
    assert len(world.comments[(REPO, 5)]) == 2


def _requests(world: World, since: int) -> tuple[int, int]:
    """`since` 番目より後に送った、コメントの一覧の GET と GraphQL の数。"""
    sent = world.sent[since:]
    return len([p for m, p in sent if m == "GET" and p.endswith("/issues/5/comments")]), len([m for m, _ in sent if m == "GRAPHQL"])


def test_5099_present_reads_only_comments_after_the_ruleset_update_and_skips_an_edited_presentation(run) -> None:
    """初回の提示は、ルールセットの更新より後のコメントだけを一覧で 1 回読み、GraphQL は打たない。打ち直しは一覧 1 回と、同じ本文の
    コメントの編集の情報を読む GraphQL 1 回で前の提示を返す。編集された提示は回答の側が受け付けないので使わずに書き直す（r5-5）。"""
    world = _world("HEADGREEN")
    _old_comments(world, 5)
    world.cap = 3  # 古いコメントまで読むと上限を超える
    _, read = run(world, "--repo", REPO)
    mark = len(world.sent)
    code, shown = run(world, *read["next"]["argv"][3:], "--on", "5")
    assert code == 0, shown
    assert _requests(world, mark) == (1, 0)
    mark = len(world.sent)
    _, again = run(world, *read["next"]["argv"][3:], "--on", "5")
    assert again["outputs"]["presentation"] == shown["outputs"]["presentation"]
    assert _requests(world, mark) == (1, 1)
    assert len(world.comments[(REPO, 5)]) == 6
    world.comments[(REPO, 5)][-1]["edited"] = "2026-12-02T02:00:00Z"
    _, fresh = run(world, *read["next"]["argv"][3:], "--on", "5")
    assert fresh["outputs"]["presentation"]["url"] != shown["outputs"]["presentation"]["url"]
    assert len(world.comments[(REPO, 5)]) == 7


def test_5099_a_history_over_the_page_limit_goes_from_present_to_answer(run) -> None:
    """コメントが上限を超える PR でも、提示が返した URL から許可を記録でき、打ち直しても許可は 1 件のまま（r5-3）。"""
    world = _world("HEADGREEN")
    _old_comments(world, 5)
    world.cap = 3
    _, read = run(world, "--repo", REPO)
    change = _changes(read)["A"]
    _, shown = run(world, *read["next"]["argv"][3:], "--on", "5")
    for _ in range(2):
        code, out = run(world, *shown["next"]["argv"][3:], *_chat(shown, change))
        assert code == 0, out
    permissions = [c for c in world.comments[(REPO, 5)] if c["body"].startswith(rp.PERMISSION_MARK)]
    assert [c["url"] for c in permissions] == [out["outputs"]["permission"]]


def test_5099_present_writes_nothing_when_it_cannot_read_every_comment_it_has_to_check(run) -> None:
    """前の提示があるかを上限までに確かめきれなければ、新しく書かずに止まる（r5-4）。ルールセットの更新時刻が無いときも、
    更新より後のコメントが上限を超えるときも同じ。"""
    world = _world("HEADGREEN")
    _, read = run(world, "--repo", REPO)
    run(world, *read["next"]["argv"][3:], "--on", "5")
    for i in range(4):
        _add_comment(world, REPO, 5, f"later {i}", Viewer("carol", 7))
    world.cap = 3
    code, out = run(world, *read["next"]["argv"][3:], "--on", "5")
    assert code == causes.exit_code("github") and "書かない" in out["cause"]["detail"]
    assert len(world.comments[(REPO, 5)]) == 5
    fresh = _world("HEADGREEN")
    del fresh.routes[("GET", f"/repos/{REPO}/rulesets/7")]["updated_at"]
    _old_comments(fresh, 5)
    fresh.cap = 3
    _, read = run(fresh, "--repo", REPO)
    code, _ = run(fresh, *read["next"]["argv"][3:], "--on", "5")
    assert code == causes.exit_code("github")
    assert len(fresh.comments[(REPO, 5)]) == 5


def test_5099_an_answer_on_a_number_reads_the_list_and_asks_for_the_url_past_the_limit(run) -> None:
    """番号の --on は一覧から提示を探す。一覧が上限を超えれば、何も書かずに提示のコメントの URL を求めて止まる。"""
    world, shown, _ = _present_a(run)
    argv = list(shown["next"]["argv"][3:])
    argv[argv.index("--on") + 1] = "5"
    gate = ("--by", "alice", "--route", "release_gate", "--evidence", "https://x/1")
    code, out = run(world, *argv, *gate)
    assert code == 0, out
    _old_comments(world, 5)
    world.cap = 3
    code, out = run(world, *argv, *gate)
    assert code == causes.exit_code("github") and "outputs.presentation.url" in out["cause"]["detail"]
    assert len(world.comments[(REPO, 5)]) == 7


def test_5099_each_chat_answer_keeps_its_own_original_readable_only_by_the_owner(run, tmp_path) -> None:
    world, shown, change = _present_a(run)
    for lead in ("", "\n"):
        code, _ = run(world, *shown["next"]["argv"][3:], *_chat(shown, change, lead))
        assert code == 0
    kept = sorted(tmp_path.glob(f"{change}-*-answer.txt"))
    assert len(kept) == 2 and {p.read_text(encoding="utf-8")[:1] == "\n" for p in kept} == {True, False}
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in kept)


@pytest.mark.parametrize("route", rp.ROUTES)
def test_5099_the_three_routes_record_the_same_form_of_permission(run, route) -> None:
    world, shown, change = _present_a(run)
    digest = shown["outputs"]["presentation"]["hash"]
    scope = rp.Scope(REPO, None, 7)
    if route == rp.CHAT:
        statement = rp.approval_statement(digest, change, scope, "alice")
        extra = ("--quote", f"{statement}\n", "--answered-at", "2026-12-02T10:00:00+09:00")
    else:
        extra = ("--evidence", "https://github.com/o/r/pull/5#issuecomment-1")
    code, out = run(world, *shown["next"]["argv"][3:], "--by", "alice", "--route", route, *extra)
    assert code == 0, out
    body = world.comments[(REPO, 5)][-1]["body"]
    rec = rp.parse_ruleset_record(body, rp.PERMISSION_MARK)
    assert rec is not None and rec.raw(rp.ID) == change and rec.raw(rp.ROUTE) == route and rec.raw(rp.SHOWN_HASH) == digest
    assert out["outputs"]["permission"] == world.comments[(REPO, 5)][-1]["url"]
    assert out["next"]["argv"][3] == "--apply"
    assert [s for s in world.sent if s[0] == "PUT"] == []


def test_5099_a_permission_for_change_a_does_not_count_for_another_change(run) -> None:
    """A の許可の記録は、別の識別子の変更（B）の許可として数えない（`trusted_permission` は識別子で照らす）。"""
    world, shown, change = _present_a(run)
    digest = shown["outputs"]["presentation"]["hash"]
    run(world, *shown["next"]["argv"][3:], "--by", "alice", "--route", "release_gate", "--evidence", "https://x/1")
    edits = [
        rp.CommentEdit(c["id"], "ndf-bot", 99, c["body"], c["url"], None, False, "2026-12-02T00:00:00Z") for c in world.comments[(REPO, 5)]
    ]
    always = lambda *a: True  # noqa: E731
    assert rp.trusted_permission(edits, digest, change, rp.Scope(REPO, None, 7), always, always) is not None
    assert rp.trusted_permission(edits, digest, "f" * 16, rp.Scope(REPO, None, 7), always, always) is None


def test_5099_answering_with_an_identifier_of_another_change_stops(run) -> None:
    """A の提示に、今の変更でない識別子で回答しても、許可は書かれない。"""
    world, shown, change = _present_a(run)
    argv = list(shown["next"]["argv"][3:])
    argv[argv.index("--change") + 1] = "f" * 16
    code, _ = run(world, *argv, "--by", "alice", "--route", "release_gate", "--evidence", "https://x/1")
    assert code == causes.exit_code("precondition")
    assert len(world.comments[(REPO, 5)]) == 1


def test_5099_the_answer_takes_the_target_from_the_presentation_and_rejects_a_different_one(run) -> None:
    world, shown, change = _present_a(run)
    url = shown["outputs"]["presentation"]["url"]
    digest = shown["outputs"]["presentation"]["hash"]
    base = (
        "--permit",
        "--answer",
        "--change",
        change,
        "--presentation",
        digest,
        "--by",
        "alice",
        "--route",
        "release_gate",
        "--evidence",
        "https://x/1",
    )
    code, out = run(world, *base, "--on", url, "--base", "develop")
    assert code == causes.exit_code("precondition") and "--base" in out["cause"]["detail"]
    code, out = run(world, *base, "--on", url, "--repo", "o/elsewhere")
    assert code == causes.exit_code("precondition")
    code, out = run(world, *base, "--on", url)
    assert code == 0, out
    assert out["next"]["argv"][out["next"]["argv"].index("--repo") + 1] == REPO


def test_5099_the_same_number_in_another_repository_does_not_find_the_presentation(run) -> None:
    """同じ番号の PR が別のリポジトリにあっても、そのリポジトリの提示としては読まない（--on の番号はリポジトリの中でしか一意でない）。"""
    world, shown, change = _present_a(run)
    world.routes.update({(m, p.replace(REPO, "o/r3")): v for (m, p), v in world.routes.items() if p.startswith(f"/repos/{REPO}/")})
    digest = shown["outputs"]["presentation"]["hash"]
    url = shown["outputs"]["presentation"]["url"].replace(REPO, "o/r3")
    argv = ("--permit", "--answer", "--on", url, "--change", change, "--presentation", digest)
    code, out = run(world, *argv, "--by", "alice", "--route", "release_gate", "--evidence", "https://x/1")
    assert code == causes.exit_code("precondition")
    assert (("o/r3", 5)) not in world.comments


@pytest.mark.parametrize(
    ("extra", "kind"),
    [
        (("--route", "chat", "--evidence", "https://x/1", "--quote", "q", "--answered-at", "2026-12-02T10:00:00+09:00"), "precondition"),
        (("--route", "design_gate"), "invalid"),
        (("--route", "chat"), "invalid"),
    ],
)
def test_5099_route_arguments_are_checked_before_writing(run, extra, kind) -> None:
    world, shown, _ = _present_a(run)
    code, _ = run(world, *shown["next"]["argv"][3:], "--by", "alice", *extra)
    assert code == causes.exit_code(kind)
    assert len(world.comments[(REPO, 5)]) == 1


def test_5099_a_chat_answer_without_the_current_statement_is_not_recorded(run) -> None:
    world, shown, _ = _present_a(run)
    extra = ("--route", "chat", "--quote", "はい、お願いします", "--answered-at", "2026-12-02T10:00:00+09:00")
    code, out = run(world, *shown["next"]["argv"][3:], "--by", "alice", *extra)
    assert code == causes.exit_code("precondition")
    assert len(world.comments[(REPO, 5)]) == 1


def _refused_quotes(statement: str) -> list[str]:
    return [f"「{statement}」とは書きません。許可しません", f"{statement}。ただし適用は来週にしてください"]


def test_5099_a_chat_answer_must_be_only_the_statement_and_quoting_it_to_refuse_is_not_a_permission(run) -> None:
    """承認の文を引用して拒否した回答・条件を足した回答は、許可を書かずに止まり、承認の文だけを返してもらうよう案内する（r1-1・r3-3）。"""
    world, shown, change = _present_a(run)
    statement = rp.approval_statement(shown["outputs"]["presentation"]["hash"], change, rp.Scope(REPO, None, 7), "alice")
    for quote_text in _refused_quotes(statement):
        extra = ("--by", "alice", "--route", "chat", "--quote", quote_text, "--answered-at", "2026-12-02T10:00:00+09:00")
        code, out = run(world, *shown["next"]["argv"][3:], *extra)
        assert code == causes.exit_code("precondition") and "next" not in out
        assert "承認の文だけ" in out["cause"]["detail"] and statement in out["cause"]["detail"]
        assert len(world.comments[(REPO, 5)]) == 1
    code, out = run(world, *shown["next"]["argv"][3:], *_chat(shown, change))
    assert code == 0, out
    assert len(world.comments[(REPO, 5)]) == 2


def _org_with_existing_items(world: World) -> tuple[dict, dict]:
    kept_check = {"context": "secret-build", "integration_id": 1}
    kept_flow = {"repository_id": 9, "path": ".github/workflows/hidden-lint.yml", "sha": "c" * 40}
    world.routes[("GET", "/orgs/o/rulesets/70")]["rules"] += [
        {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": True, "required_status_checks": [kept_check]}},
        {"type": "workflows", "parameters": {"do_not_enforce_on_create": True, "workflows": [kept_flow]}},
    ]  # fmt: skip
    return kept_check, kept_flow


def test_5099_the_presentation_of_b_shows_only_the_added_items_not_the_existing_ones(run) -> None:
    """提示のコメントに載るのは今回足す workflows の 1 件（パスと SHA）と ndf-release-config だけ。既存の項目と固定先の ID を含む
    全体は識別子が縛る（r2-4・r5-2）。"""
    world = _world("ALLGREEN", org=True)
    kept_check, kept_flow = _org_with_existing_items(world)
    _, out = run(world, *ORG_ARGS)
    run(world, *out["next"]["argv"][3:], "--on", "5")
    body = world.comments[(REPO, 5)][0]["body"]
    for secret in ("secret-build", "hidden-lint.yml", "c" * 40, '"repository_id"', PINNED, PIN_PATH, PIN_SHA):
        assert secret not in body  # 非公開の固定先の ID・名前・パス・SHA も載せない（r5-2・r5-1）
    rec = rp.parse_ruleset_record(body, rp.PRESENTATION_MARK)
    assert rec is not None
    flows, checks = (r["parameters"] for r in rec.data(rp.ADDED_RULES))
    assert flows == {"workflows": [rp.HIDDEN_PIN]}
    assert [c["context"] for c in checks["required_status_checks"]] == ["ndf-release-config"]
    (b,) = out["outputs"]["changes"]
    assert rec.raw(rp.CHANGE) == b["change"] and kept_flow in b["added"][0]["parameters"]["workflows"]
    assert kept_check in b["added"][1]["parameters"]["required_status_checks"]


def _present_b(run, world: World) -> dict:
    _, out = run(world, *ORG_ARGS)
    code, shown = run(world, *out["next"]["argv"][3:], "--on", "5")
    assert code == 0, shown
    return shown


@pytest.mark.parametrize(("visibility", "named"), [("private", False), ("internal", False), (None, False), ("public", True)])
def test_5099_the_pinned_repository_name_is_shown_only_when_it_is_public(run, visibility, named) -> None:
    """固定先の完全名は、公開か書き先と同じリポジトリのときだけ載せる。非公開・可視性を読めないときは伏せる（r1-5）。"""
    world = _world("ALLGREEN", org=True)
    info = world.routes[("GET", f"/repos/{PINNED}")]
    info.pop("visibility")
    if visibility is not None:
        info["visibility"] = visibility
    shown = _present_b(run, world)
    body = world.comments[(REPO, 5)][0]["body"]
    for value in (PINNED, PIN_PATH, PIN_SHA):  # 伏せるときは名前・パス・SHA のどれも載せない（r5-1）
        assert (value in body) is named
    assert '"repository_id"' not in body and rp.ruleset_digest(PINNED) not in body
    argv = shown["next"]["argv"]
    assert argv[argv.index("--workflow-repo") + 1] == PINNED
    code, out = run(world, *argv[3:], "--by", "alice", "--route", "release_gate", "--evidence", "https://x/1")
    assert code == 0, out
    nxt = out["next"]["argv"]
    assert nxt[nxt.index("--workflow-repo") + 1] == PINNED
    assert PINNED not in world.comments[(REPO, 5)][-1]["body"]  # 許可のコメントは固定先を持たない


def test_5099_a_hidden_pinned_repository_must_be_named_to_answer(run) -> None:
    world = _world("ALLGREEN", org=True)
    shown = _present_b(run, world)
    argv = list(shown["next"]["argv"][3:])
    at = argv.index("--workflow-repo")
    del argv[at : at + 2]
    code, out = run(world, *argv, "--by", "alice", "--route", "release_gate", "--evidence", "https://x/1")
    assert code == causes.exit_code("precondition") and "--workflow-repo" in out["cause"]["detail"]
    argv[at:at] = ["--workflow-repo", "o/other-ci"]
    code, _ = run(world, *argv, "--by", "alice", "--route", "release_gate", "--evidence", "https://x/1")
    assert code == causes.exit_code("precondition")
    # 提示はパスも伏せる: 名前が合っても、別のパスなら変更の識別子が合わず許可を書かない（r5-1）
    argv[at + 1] = PINNED
    path_at = argv.index("--workflow-path")
    argv[path_at + 1] = "ci/other.yml"
    code, _ = run(world, *argv, "--by", "alice", "--route", "release_gate", "--evidence", "https://x/1")
    assert code == causes.exit_code("precondition")
    assert len(world.comments[(REPO, 5)]) == 1


def test_5099_the_pinned_repository_name_is_shown_when_it_is_the_written_repository(run) -> None:
    world = _world("ALLGREEN", org=True)
    own = world.routes[("GET", f"/repos/{REPO}")]
    for (m, path), v in list(world.routes.items()):
        if path.startswith(f"/repos/{PINNED}"):
            world.routes[(m, path.replace(PINNED, REPO))] = v
    world.routes[("GET", f"/repos/{REPO}")] = {**own, "id": 5}
    _, out = run(world, *ORG_ARGS[:-3], REPO, *ORG_ARGS[-2:])
    run(world, *out["next"]["argv"][3:], "--on", "5")
    rec = rp.parse_ruleset_record(world.comments[(REPO, 5)][0]["body"], rp.PRESENTATION_MARK)
    assert rec is not None and rec.lossless(rp.PIN_REPO) == REPO


@pytest.mark.parametrize(
    ("argv", "kind"), [(("--present",), "invalid"), (("--permit",), "invalid"), (("--permit", "--present", "--answer"), "invalid")]
)
def test_5099_permit_needs_exactly_one_of_present_or_answer(run, argv, kind) -> None:
    code, _ = run(_world(), "--repo", REPO, *argv, "--on", "5", "--change", "x")
    assert code == causes.exit_code(kind)
