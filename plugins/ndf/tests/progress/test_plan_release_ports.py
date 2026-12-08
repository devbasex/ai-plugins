"""まとめたリリースの組み立てが外を呼ぶ口（`release_ports`。#4304）の、外を呼ばない部分: 組み立てのプラン・手引き・
版上げの PR の見分け・止まったプランの打ち直し。"""

from __future__ import annotations

import json
import subprocess

import httpx
import pytest

from ndf.contracts import worker_kinds
from ndf.progress import release_local
from ndf.progress.plan import release_ports

VALUES = {"pr": 900, "branch": "release/v1.0.1", "assembled_head": "c0"}


def _repo(path):
    """組み立ての根にする git の作業場所（作業場所と設定の位置はメインディレクトリから求める。#4243）。"""
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_4304_a_pr_from_a_fork_is_not_a_bump_pr():
    def row(number, repo):
        head = {"ref": "release/v9.9.9", "sha": f"c{number}", "repo": None if repo is None else {"full_name": repo}}
        return {"number": number, "head": head, "created_at": "2000-01-01T00:00:00Z"}

    class _Pulls:
        repo = "example/app"

        def pages(self, path, query):
            return [row(1, "someone/app"), row(2, None), row(3, "Example/app")]

    real = object.__new__(release_ports._Real)
    real.hub, real.release, real.strategy = _Pulls(), {}, type("S", (), {"production": "main"})()
    assert real.open_bump() == {"pr": 3, "branch": "release/v9.9.9", "head": "c3", "created_at": "2000-01-01T00:00:00Z", "bumped": True}


def test_4304_the_assembly_plan_puts_the_guide_steps_before_the_material_and_passes_the_guide_paths(tmp_path):
    launch = {"generation": 1, "batch": ["request-1"], "level": None, **VALUES}
    plan = release_ports.assembly_plan(launch, ["docs/release-guide.md"], _repo(tmp_path), "origin")
    ids = [s["id"] for s in plan["steps"]]
    assert ids == ["guide-worktree", "guide", "guide-head", "material", "gate", "reading", "present"]
    assert all("on_answer" not in s for s in plan["steps"])
    assert plan[worker_kinds.PLAN_KEY]["values"]["guides"] == ["docs/release-guide.md"]
    assert plan["steps"][1]["run"][-1] == "release-guide" and plan["steps"][3]["run"][-1] == "release-material"
    # 作業場所は組み立ての時点の HEAD から作り、書き足しの後の HEAD は PR でなく作業場所から読む
    assert plan["steps"][0]["run"][-2] == "c0"
    # 作り直した作業場所を片付けで消さないよう、作った時に git ディレクトリへ目印を書く（PR 5319 の r1-8）
    assert plan["steps"][0]["run"][-1] == release_ports.route.params()[release_local.WORKTREE_MARK].default
    # 書き足しの後の HEAD の確かめと片付けは、取得の出力で読む NDF のコマンドが 1 回の取得で行う（PR 5319 の r4-3）
    assert plan["steps"][2]["run"][:3] == ["ndf", "release-steps", "guide-head"]


def test_4304_without_a_guide_the_assembly_plan_has_no_guide_steps_and_no_guide_worker(tmp_path):
    launch = {"generation": 1, "batch": ["request-1"], "level": None, **VALUES}
    plan = release_ports.assembly_plan(launch, [], _repo(tmp_path), "origin")
    assert [s["id"] for s in plan["steps"]] == ["material", "gate", "reading", "present"]
    assert "release-guide" not in json.dumps(plan, ensure_ascii=False)


def test_4304_reading_and_present_take_the_material_the_gate_wrote(tmp_path):
    launch = {"generation": 1, "batch": ["request-1"], "level": None, **VALUES}
    steps = {s["id"]: s["run"] for s in release_ports.assembly_plan(launch, [], _repo(tmp_path), "origin")["steps"]}

    def given(step, flag):
        return steps[step][steps[step].index(flag) + 1]

    final = given("gate", "--state-dir") + "/material.md"
    assert final == "{state_dir}/gate/material.md"
    assert given("reading", "--material") == given("present", "--material") == final


