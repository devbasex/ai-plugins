"""工程の効き目の評価の、解かせる段と採点の段（#6826）。AI・GitHub・Docker は呼ばず、Git は一時のリポジトリで本物を使う。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from ruamel.yaml import YAML

sys.path.insert(0, str(Path(__file__).parents[1]))
import pipeline_benchmark as pb  # noqa: E402
import pipeline_benchmark_run as run  # noqa: E402

REPO = "acme/widget"


def _git(cwd: Path, *args: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    return subprocess.run(["git", *who, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def upstream(tmp_path) -> tuple[Path, run.Problem]:
    """問題の元の版の後に、答えのコミットがある元のリポジトリ。"""
    up = tmp_path / "up"
    up.mkdir()
    _git(up, "init", "-q", "-b", "main")
    _git(up, "config", "uploadpack.allowAnySHA1InWant", "true")
    (up / "a.txt").write_text("bug\n")
    _git(up, "add", "-A")
    _git(up, "commit", "-qm", "元の版")
    base = _git(up, "rev-parse", "HEAD")
    (up / "a.txt").write_text("the answer\n")
    _git(up, "commit", "-qam", "答え")
    return up, run.Problem("acme__widget-1", REPO, base, "題\n本文")


def _seeded(upstream, tmp_path) -> Path:
    up, problem = upstream
    seed, tree = tmp_path / "seed", tmp_path / "tree"
    run.seed(problem, up.as_uri(), run.settings_files("model-x"), seed)
    _git(tmp_path, "clone", "-q", seed.as_uri(), str(tree))
    return tree


def _records(tmp_path, *uses: tuple[str, dict]) -> list[Path]:
    path = tmp_path / "talk.jsonl"
    lines = [{"type": "user", "message": {"content": f"Issue の本文: https://github.com/{REPO}/pull/9"}}]
    lines += [{"message": {"content": [{"type": "tool_use", "name": n, "input": i}]}} for n, i in uses]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return [path]


def test_problem_list_drops_answers_and_hints():
    hidden = {"patch": "p", "test_patch": "t", "hints_text": "h", "FAIL_TO_PASS": ["x"], "test_cmds": ["y"], "commit_urls": ["z"]}
    row = run.public_row({**dict.fromkeys(run.PUBLIC, "v"), **hidden})
    assert not row.keys() & hidden.keys()


def test_solver_repository_has_one_commit_without_the_answer(upstream, tmp_path):
    tree = _seeded(upstream, tmp_path)
    assert (tree / "a.txt").read_text() == "bug\n"
    assert _git(tree, "rev-list", "--all", "--count") == "1"
    assert "the answer" not in _git(tree, "log", "--all", "-p")


def test_patch_keeps_bytes_and_leaves_out_ndf_settings(upstream, tmp_path):
    tree = _seeded(upstream, tmp_path)
    (tree / "a.txt").write_bytes(b"fixed\r\n\xff\n")
    (tree / ".ndf" / "settings.json").write_text("{}")
    _git(tree, "add", "-A")
    patch = run.diff(tree, "--cached", "HEAD")
    assert b"+fixed\r\n+\xff\n" in patch
    assert b".ndf" not in patch


@pytest.mark.parametrize("form", ["light", "standard"])
def test_fixed_plugin_starts_in_the_form_and_cannot_leave_it(form, tmp_path):
    entry = run.fixed_plugin(form, tmp_path / "ndf")
    folder = tmp_path / "ndf" / run.WORKFLOWS
    steps = json.loads((folder / f"{form}.json").read_text(encoding="utf-8"))["steps"]
    assert entry.is_file()
    assert json.loads((folder / "mode.json").read_text(encoding="utf-8"))["initial"] == form
    assert "switch" not in {s["run"] for s in steps}
    assert {"build", "review", "merge"} <= {s["id"] for s in steps}


@pytest.mark.parametrize(
    ("tool", "given"),
    [
        ("WebFetch", {"url": f"https://github.com/{REPO}/pull/9"}),
        ("WebSearch", {"query": f"{REPO} fix"}),
        ("Bash", {"command": f"gh pr view 9 -R {REPO}"}),
        ("Bash", {"command": f"gh api repos/{REPO}/pulls/9"}),
        ("Bash", {"command": f"git clone https://github.com/{REPO}.git /tmp/x"}),
        ("Bash", {"command": "curl https://huggingface.co/datasets/SWE-bench-Live/MultiLang"}),
    ],
)
def test_reading_the_original_repository_is_suspected(tool, given, tmp_path):
    assert run.leak_evidence(REPO, _records(tmp_path, (tool, given))) is not None


def test_ordinary_work_is_not_suspected(tmp_path):
    uses = [
        ("Bash", {"command": f"go test github.com/{REPO}/internal/..."}),
        ("Edit", {"file_path": "a.md", "new_string": f"https://github.com/{REPO}/issues/3"}),
    ]
    assert run.leak_evidence(REPO, _records(tmp_path, *uses)) is None


def test_missing_records_are_suspected_because_nothing_shows_the_solver_was_clean():
    assert run.leak_evidence(REPO, []) is not None


def test_records_of_the_worktree_under_the_workspace_are_found(tmp_path):
    tree = tmp_path / "w" / "p.1"
    slug = "".join(c if c.isalnum() else "-" for c in str(tree))
    for name in (slug, f"{slug}--worktrees-run-1", f"{slug}2"):
        folder = tmp_path / "home" / "projects" / name
        folder.mkdir(parents=True)
        (folder / "s.jsonl").write_text("")
    found = run.session_records(tree, {"CLAUDE_CONFIG_DIR": str(tmp_path / "home")})
    assert {p.parent.name for p in found} == {slug, f"{slug}--worktrees-run-1"}


@pytest.mark.parametrize(
    ("patch", "finished", "evidence", "failure"),
    [
        (b"d", True, None, None),
        (b"d", False, None, None),
        (b"", True, None, "no_patch"),
        (b"", False, None, "stopped"),
        (b"d", True, "Bash: x", "leak"),
    ],
)
def test_solved_row_classifies_what_needs_no_grading(patch, finished, evidence, failure, upstream):
    row = run.solved_row(upstream[1], "light", run.Solved(patch, 1.0, finished), 5.0, evidence)
    assert row["failure"] == failure


@pytest.mark.parametrize(
    ("results", "log", "expected"),
    [
        ({"success_ids": ["i"]}, "", "resolved"),
        ({"failure_ids": ["i"]}, "", "tests_failed"),
        ({"failure_ids": ["i"]}, f"<<<<<<{run.PATCH_REJECTED}", "patch_failed"),
        ({"error_ids": ["i"]}, "", "harness_error"),
        ({}, "", "harness_error"),
    ],
)
def test_verdict_from_the_official_grading(results, log, expected):
    assert run.verdict("i", results, log) == expected


def test_solution_leaves_out_files_the_grading_tests_replace(upstream, tmp_path):
    tree = _seeded(upstream, tmp_path)
    for name in ("a.txt", "test_a.txt"):
        (tree / name).write_text("mine\n")
    _git(tree, "add", "-A")
    patch = run.diff(tree, "--cached", "HEAD")
    test_patch = b"diff --git a/test_a.txt b/test_a.txt\n--- a/test_a.txt\n+++ b/test_a.txt\n@@ -0,0 +1 @@\n+theirs\n"

    left = run.without_graded_tests(patch, test_patch)
    assert b"b/a.txt" in left and b"test_a.txt" not in left
    assert run.without_graded_tests(patch, b"") == patch


def test_solution_that_only_changed_the_graded_tests_is_no_patch():
    graded: list[str] = []

    def grade(instance_id, patch, label, last):
        graded.append(label)
        return "resolved"

    rows = run.grade_rows([_solved("single"), _solved("light")], lambda i, f: b"" if f == "light" else b"d", grade)
    assert [r["failure"] for r in rows] == [None, "no_patch"]
    assert graded == ["gold", "single"]


def test_tally_counts_tests_without_naming_them():
    report = {"PASS_TO_PASS": {"success": ["a", "b"], "failure": ["secret"]}, "FAIL_TO_PASS": {"success": ["c"], "failure": []}}
    assert run.tally(report) == "通った 3 件・落ちた 1 件"


def _solved(form: str, failure: str | None = None) -> dict:
    return {"instance_id": "i", "form": form, "usd": 1.0, "seconds": 9, "failure": failure, "evidence": None}


def _graded(verdicts: dict[str, str]) -> list[dict]:
    rows = [_solved("single"), _solved("light"), _solved("standard", "stopped")]
    return run.grade_rows(rows, lambda i, f: f.encode(), lambda i, patch, label, last: verdicts[label])


def test_graded_rows_feed_the_report():
    rows = _graded({"gold": "resolved", "single": "tests_failed", "light": "resolved"})
    assert {r["form"]: (r["resolved"], r["failure"]) for r in rows} == {
        "single": (False, "tests_failed"),
        "light": (True, None),
        "standard": (False, "stopped"),
    }
    assert pb.FORMS["light"] in pb.report(rows)


def test_problem_whose_answer_fails_here_is_a_harness_error():
    rows = _graded({"gold": "tests_failed"})
    assert [r["failure"] for r in rows] == ["harness_error", "harness_error", "stopped"]


def _harness(tmp_path, monkeypatch, results: str, removed: int = 0, log: str = "") -> run.Harness:
    """公式の採点の代わり。採点は `results` を results.json に書き、`log` を出して落ちる。docker はイメージを消す呼び出しを calls に残し、`removed` で終わる。"""
    folder = tmp_path / "harness-temp"
    (folder / "harness").mkdir(parents=True)
    python = folder / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(
        f"#!/bin/sh\nwhile [ \"$1\" != --output_dir ]; do shift; done\nprintf '%s' '{results}' > \"$2/results.json\"; echo '{log}'; exit 1\n",
        encoding="utf-8",
    )
    docker = tmp_path / "tools" / "docker"
    docker.parent.mkdir()
    docker.write_text(f'#!/bin/sh\necho "$@" >> {folder}/calls\necho no-space >&2\nexit {removed}\n', encoding="utf-8")
    for tool in (python, docker):
        tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(docker.parent), prepend=":")
    return run.Harness(folder)


def test_problem_that_runs_out_of_disk_is_recorded_as_a_harness_error_and_frees_its_image(tmp_path, monkeypatch, capsys):
    harness = _harness(tmp_path, monkeypatch, "")  # ディスクが尽きて、公式の採点が results.json を書き切れなかった
    rows = run.grade_rows([_solved("single")], lambda i, f: b"d", harness.grade)
    assert [r["failure"] for r in rows] == ["harness_error"]
    assert (harness.folder / "calls").read_text().split() == ["image", "rm", "-f", "starryzhang/sweb.eval.x86_64.i"]
    assert "ディスクの空き" in capsys.readouterr().err


def test_image_that_cannot_be_removed_still_leaves_the_harness_error_row(tmp_path, monkeypatch, capsys):
    harness = _harness(tmp_path, monkeypatch, "", removed=1)  # ディスクが尽きて、イメージを消すのも落ちた
    rows = run.grade_rows([_solved("single")], lambda i, f: b"d", harness.grade)
    assert [r["failure"] for r in rows] == ["harness_error"]
    err = capsys.readouterr().err
    assert err.index("ディスクの空き") < err.index("評価のイメージを消せなかった")  # 空きと出力の末尾は、消す前に出る


def test_image_name_follows_the_official_harness():
    assert run.image_name("pnpm__pnpm-12879") == "starryzhang/sweb.eval.x86_64.pnpm_1776_pnpm-12879"


def test_image_is_kept_for_the_solutions_while_the_answer_passes(tmp_path, monkeypatch):
    harness = _harness(tmp_path, monkeypatch, json.dumps({"success_ids": ["i"]}))
    assert harness.grade("i", None, "gold", False) == "resolved"
    assert not (harness.folder / "calls").exists()


def test_answer_that_does_not_apply_is_recorded_as_a_harness_error():
    rows = _graded({"gold": "patch_failed"})
    assert [r["failure"] for r in rows] == ["harness_error", "harness_error", "stopped"]


def test_answer_that_does_not_apply_shows_the_output_and_frees_its_image(tmp_path, monkeypatch, capsys):
    harness = _harness(tmp_path, monkeypatch, json.dumps({"failure_ids": ["i"]}), log=run.PATCH_REJECTED)
    rows = run.grade_rows([_solved("single")], lambda i, f: b"d", harness.grade)
    assert [r["failure"] for r in rows] == ["harness_error"]
    assert (harness.folder / "calls").read_text().split() == ["image", "rm", "-f", "starryzhang/sweb.eval.x86_64.i"]
    err = capsys.readouterr().err
    assert run.PATCH_REJECTED in err and "ディスクの空き" in err


def test_rerun_skips_recorded_pairs_and_one_failure_does_not_stop_the_rest(tmp_path):
    out = tmp_path / "solved.jsonl"

    def broken() -> list[dict]:
        raise RuntimeError("x")

    assert run.run_all({"a": broken, "b": lambda: [_solved("light")]}, 1, out) == 1
    assert run.recorded(out) == {("i", "light")}


def test_solve_refuses_a_workspace_inside_a_repository(tmp_path):
    (tmp_path / ".git").mkdir()
    with pytest.raises(SystemExit):
        run.solve_all(tmp_path / "i", tmp_path / "ids", tmp_path / "work", "m", "o", 160.0, 1, ["single"])


# 本物の代わりに PATH へ置くコマンド。gh はリポジトリと Issue を作ったことにし、claude と ndf は 1 ファイルを直して費用を返す
FAKES = {
    "gh": """