def test_4304_a_dead_assembly_plan_is_launched_again_up_to_the_limit_then_fails(monkeypatch, tmp_path):
    spawned = []

    class _Proc:
        pid = 4242

    monkeypatch.setattr(release_ports.subprocess, "Popen", lambda argv, **kwargs: spawned.append(argv) or _Proc())
    monkeypatch.setattr(release_ports, "_alive", lambda pid: False)
    real = object.__new__(release_ports._Real)
    real.root, real.base = tmp_path, tmp_path
    where = real.generation_dir(1)
    where.mkdir()
    real._spawn(where, VALUES, 1)
    assert real.plan_result(1) == {"status": None, "values": VALUES}
    assert real.plan_result(1) == {"status": None, "values": VALUES}
    got = real.plan_result(1)
    assert (got["status"], got["step"], got["values"]) == ("failed", "plan", VALUES)
    assert len(spawned) == 3 and len({tuple(argv) for argv in spawned}) == 1


def _release_settings(root, steps):
    target = root / ".ndf" / "release.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"version": 1, "steps": steps}), encoding="utf-8")


def test_4304_guides_are_read_from_the_production_steps_of_the_release_settings(tmp_path):
    assert release_ports.guides_of(_repo(tmp_path)) == []
    step = {"name": "記録", "command": ["true"]}
    _release_settings(
        tmp_path,
        [
            {**step, "stage": "production", "guide": "docs/a.md"},
            {**step, "stage": "dev", "guide": "docs/dev.md"},
            {**step, "stage": "production"},
        ],
    )
    assert release_ports.guides_of(tmp_path) == ["docs/a.md"]


@pytest.mark.parametrize(
    ("release", "ref", "expected"),
    [
        ({}, "release/v1.0.1", True),
        ({}, "sprint/4304-x", False),
        ({}, "release/vnext", False),
        ({"branch": "rel-{version}"}, "rel-2.0.0", True),
        ({"branch": "rel-{version}"}, "release/v2.0.0", False),
    ],
)
def test_4304_a_bump_pr_is_told_by_the_release_branch_name(release, ref, expected):
    assert release_ports.is_bump_branch(release, ref) is expected


def test_the_bump_worktree_is_looked_up_under_the_worktrees_place(tmp_path):
    # 作業場所の親は保存先の表の行 `worktrees` から求める（定数 `route.WORKTREES` は #4244 で消えた）
    real = object.__new__(release_ports._Real)
    real.root, real.base = _repo(tmp_path), tmp_path
    assert real.pushed_head("release/v1.0.1") is None
    real.root.joinpath(".worktrees", "release", "v1.0.1").mkdir(parents=True)
    assert real.discard_local("release/v1.0.1", []) == ""


def _untracked_answer(answer):
    """未追跡のファイルの一覧の差し替え。`answer` が例外なら投げ、そうでなければ返す。受けた締め切りを `seen` に残す。"""
    seen = []

    def untracked_paths(g, *paths, directories=False):
        seen.append(g.deadline)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return untracked_paths, seen