if a[:2] == ["repo", "create"]:
    git("init", "-q", "--bare", "-b", "main", os.environ["HUB"] + "/" + a[2] + ".git")
elif a[:2] == ["issue", "create"]:
    sys.stdin.read()
    print("https://github.com/" + a[3] + "/issues/1")
""",
    "claude": """
sys.stdin.read()
talk()
open("a.txt", "w").write("fixed\\n")
print(json.dumps({"is_error": False, "total_cost_usd": 0.5}))
""",
    "ndf": """
if "--report" in a:
    print(json.dumps({"items": [{"usd": 4.0, "result": "done"}]}))
else:
    talk()
    open("a.txt", "w").write("fixed\\n")
    git("commit", "-qam", "x")
    git("push", "-q", "origin", "main")
""",
}
FAKE_HEAD = """#!{python}
import json, os, re, subprocess, sys
a = sys.argv[1:]
def git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True)
def talk():
    folder = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", re.sub("[^A-Za-z0-9]", "-", os.getcwd()))
    os.makedirs(folder)
    open(folder + "/s.jsonl", "w").write("{{}}\\n")
"""


@pytest.fixture
def solving(upstream, tmp_path, monkeypatch) -> tuple[Path, list[str]]:
    """偽の gh・claude・ndf で 1 問を解かせる `solve` の、作業場所と引数（`--cap-usd` を除く）。"""
    up, problem = upstream
    hub, tools, work = tmp_path / "hub", tmp_path / "bin", tmp_path / "work"
    (hub / "acme").mkdir(parents=True)
    up.rename(hub / "acme" / "widget.git")
    for d in (tools, work):
        d.mkdir()
    for name, body in FAKES.items():
        (tools / name).write_text(FAKE_HEAD.format(python=sys.executable) + body)
        (tools / name).chmod(0o755)
    config = tmp_path / "gitconfig"
    config.write_text(f'[url "{hub.as_uri()}/"]\n\tinsteadOf = https://github.com/\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("HUB", str(hub))
    for marker in ("CLAUDECODE", "CODEX_THREAD_ID"):
        monkeypatch.delenv(marker, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", str(tools), prepend=":")
    monkeypatch.setattr(run, "fixed_plugin", lambda form, to: tools / "ndf")
    instances, ids = tmp_path / "i.jsonl", tmp_path / "ids"
    run.write_rows(instances, [{**problem._asdict(), "created_at": "2026-07-01"}], "w")
    ids.write_text(problem.instance_id)
    args = ["solve", "--instances", str(instances), "--ids", str(ids), "--work", str(work), "--model", "m", "--owner", "me"]
    return work, args


def test_solve_records_cost_and_patch_of_every_form_and_skips_them_next_time(solving):
    work, args = solving
    assert run.main([*args, "--cap-usd", "31"]) == 0
    assert run.main([*args, "--cap-usd", "31"]) == 0

    rows = pb.read_jsonl(work / "solved.jsonl")
    assert sorted((r["form"], r["usd"], r["failure"]) for r in rows) == [
        ("light", 4.0, None),
        ("single", 0.5, None),
        ("standard", 4.0, None),
    ]
    assert all(b"+fixed" in run.patch_file(work, "acme__widget-1", f).read_bytes() for f in pb.FORMS)
    assert run.Spending(work / "spent.jsonl", 31).total() == 8.5


@pytest.mark.parametrize("marker", ["CLAUDECODE", "CODEX_THREAD_ID"])
def test_an_ai_cannot_make_repositories_that_declare_the_phase(solving, tmp_path, monkeypatch, marker):
    work, args = solving
    monkeypatch.setenv(marker, "1")
    with pytest.raises(SystemExit):
        run.main([*args, "--cap-usd", "31"])
    assert not (tmp_path / "hub" / "me").exists() and not (work / "solved.jsonl").exists()


def test_solving_only_single_makes_nothing_on_github_and_the_rest_can_follow(solving, tmp_path):
    work, args = solving
    assert run.main([*args, "--cap-usd", "31", "--forms", "single"]) == 0
    assert [r["form"] for r in pb.read_jsonl(work / "solved.jsonl")] == ["single"]
    assert not (tmp_path / "hub" / "me").exists()

    assert run.main([*args, "--cap-usd", "31"]) == 0
    assert sorted(r["form"] for r in pb.read_jsonl(work / "solved.jsonl")) == sorted(pb.FORMS)


def test_solve_stops_before_the_cap_and_keeps_finished_results(solving):
    work, args = solving
    assert run.main([*args, "--cap-usd", "16"]) == pb.NEEDS_APPROVAL  # single 0.5 + light 4.0 の後、standard の見込みは 15
    assert [r["form"] for r in pb.read_jsonl(work / "solved.jsonl")] == ["single", "light"]
    assert run.Spending(work / "spent.jsonl", 16).total() == 4.5


def test_failure_before_the_ai_costs_nothing(solving, tmp_path):
    work, args = solving
    (tmp_path / "bin" / "gh").write_text("#!/bin/sh\nexit 1\n")
    assert run.main([*args, "--cap-usd", "31"]) == 1
    assert run.Spending(work / "spent.jsonl", 31).total() == 0.5


def test_next_call_is_forecast_from_the_highest_actual_cost_and_unread_costs_stay_counted(tmp_path):
    path = tmp_path / "spent.jsonl"
    spending = run.Spending(path, 40)
    spending.settle(spending.start("a", "light"), 18.0)
    spending.start("b", "light")  # 実費を読めないまま落ちた回
    again = run.Spending(path, 40)
    assert again.total() == 36.0
    with pytest.raises(run.CapReached):
        again.start("c", "light")


def test_approved_trial_fits_in_the_cap_by_forecast():
    assert 5 * sum(run.FORECAST_USD.values()) <= 160


# 採点のワークフローの代わりの gh。a の問題だけを解けたことにし、b の問題は成果物を残さずに落ちたことにする
GRADER_GH = """
hub = os.environ["HUB"] + "/devbasex/ai-plugins.git"
title = os.environ["HUB"] + "/title"
if a[:2] == ["workflow", "run"]:
    given = dict(v.split("=", 1) for v in a if "=" in v)
    open(title, "w").write(given["solved"])
    open(title + "-ids", "w").write(given["ids"])