@pytest.mark.parametrize("answer", [[".env"], release_ports.git.GitError("fsmonitor が締め切りまでに返らない")])
def test_5119_a_bump_worktree_with_ignored_files_or_an_unreadable_listing_is_not_removed(monkeypatch, tmp_path, answer):
    # 無視対象のファイル（`.env` など）は `git worktree remove` が黙って消すので、一覧にあるか読めなければ削除を打たない
    real = object.__new__(release_ports._Real)
    real.root, real.base = _repo(tmp_path), tmp_path
    where = real.root.joinpath(".worktrees", "release", "v1.0.1")
    where.mkdir(parents=True)
    where.joinpath(".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    monkeypatch.setattr(release_local, "published", lambda cwd, ref, commits: True)
    monkeypatch.setattr(release_local, "_mark", lambda where: ["release/v1.0.1", release_local.BRANCH_CREATED])
    fake, seen = _untracked_answer(answer)
    monkeypatch.setattr(release_local.git_untracked, "untracked_paths", fake)
    ran = []
    monkeypatch.setattr(release_local, "run", lambda argv, cwd: ran.append(list(argv)))
    assert "作業場所" in real.discard_local("release/v1.0.1", ["c1"])
    assert not any(argv[:3] == ["git", "worktree", "remove"] for argv in ran)
    # 一覧の照会は締め切りを付けて打ち、返らなくても取り下げの続きへ進む
    assert len(seen) == 1 and seen[0] is not None


def test_5119_open_bump_finds_a_bundle_pr_and_tells_it_did_not_bump():
    def row(number, ref):
        head = {"ref": ref, "sha": f"c{number}", "repo": {"full_name": "example/app"}}
        return {"number": number, "head": head, "created_at": "2000-01-01T00:00:00Z"}

    class _Pulls:
        repo = "example/app"

        def pages(self, path, query):
            return [row(9, "release/v1.2.3"), row(4, "release/bundle-3-4"), row(5, "feature/x")]

    real = object.__new__(release_ports._Real)
    real.hub, real.release, real.strategy = _Pulls(), {}, type("S", (), {"production": "main"})()
    assert real.open_bump() == {
        "pr": 4,
        "branch": "release/bundle-3-4",
        "head": "c4",
        "created_at": "2000-01-01T00:00:00Z",
        "bumped": False,
    }


@pytest.mark.parametrize("key", ["on", "'on'", "true"])
def test_5119_workflow_inputs_are_read_even_when_on_is_read_as_a_boolean(key):
    text = f"name: x\n{key}:\n  workflow_dispatch:\n    inputs:\n      step: {{}}\n      prs: {{}}\n  push: {{}}\n"
    assert release_ports.workflow_input_names(text) == {"step", "prs"}


def test_5119_a_workflow_without_inputs_has_none_and_a_broken_one_fails():
    assert release_ports.workflow_input_names("on:\n  push: {}\n") == frozenset()
    with pytest.raises(release_ports.shared.PortError):
        release_ports.workflow_input_names("on: [")


def test_5119_sprint_pulls_are_read_in_one_batch_query():
    from ndf.adapters.github_pulls import Pull

    def pull(number, state, merged, head, merge_sha=""):
        return Pull(
            number=number, state=state, merged=merged, head_sha=head, head_ref="b", base_ref="main", body="", merge_state="",
            author="", association="", merge_sha=merge_sha,
        )  # fmt: skip

    class _Hub:
        def __init__(self):
            self.asked, self.compared = [], []

        def pulls(self, numbers):
            self.asked.append(tuple(numbers))
            return {
                10: pull(10, "open", False, "h1"),
                11: pull(11, "closed", True, "h2", "m2"),
                12: None,
                13: pull(13, "closed", True, "h3", "m3"),
            }

        def compare_contains(self, base, head):
            # 本番ブランチ（main）の先頭から辿れるのは #11 のマージコミットだけ
            self.compared.append((base, head))
            return base == "m2"

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    real.strategy = type("S", (), {"production": "main"})()
    got = real.pulls([10, 11, 12, 13])
    assert real.hub.asked == [(10, 11, 12, 13)] and real.hub.compared == [("m2", "main"), ("m3", "main")]
    assert got == {
        10: {"state": "open", "head": "h1"},
        11: {"state": "merged", "head": "h2", "landed": True, "merge_commit": "m2"},
        12: None,
        13: {"state": "merged", "head": "h3", "landed": False, "merge_commit": "m3"},
    }


def test_5119_reaches_asks_whether_the_commit_contains_the_other():
    class _Hub:
        def __init__(self):
            self.compared = []

        def compare_contains(self, base, head):
            self.compared.append((base, head))
            return True

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    # 「`commit` から `of` へ辿れる」は、`of` を起点にした比較で `commit` が先にある（ahead か identical）こと
    assert real.reaches("merge-commit", "saved-head") is True
    assert real.hub.compared == [("saved-head", "merge-commit")]


def test_5119_reaches_is_false_for_a_commit_github_does_not_have_and_fails_on_other_errors():
    from ndf.adapters import github

    class _Hub:
        def __init__(self, status):
            self.status = status

        def compare_contains(self, base, head):
            raise github.GitHubError("読めない", status=self.status)

    real = object.__new__(release_ports._Real)
    # 失われたコミット（404）は辿れない。認証や一時障害は実行し直す失敗のまま（r1-9）
    real.hub = _Hub(404)
    assert real.reaches("merge-commit", "lost-head") is False
    real.hub = _Hub(401)
    with pytest.raises(release_ports.shared.PortError):
        real.reaches("merge-commit", "saved-head")


def test_5119_pull_heads_reads_only_the_heads_with_the_per_query_limit():
    """質問の間に HEAD を照らす観測と記録の前の判定は、本番ブランチとの比較（`landed`）を読まず、上限 `github.pull-heads-per-query` で照会する（r1-6）。"""

    class _Hub:
        def __init__(self):
            self.asked = []

        def nodes(self, numbers, node, fields, batch):
            self.asked.append((tuple(numbers), node, batch))
            return {
                10: {"number": 10, "state": "OPEN", "merged": False, "headRefOid": "h1", "headRefName": "b", "baseRefName": "main"},
                11: {
                    "number": 11, "state": "MERGED", "merged": True, "headRefOid": "h2", "headRefName": "b", "baseRefName": "main",
                    "mergeCommit": {"oid": "m2"},
                },
                12: {},
            }  # fmt: skip

        def compare_contains(self, base, head):
            raise AssertionError("比較の照会は打たない")

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    got = real.pull_heads([10, 11, 12])
    assert real.hub.asked == [((10, 11, 12), "pullRequest", "github.pull-heads-per-query")]
    assert got == {10: {"state": "open", "head": "h1"}, 11: {"state": "merged", "head": "h2", "merge_commit": "m2"}, 12: None}


def test_5119_the_version_and_delivery_of_a_landed_bundle_pr_are_read_from_the_landed_outputs(monkeypatch):
    class _Hub:
        repo = "o/r"

    def bundle(outputs):
        # 口は観測ごとに作るので、読みの結果ごとに作り直す
        real = object.__new__(release_ports._Real)
        real.root, real.hub, real._landed = "/r", _Hub(), {}
        monkeypatch.setattr(release_ports, "_landed_outputs", lambda root, repo, number: outputs)
        return real.bundle_landed(901)

    row = {"target": "本番", "kind": "auto", "trigger": "マージ", "channel": "production", "versioned": True}
    landed = {"version": "1.2.3", "included": [], "holders": [], "bundle": True}
    assert bundle({**landed, "delivery": row}) == {"version": "1.2.3", "delivery": row}
    assert bundle(landed) == {"version": "1.2.3", "delivery": None}
    # 版上げの PR のリリース記録の読み（`bundle` を持たない）や、入っていない PR からは読まない
    with pytest.raises(release_ports.shared.PortError):
        bundle({"version": "1.2.3", "included": [5], "holders": [5]})
    # 本番へ入っていない（人が閉じた PR など）なら None
    assert bundle(None) is None


def test_5119_one_observation_runs_records_landed_once_for_the_squash_check_and_the_record(monkeypatch):
    """`strict` の squash で入った PR の反映の確かめと記録の材料は、同じ観測の中で `records --landed` を 1 回だけ打つ（r1-11）。"""
    runs = []

    def landed_outputs(root, repo, number):
        runs.append(number)
        return {"version": "1.0.1", "included": [11], "holders": [11]}

    class _Hub:
        repo = "o/r"

    monkeypatch.setattr(release_ports, "_landed_outputs", landed_outputs)
    real = object.__new__(release_ports._Real)
    real.root, real.hub, real._landed = "/r", _Hub(), {}
    assert real.squash_landed(900) is True
    assert real.release_record(900) == {"version": "1.0.1", "release": 11}
    assert runs == [900]


@pytest.mark.parametrize(
    ("declared", "path", "ident"),
    [
        ("release-cd.yml", ".github/workflows/release-cd.yml", "release-cd.yml"),
        (".github/workflows/ndf-release.yml", ".github/workflows/ndf-release.yml", "ndf-release.yml"),
    ],
)
def test_5119_the_declared_workflow_is_read_under_the_workflows_directory(declared, path, ident, monkeypatch):
    """設定の `release.cd.workflow`（ファイル名）は `.github/workflows/` の下で読み、REST の識別子にはファイル名を使う（r1-1）。"""
    asked = []

    class _Hub:
        repo = "o/r"

    real = object.__new__(release_ports._Real)
    real.hub, real.release = _Hub(), {"cd": {"workflow": declared}}
    real.strategy = type("S", (), {"production": "main"})()
    text = "on:\n  workflow_dispatch:\n    inputs:\n      step: {}\n      dispatch: {}\n"

    def contents_text(hub, repo, where, ref):
        asked.append((where, ref))
        return text

    monkeypatch.setattr(release_ports.github_queue, "contents_text", contents_text)
    assert real.workflow_inputs() == {"step", "dispatch"}
    assert asked == [(path, "main")]
    assert release_ports.workflow_path(declared) == path and release_ports.workflow_path(declared).rpartition("/")[2] == ident


def test_5119_made_by_reads_the_assembled_notices_of_the_successful_jobs():
    import json as _json

    from ndf.values import ASSEMBLED_NOTICE

    made = {"pr": 90, "branch": "release/bundle-10", "head": "c0"}

    class _Hub:
        def __init__(self):
            self.asked = []

        def run_jobs(self, run_id):
            self.asked.append(("jobs", run_id))
            return [{"id": 1, "conclusion": "success"}, {"id": 2, "conclusion": "skipped"}]

        def check_annotations(self, check_run_id):
            self.asked.append(("notes", check_run_id))
            return [
                f"{ASSEMBLED_NOTICE} {_json.dumps(made)}",
                f"other {_json.dumps({**made, 'pr': 1})}",
                f"{ASSEMBLED_NOTICE} {_json.dumps({**made, 'pr': '90'})}",
            ]

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    # 成功したジョブの注記だけを読み、頭と項目の形が合うものだけを作った PR にする
    assert real.made_by(5) == [made]
    assert real.hub.asked == [("jobs", 5), ("notes", 1)]
    with pytest.raises(release_ports.shared.PortError):
        release_ports.made_of(f"{ASSEMBLED_NOTICE} {{broken")


@pytest.mark.parametrize("actions", ["true", None])
def test_5119_the_notice_the_assembly_prints_is_read_back_as_what_it_made(monkeypatch, capsys, actions):
    """CD の組み立てが GitHub Actions の中で出す注記は、耐久ワークフローが同じ PR として読み戻せる。外では出さない。"""
    from types import SimpleNamespace

    from ndf.domains.release import assemble_notice

    if actions is None:
        monkeypatch.delenv(assemble_notice.ACTIONS_ENV, raising=False)
    else:
        monkeypatch.setenv(assemble_notice.ACTIONS_ENV, actions)
    built = SimpleNamespace(pr=90, branch="release/bundle-10%x", facts=SimpleNamespace(head="c0"))
    assemble_notice.notice_made(built)
    out = capsys.readouterr().out
    if actions is None:
        assert out == ""
        return
    command, _, message = out.strip().partition("::")[2].partition("::")
    assert command == "notice"
    assert release_ports.made_of(message.replace("%25", "%")) == {"pr": 90, "branch": "release/bundle-10%x", "head": "c0"}


# --- 承認の後のマージの実行し直しが読むもの（#5119 の決定 6） --------------------------------------------------------


def test_5119_cd_runs_return_the_display_title_and_the_url():
    from types import SimpleNamespace

    run = {"id": 31, "status": "completed", "conclusion": "failure", "created_at": "a", "updated_at": "b"}
    run |= {"name": "Release CD", "display_title": "ndf merge pr=900 approval= dispatch=d1", "html_url": "https://x/runs/31"}

    asked = []

    class _Runs:
        repo = "o/r"

        def rest(self, method, path, params=None):
            asked.append(params)
            return {"workflow_runs": [run, {**run, "id": 5}]}

    real = object.__new__(release_ports._Real)
    real.hub, real.workflow, real.strategy = _Runs(), "release-cd.yml", SimpleNamespace(production="prod")
    got = real.cd_runs(10)
    assert [r["id"] for r in got] == [31]
    # 起動先の本番ブランチの実行だけを読む（別のブランチで手動で起動した実行を待たない。r6-4）
    assert asked[0]["branch"] == "prod" and asked[0]["event"] == "workflow_dispatch"
    assert (got[0]["display_title"], got[0]["html_url"], got[0]["conclusion"]) == (run["display_title"], run["html_url"], "failure")
    assert "name" not in got[0]


def test_5119_cd_runs_read_the_next_page_until_they_reach_the_dispatch():
    """1 ページ目が新しい実行で埋まり起動の前の実行まで届かなければ、次のページも読む（終わっていない古い実行を取りこぼさない。r10-4）。"""
    from types import SimpleNamespace

    def _page(first):
        return [{"id": first - i, "status": "completed", "conclusion": "success"} for i in range(release_ports.LIST_LIMIT)]

    pages = {1: _page(500), 2: [{"id": 400, "status": "in_progress", "conclusion": None}, {"id": 10, "status": "completed"}]}
    asked = []

    class _Runs:
        repo = "o/r"

        def rest(self, method, path, params=None):
            asked.append(params["page"])
            return {"workflow_runs": pages[params["page"]]}

    real = object.__new__(release_ports._Real)
    real.hub, real.workflow, real.strategy = _Runs(), "release-cd.yml", SimpleNamespace(production="prod")
    got = real.cd_runs(10)
    assert asked == [1, 2] and len(got) == release_ports.LIST_LIMIT + 1 and got[-1]["status"] == "in_progress"


def _refuse(status):
    return lambda request: httpx.Response(status, json={"message": "x"})


def _throw(kind):
    def handler(request):
        raise kind("切れた", request=request)

    return handler


@pytest.mark.parametrize(
    ("handler", "unsure"),
    [
        (_refuse(422), False),
        (_throw(httpx.ConnectError), False),
        (_throw(httpx.ConnectTimeout), False),
        (_refuse(502), True),
        (_throw(httpx.ReadTimeout), True),
        (_throw(httpx.RemoteProtocolError), True),
    ],
)
def test_pr_5319_a_dispatch_that_github_may_have_taken_is_told_apart_from_a_refused_one(handler, unsure):
    """r2-3・r3-1・r3-2: 4xx と送り出す前の失敗は断られた起動、5xx と送った後に応答が切れた要求は受けたか分からない起動として上げる。
    githubkit の例外の写し（`github_limits.failure_of`）を通し、起動の要求は共通の再試行で送り直さない（1 回だけ）。"""
    from types import SimpleNamespace

    from ndf.adapters import github
    from ndf.progress.plan import release_shared as shared

    sent = []

    def record(request):
        sent.append((request.method, request.url.path))
        return handler(request)

    real = object.__new__(release_ports._Real)
    real.hub = github.GitHub("o/r", github.client(auth="t", transport=httpx.MockTransport(record)))
    real.workflow, real.strategy = "release-cd.yml", SimpleNamespace(production="prod")
    with pytest.raises(shared.PortError) as raised:
        real.dispatch({"step": "assemble"})
    assert isinstance(raised.value, shared.DispatchUnsure) is unsure
    assert sent == [("POST", "/repos/o/r/actions/workflows/release-cd.yml/dispatches")]


def test_5119_a_new_dispatch_id_is_made_each_time():
    real = object.__new__(release_ports._Real)
    first, second = real.new_dispatch(), real.new_dispatch()
    assert first != second and len(first) == 32 and int(first, 16) >= 0


def _timeline(*nodes):
    class _Hub:
        repo = "o/r"
        asked = []

        def repository(self, query, variables):
            self.asked.append((query, variables))
            return {"pullRequest": {"timelineItems": {"nodes": list(nodes)}}}

    return _Hub()


@pytest.mark.parametrize(
    ("nodes", "expected"),
    [
        ([{"removedAt": "2026-12-05T06:39:14Z", "reason": "CI failure"}], True),
        # 起動の時刻ちょうどと、それより前の除外は数えない
        ([{"removedAt": "2026-12-05T06:39:13Z", "reason": "conflict"}], False),
        ([{"removedAt": "2026-12-05T06:00:00Z", "reason": "conflict"}], False),
        # マージで外れた事象も同じ型で残る（このリポジトリで確かめた）。除外に数えない
        ([{"removedAt": "2026-12-05T07:00:00Z", "reason": "merged"}], False),
        ([{"removedAt": "2026-12-05T07:00:00Z", "reason": "manual"}], True),
        ([], False),
    ],
)
def test_5119_dequeued_after_reads_removals_after_the_dispatch_time(nodes, expected):
    real = object.__new__(release_ports._Real)
    real.hub = _timeline(*nodes)
    assert real.dequeued_after(900, "2026-12-05T06:39:13Z") is expected
    query, variables = real.hub.asked[-1]
    assert "REMOVED_FROM_MERGE_QUEUE_EVENT" in query and variables == {"number": 900}


def test_5119_dequeued_after_fails_when_github_cannot_be_read():
    from ndf.adapters import github

    class _Down:
        repo = "o/r"

        def repository(self, query, variables):
            raise github.GitHubError("読めない")

    real = object.__new__(release_ports._Real)
    real.hub = _Down()
    with pytest.raises(release_ports.shared.PortError, match="除外を読めない"):
        real.dequeued_after(900, "2026-12-05T06:39:13Z")


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        (
            {"number": 900, "state": "OPEN", "merged": False, "headRefOid": "c1", "isInMergeQueue": True},
            {"state": "open", "head": "c1", "queued": True},
        ),
        (
            {"number": 900, "state": "MERGED", "merged": True, "headRefOid": "c1", "mergeCommit": {"oid": "m1"}, "isInMergeQueue": False},
            {"state": "merged", "head": "c1", "merge_commit": "m1", "queued": False},
        ),
        (None, None),
    ],
)
def test_5119_queued_pull_reads_the_pull_and_the_queue_from_one_response(node, expected):
    """PR の状態とキューに入っているかを 1 回の照会の同じ応答から読む（r3-8）。"""

    class _Hub:
        repo = "o/r"
        asked = []

        def repository(self, query, variables):
            self.asked.append((query, variables))
            return {"pullRequest": node}

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    assert real.queued_pull(900) == expected
    assert len(real.hub.asked) == 1 and "isInMergeQueue" in real.hub.asked[0][0] and "headRefOid" in real.hub.asked[0][0]