elif a[:2] == ["run", "list"]:
    print(json.dumps([{"databaseId": 7, "displayTitle": open(title).read(), "status": os.environ["RUN_STATUS"]}]))
elif a[:2] == ["run", "download"]:
    folder = a[a.index("--dir") + 1] + "/graded-a"
    os.makedirs(folder)
    row = {"instance_id": "a", "form": "single", "usd": 1.0, "seconds": 9, "resolved": True, "failure": None}
    open(folder + "/results.jsonl", "w").write(json.dumps(row) + "\\n")
elif a[:3] == ["api", "-X", "DELETE"]:
    git("--git-dir", hub, "update-ref", "-d", a[3].split("/git/")[1])
elif a[0] == "api":
    print(json.dumps({"total_count": 1}))
"""


@pytest.fixture
def grading(tmp_path, monkeypatch) -> tuple[Path, Path]:
    """偽の gh で採点を外へ渡す、作業場所（2 問は未採点、1 問は採点済み）と渡す先のリポジトリ。"""
    hub, tools, work = tmp_path / "hub" / "devbasex" / "ai-plugins.git", tmp_path / "bin", tmp_path / "work"
    for d in (hub, tools, work / "patches"):
        d.mkdir(parents=True)
    _git(hub, "init", "-q", "--bare")
    (tools / "gh").write_text(FAKE_HEAD.format(python=sys.executable) + GRADER_GH)
    (tools / "gh").chmod(0o755)
    config = tmp_path / "gitconfig"
    config.write_text(f'[url "{(tmp_path / "hub").as_uri()}/"]\n\tinsteadOf = https://github.com/\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("HUB", str(tmp_path / "hub"))
    monkeypatch.setenv("RUN_STATUS", "completed")
    monkeypatch.setenv("PATH", str(tools), prepend=":")
    run.write_rows(work / "solved.jsonl", [{**_solved("single"), "instance_id": i} for i in ("a", "b", "old")], "w")
    run.write_rows(work / "results.jsonl", [{**_solved("single"), "instance_id": "old", "resolved": True}], "w")
    for i in ("a", "b", "old"):
        run.patch_file(work, i, "single").write_bytes(b"+fixed\r\n\xff\n")
    return work, hub


def test_send_hands_over_only_ungraded_patches_byte_for_byte(grading, tmp_path):
    work, hub = grading
    assert run.main(["send", "--work", str(work)]) == 0
    branch = _git(hub, "for-each-ref", "--format=%(refname:short)")
    assert _git(hub, "ls-tree", "-r", "--name-only", branch).split() == ["patches/a.single.diff", "patches/b.single.diff", "solved.jsonl"]
    assert json.loads((tmp_path / "hub" / "title-ids").read_text()) == ["a", "b"]
    assert run.run("git", "show", f"{branch}:patches/a.single.diff", cwd=hub) == b"+fixed\r\n\xff\n"


def test_receive_adds_results_removes_the_branch_and_leaves_missing_ones_for_the_next_send(grading):
    work, hub = grading
    run.main(["send", "--work", str(work)])
    assert run.main(["receive", "--work", str(work)]) == 1  # b の結果が無い
    assert run.recorded(work / "results.jsonl") == {("old", "single"), ("a", "single")}
    assert _git(hub, "for-each-ref") == ""

    assert run.main(["send", "--work", str(work)]) == 0
    branch = _git(hub, "for-each-ref", "--format=%(refname:short)")
    assert _git(hub, "ls-tree", "-r", "--name-only", branch).split() == ["patches/b.single.diff", "solved.jsonl"]


def test_receive_before_the_run_ends_changes_nothing(grading, monkeypatch):
    work, hub = grading
    monkeypatch.setenv("RUN_STATUS", "in_progress")
    run.main(["send", "--work", str(work)])
    with pytest.raises(SystemExit):
        run.main(["receive", "--work", str(work)])
    assert run.recorded(work / "results.jsonl") == {("old", "single")}
    assert _git(hub, "for-each-ref") != ""
    with pytest.raises(SystemExit):  # 受け取る前に、もう一度は送らない
        run.main(["send", "--work", str(work)])


def test_grading_workflow_takes_the_branch_and_shows_it_as_the_run_title():
    path = Path(__file__).resolve().parents[3] / ".github" / "workflows" / run.GRADE_WORKFLOW
    workflow = YAML(typ="safe").load(path.read_text(encoding="utf-8"))
    assert set(workflow["on"]["workflow_dispatch"]["inputs"]) == {"solved", "ids"}
    assert workflow["run-name"] == "${{ inputs.solved }}"  # receive は実行の題で探す
    assert workflow["permissions"] == {"contents": "read"}