def _rest_pull(number, state, merged, head, merge_sha=""):
    from ndf.adapters.github_pulls import Pull

    return Pull(
        number=number, state=state, merged=merged, head_sha=head, head_ref="b", base_ref="main", body="", merge_state="",
        author="", association="", merge_sha=merge_sha,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("got", "expected"),
    [
        (_rest_pull(7, "open", False, "h1"), {"state": "open", "head": "h1"}),
        (_rest_pull(7, "closed", False, "h1"), {"state": "closed", "head": "h1"}),
        (_rest_pull(7, "closed", True, "h1", "m1"), {"state": "merged", "head": "h1", "merge_commit": "m1"}),
    ],
)
def test_pull_returns_the_state_the_head_and_the_merge_commit_only_when_merged(got, expected):
    """単体の `pull` は `state`・`head` を返し、マージ済みのときだけ `merge_commit` を足す（本番ブランチとの比較は打たない）。"""

    class _Hub:
        def pull(self, number):
            assert number == 7
            return got

        def compare_contains(self, base, head):
            raise AssertionError("比較の照会は打たない")

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    assert real.pull(7) == expected


def test_pull_fails_as_a_port_error_when_github_cannot_be_read():
    from ndf.adapters import github

    class _Hub:
        def pull(self, number):
            raise github.GitHubError("読めない")

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    with pytest.raises(release_ports.shared.PortError, match="PR #7 を読めない"):
        real.pull(7)


def test_pulls_mark_a_closed_unmerged_pull_without_landed_and_a_merged_one_without_a_merge_commit_as_not_landed():
    """閉じただけの PR は `landed` を持たない。マージ済みでもマージコミットが空なら比較を打たずに `landed` は False。"""

    class _Hub:
        def __init__(self):
            self.compared = []

        def pulls(self, numbers):
            return {20: _rest_pull(20, "closed", False, "h1"), 21: _rest_pull(21, "closed", True, "h2", "")}

        def compare_contains(self, base, head):
            self.compared.append((base, head))
            return True

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    real.strategy = type("S", (), {"production": "main"})()
    got = real.pulls([20, 21])
    assert real.hub.compared == []
    assert got == {
        20: {"state": "closed", "head": "h1"},
        21: {"state": "merged", "head": "h2", "landed": False, "merge_commit": ""},
    }
