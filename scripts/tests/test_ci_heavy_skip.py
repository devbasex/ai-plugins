"""配布の PR と文書だけの PR で重いジョブを省くかの判定（`scripts/ci-heavy-skip.py`、#1055・#2925）。

一時ディレクトリに最小のリポジトリを作り、版上げの差分とコードの差分を比べる。
GitHub の API は偽物（呼ばれたパスから返す値を決める関数）で置き換える。
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ci-heavy-skip.py"
# 代表のリポジトリのブランチ戦略の設定（NDF のテストの fixture。種類ごとに 1 ファイル）
STRATEGY_FIX = REPO / "plugins" / "ndf" / "tests" / "fixtures" / "branch_strategy"


def write_strategy(root: Path, kind: str) -> None:
    """`root/.ndf/project.json` のセクション `branch_strategy` を種類 `kind` の設定（develop → main）にする。ほかのキーは残す。"""
    p = root / ".ndf" / "project.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {"version": 1}
    doc["branch_strategy"] = json.loads((STRATEGY_FIX / f"{kind}.json").read_text(encoding="utf-8"))
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path: Path, name: str, monkeypatch):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, mod)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def mod(monkeypatch):
    return load(SCRIPT, "ci_heavy_skip_mod", monkeypatch)


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def commit(root: Path, msg: str = "c") -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", msg)
    return git(root, "rev-parse", "HEAD")


def manifest(version: str, name: str = "ndf") -> str:
    return json.dumps({"name": name, "version": version, "description": f"NDF (v{version})", "skills": "./skills/"}, indent=2) + "\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "develop")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    write(root, "plugins/ndf/.claude-plugin/plugin.json", manifest("1.0.0"))
    write(root, "plugins/ndf/.codex-plugin/plugin.json", manifest("1.0.0"))
    write(root, ".claude-plugin/marketplace.json", manifest("1.0.0", "ai-plugins"))
    write(root, "plugins/ndf/README.md", "## v1.0.0 へ更新するとき\n")
    write(root, "plugins/ndf/scripts/tool.py", "print(1)\n")
    write(root, "scripts/tests/test_x.py", "def test_x():\n    pass\n")
    write(root, "CHANGELOG.md", "# Changelog\n")
    write(root, "README.md", "NDFプラグイン v1.0.0\n")
    write(root, "docs/other.md", "other\n")
    # テストが読む文書の宣言（ai-plugins の宣言と同じ形。#2925）
    docs = {
        "files": ["**/*.md", "docs/glossary/glossary.json"],
        "tested": [{"paths": ["docs/glossary.md", "docs/glossary/**"], "tests": ["scripts/tests/test_x.py"]}],
    }
    write(root, ".ndf/project.json", json.dumps({"version": 1, "docs": docs}))
    # ブランチ戦略の宣言（develop → main。ベースブランチを丸ごと出す取り込み方）。規則 3 は宛先の宣言を読む
    write_strategy(root, "web-develop")
    commit(root, "base")
    return root


def bump(root: Path, version: str = "1.0.1") -> None:
    for rel in ("plugins/ndf/.claude-plugin/plugin.json", "plugins/ndf/.codex-plugin/plugin.json"):
        write(root, rel, manifest(version))
    write(root, ".claude-plugin/marketplace.json", manifest(version, "ai-plugins"))
    write(root, "plugins/ndf/README.md", f"## v{version} へ更新するとき\n\n- 本文を書き直した\n")
    write(root, "CHANGELOG.md", f"# Changelog\n\n## v{version}\n\n- #1 を足した\n")
    write(root, "README.md", f"NDFプラグイン v{version}\n")


def none_passed(path: str) -> dict:
    return {"workflow_runs": []}


def decide(mod, root: Path, base: str, head: str, api=none_passed, event="pull_request", workflow="pytest.yml"):
    return tuple(mod.decide(str(root), event, base, head, "o/r", workflow, api=api))[:2]


# --- 1. 版数と説明だけの差分 -------------------------------------------------------


def test_version_and_description_only_diff_skips(mod, repo):
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "-c", "release/v1.0.1")
    bump(repo)
    head = commit(repo, "bump")
    skip, reason = decide(mod, repo, base, head)
    assert skip, reason


@pytest.mark.parametrize(
    "rel, text",
    [
        ("plugins/ndf/scripts/tool.py", "print(2)\n"),
        ("scripts/tests/test_x.py", "def test_x():\n    assert True\n"),
        ("docs/glossary.md", "changed\n"),
        (".github/workflows/pytest.yml", "on: push\n"),
    ],
)
def test_one_line_outside_version_and_description_runs(mod, repo, rel, text):
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "-c", "release/v1.0.1")
    bump(repo)
    write(repo, rel, text)
    head = commit(repo, "bump and more")
    skip, reason = decide(mod, repo, base, head)
    assert not skip
    assert rel in reason


# --- 1b. テストが中身を読まない文書だけの差分 ------------------------------------------


def test_docs_and_issues_markdown_only_diff_skips(mod, repo):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "docs/other.md", "changed\n")
    write(repo, "docs/specifications/new-spec.md", "# 新しい確定仕様\n")
    write(repo, "issues/1/design.md", "# 設計\n")
    head = commit(repo, "docs")
    skip, reason = decide(mod, repo, base, head)
    assert skip, reason


def test_deleted_issue_markdown_skips(mod, repo):
    write(repo, "issues/1/design.md", "# 設計\n")
    base = commit(repo, "plan")
    (repo / "issues/1/design.md").unlink()
    head = commit(repo, "plan-to-spec")
    assert decide(mod, repo, base, head)[0]


@pytest.mark.parametrize("rel", ["docs/figure.svg", "issues/plan.json", "plugins/ndf/scripts/tool.py"])
def test_docs_with_a_non_doc_file_still_run(mod, repo, rel):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "docs/other.md", "changed\n")
    write(repo, rel, "changed\n")
    head = commit(repo, "docs")
    skip, reason = decide(mod, repo, base, head)
    assert not skip
    assert rel in reason


def test_tested_docs_only_diff_skips_with_their_tests(mod, repo):
    """#2925 AC6: 用語集を変えた文書だけの差分（設計・確定仕様化の PR の形）は全体を省き、読むテストだけを出す。"""
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "docs/glossary.md", "changed\n")
    write(repo, "docs/glossary/glossary.json", "{}\n")
    write(repo, "docs/specifications/a.md", "# a\n")
    write(repo, "issues/1/design.md", "# 設計\n")
    head = commit(repo, "design")
    d = mod.decide(str(repo), "pull_request", base, head, "o/r", "pytest.yml", api=none_passed)
    assert d.skip and d.docs_tests == ("scripts/tests/test_x.py",), d.reason


def test_untested_docs_only_diff_has_no_docs_tests(mod, repo):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "docs/other.md", "changed\n")
    head = commit(repo, "docs")
    d = mod.decide(str(repo), "pull_request", base, head, "o/r", "pytest.yml", api=none_passed)
    assert d.skip and d.docs_tests == ()


def test_skill_body_skips_pytest_but_not_runtime_smoke(mod, repo):
    """#2925 決定 8: runtime smoke は振る舞いを決める文書をコードとして扱う。"""
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "plugins/ndf/skills/design/SKILL.md", "---\nname: design\n---\n")
    head = commit(repo, "skill")
    assert decide(mod, repo, base, head)[0]
    skip, reason = decide(mod, repo, base, head, workflow="runtime-plugin-smoke.yml")
    assert not skip and "SKILL.md" in reason


# --- 1c. NDF の本体（plugins/ndf/src/）の差分 ------------------------------------------------


@pytest.mark.parametrize("workflow", ["pytest.yml", "runtime-plugin-smoke.yml"])
def test_ndf_source_diff_runs_heavy_jobs(mod, repo, workflow):
    """入れ替え（#3304）の後、NDF のテストは根の pytest.yml が回す。plugins/ndf のコードの差分は省かない。"""
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "plugins/ndf/src/ndf/cli.py", "X = 1\n")
    write(repo, "issues/1/design.md", "# 設計\n")
    head = commit(repo, "ndf")
    skip, reason = decide(mod, repo, base, head, workflow=workflow)
    assert not skip, reason


def test_merge_group_skips_only_docs_diffs(mod, repo):
    """merge queue の一時コミットでも、文書だけの差分は省く。版数と説明だけの差分（本番の PR の規則）とコードの差分は省かない。"""
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "docs/other.md", "changed\n")
    head = commit(repo, "docs")
    assert decide(mod, repo, base, head, event="merge_group")[0]
    git(repo, "switch", "-q", "-c", "release/v1.0.1", base)
    bump(repo)
    bumped = commit(repo, "bump")
    skip, reason = decide(mod, repo, base, bumped, event="merge_group")
    assert not skip, reason
    write(repo, "plugins/ndf/scripts/tool.py", "print(3)\n")
    assert not decide(mod, repo, base, commit(repo, "code"), event="merge_group")[0]


def test_unreadable_docs_decl_does_not_skip(mod, repo):
    """#2925 AC5: 分け方の宣言が読めなければ省かない。"""
    write(repo, ".ndf/project.json", '{"version": 1, "docs": {"files": "x"}}')
    base = commit(repo, "broken decl")
    write(repo, "docs/other.md", "changed\n")
    head = commit(repo, "docs")
    assert not decide(mod, repo, base, head)[0]


def test_manifest_change_other_than_version_runs(mod, repo):
    base = git(repo, "rev-parse", "HEAD")
    data = json.loads((repo / "plugins/ndf/.claude-plugin/plugin.json").read_text())
    data["skills"] = "./other/"
    write(repo, "plugins/ndf/.claude-plugin/plugin.json", json.dumps(data, indent=2) + "\n")
    head = commit(repo)
    skip, reason = decide(mod, repo, base, head)
    assert not skip and "plugin.json" in reason


def test_new_manifest_file_runs(mod, repo):
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "plugins/new/.claude-plugin/plugin.json", manifest("0.1.0", "new"))
    head = commit(repo)
    assert not decide(mod, repo, base, head)[0]


def test_push_never_skips(mod, repo):
    base = git(repo, "rev-parse", "HEAD")
    bump(repo)
    head = commit(repo)
    assert not decide(mod, repo, base, head, event="push")[0]


# --- 2. develop で通ったコミットを進める main 宛の PR -------------------------------


def release_history(repo: Path) -> tuple[str, str, str]:
    """main ← develop の形を作る。(main の先端, develop で通った P, 版上げを入れた M) を返す。"""
    main = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "main", main)
    write(repo, "plugins/ndf/scripts/tool.py", "print('feature')\n")
    p = commit(repo, "feature")  # develop へ入った機能の変更（develop の push で CI を通る）
    git(repo, "switch", "-q", "-c", "release/v1.0.1")
    bump(repo)
    commit(repo, "bump")
    git(repo, "switch", "-q", "develop")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge release", "release/v1.0.1")
    return main, p, git(repo, "rev-parse", "HEAD")


def fake_api(passed: set[str], calls: list[str] | None = None):
    def api(path: str) -> dict:
        if calls is not None:
            calls.append(path)
        sha = path.split("head_sha=")[1].split("&")[0]
        assert "event=push" in path and "branch=develop" in path and "/workflows/pytest.yml/" in path
        runs = [{"head_sha": sha, "event": "push", "head_branch": "develop", "conclusion": "success"}]
        return {"workflow_runs": runs if sha in passed else []}

    return api


def test_main_pr_whose_head_passed_on_develop_skips(mod, repo):
    main, _, m = release_history(repo)
    skip, reason = decide(mod, repo, main, m, api=fake_api({m}))
    assert skip and m[:12] in reason


def test_main_pr_skips_when_first_parent_passed_and_rest_is_version_only(mod, repo):
    """版上げのマージ M の push の CI が走っている間でも、その前の P が通っていれば省く。"""
    main, p, m = release_history(repo)
    skip, reason = decide(mod, repo, main, m, api=fake_api({p}))
    assert skip and p[:12] in reason


def test_main_pr_runs_when_nothing_passed_on_develop(mod, repo):
    main, _, m = release_history(repo)
    calls: list[str] = []
    assert not decide(mod, repo, main, m, api=fake_api(set(), calls))[0]
    assert calls  # 問い合わせた上で省かない


def test_main_pr_runs_when_only_older_commit_passed(mod, repo):
    """通ったのが機能の変更より前のコミットなら、その変更は試されていないので省かない。"""
    main, _, m = release_history(repo)
    assert not decide(mod, repo, main, m, api=fake_api({main}))[0]


def test_main_pr_skips_when_main_has_only_its_own_merge_commits(mod, repo):
    """main が develop のマージのコミットだけを持ち、それが develop に戻っていない形（このリポジトリの形）。"""
    main, p, m = release_history(repo)
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge develop", main)  # 中身を足さないマージ
    git(repo, "commit", "-q", "--allow-empty", "-m", "noop")
    tip = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "develop")
    skip, reason = decide(mod, repo, tip, m, api=fake_api({p}))
    assert skip, reason


def test_main_pr_runs_when_base_has_commits_not_in_head(mod, repo):
    main, p, m = release_history(repo)
    git(repo, "switch", "-q", "main")
    write(repo, "hotfix.py", "x = 1\n")
    hot = commit(repo, "hotfix")
    assert not decide(mod, repo, hot, m, api=fake_api({m, p}))[0]


def test_failed_or_other_branch_run_does_not_count(mod):
    def api(path):
        return {
            "workflow_runs": [
                {"head_sha": "abc", "event": "push", "head_branch": "develop", "conclusion": "failure"},
                {"head_sha": "abc", "event": "pull_request", "head_branch": "develop", "conclusion": "success"},
                {"head_sha": "abc", "event": "push", "head_branch": "feat/x", "conclusion": "success"},
            ]
        }

    assert not mod.passed_on_branch("o/r", "pytest.yml", "abc", "develop", api)


def test_api_error_does_not_skip(mod):
    def api(path):
        raise RuntimeError("HTTP 403")

    assert not mod.passed_on_branch("o/r", "pytest.yml", "abc", "develop", api)


# --- 出力 ---------------------------------------------------------------------------


def test_cli_writes_github_output(repo, tmp_path):
    base = git(repo, "rev-parse", "HEAD")
    bump(repo)
    head = commit(repo)
    out = tmp_path / "out.txt"
    p = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--root",
            str(repo),
            "--event",
            "pull_request",
            "--base",
            base,
            "--head",
            head,
            "--repo",
            "o/r",
            "--workflow",
            "pytest.yml",
        ],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "GITHUB_OUTPUT": str(out)},
    )
    assert p.returncode == 0, p.stderr
    assert "skip=true" in out.read_text() and "docs_tests=" in out.read_text()


# --- 必須のチェック pytest を返す集約のジョブ（#2925 の AC7） ---------------------------------


def aggregate(shard: str, docs: str, skip: str, docs_tests: str) -> bool:
    """pytest.yml の集約のジョブの run を、ジョブの結果の組で bash -e に打つ。成功なら真。"""
    from ruamel.yaml import YAML

    step = YAML(typ="safe").load((REPO / ".github" / "workflows" / "pytest.yml").read_text())["jobs"]["pytest"]["steps"][0]
    env = {"PATH": "/usr/bin:/bin", "SHARD": shard, "DOCS": docs, "SKIP": skip, "DOCS_TESTS": docs_tests}
    assert set(step["env"]) == set(env) - {"PATH"}
    return subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True).returncode == 0


@pytest.mark.parametrize(
    "shard, docs, skip, docs_tests, ok",
    [
        ("success", "skipped", "false", "", True),  # 全体を回して通った
        ("failure", "skipped", "false", "", False),
        ("cancelled", "skipped", "", "", False),
        ("skipped", "skipped", "true", "", True),  # 省き、文書のテストも無い
        ("skipped", "success", "true", "t/test_g.py", True),  # 省き、文書のテストが通った
        ("skipped", "failure", "true", "t/test_g.py", False),  # 文書のテストが落ちたらマージを塞ぐ
        ("skipped", "skipped", "true", "t/test_g.py", False),  # 出した文書のテストが走らなかった
        ("skipped", "skipped", "false", "", False),  # 省かないのに分けたジョブが走らなかった
    ],
)
def test_required_pytest_check_follows_the_job_results(shard, docs, skip, docs_tests, ok):
    assert aggregate(shard, docs, skip, docs_tests) is ok


def test_required_pytest_check_joins_the_ndf_ok_tools_only_after_the_shards_passed():
    """分けたジョブが通ったら、NDF の ok の出力の確かめを同じジョブの手順で行う（省いた PR では打たない）。"""
    from ruamel.yaml import YAML

    steps = YAML(typ="safe").load((REPO / ".github" / "workflows" / "pytest.yml").read_text())["jobs"]["pytest"]["steps"]
    assert "cli.RESULT_COMMANDS" in steps[-1]["run"]
    assert {step.get("if") for step in steps[1:]} == {"needs.pytest-shard.result == 'success'"}


def test_junit_upload_failure_does_not_fail_the_shard():
    """JUnit XML の成果物は合否を決めないので、根も NDF も転送が落ちてもジョブを落とさない。テストと ndf-ok-tools は落とす（#6744）。"""
    from ruamel.yaml import YAML

    steps = YAML(typ="safe").load((REPO / ".github" / "workflows" / "pytest.yml").read_text())["jobs"]["pytest-shard"]["steps"]
    tolerated = {step.get("with", {}).get("name") for step in steps if step.get("continue-on-error")}
    assert tolerated == {"pytest-junit-${{ matrix.shard }}", "pytest-ndf-junit-${{ matrix.shard }}"}


def test_only_the_upload_that_the_required_check_reads_can_fail_the_shards():
    """所要を測るためだけの成果物の転送が落ちても、必須のチェックを落とさない（#6745）。集約のジョブが読む ndf-ok-tools は落とす。"""
    from ruamel.yaml import YAML

    steps = YAML(typ="safe").load((REPO / ".github" / "workflows" / "pytest.yml").read_text())["jobs"]["pytest-shard"]["steps"]
    uploads = [step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@")]
    assert [step["with"]["name"] for step in uploads if not step.get("continue-on-error")] == ["ndf-ok-tools-${{ matrix.shard }}"]


# --- 3. 宛先の宣言が選んで集める取り込み方なら規則 3 を当てない（#3121 の決定 15） -----------------


# 選んで集める取り込み方（release_branch）と、ベースブランチを丸ごと出す取り込み方（merge_base_branch）の種類
SELECTED, WHOLE = "mobile", "web-develop"


def declared_main(repo: Path, kind: str) -> tuple[str, str, str]:
    """main にブランチ戦略の宣言（種類 `kind`）を置いた形の release_history。main の先端を宣言のコミットにする。"""
    main, p, m = release_history(repo)
    git(repo, "switch", "-q", "main")
    write_strategy(repo, kind)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "decl")  # 土台と同じ宣言でも宣言のコミットを置く
    main = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "develop")
    git(repo, "merge", "-q", "--no-ff", "-m", "sync", "main")
    return main, p, git(repo, "rev-parse", "HEAD")


def test_main_pr_runs_when_the_target_selects_units(mod, repo):
    """受け入れ条件 18: 宛先の宣言が release_branch なら、develop で通っていても全体テストを省かない。"""
    main, _, m = declared_main(repo, SELECTED)
    skip, reason = decide(mod, repo, main, m, api=fake_api({m}))
    assert not skip and "選んだ単位" in reason


def test_main_pr_keeps_rule_3_when_the_target_takes_the_whole_base(mod, repo):
    """宣言が merge_base_branch なら今の規則 3 のまま（比べるブランチは宣言の branches.base）。"""
    main, _, m = declared_main(repo, WHOLE)
    assert decide(mod, repo, main, m, api=fake_api({m}))[0]


def test_a_head_that_rewrites_its_own_declaration_does_not_loosen_the_target(mod, repo):
    """宣言は宛先から読む。head 側で merge_base_branch へ書き換えても、宛先が release_branch なら省かない（決定 12 と同じ考え方）。"""
    main, _, _ = declared_main(repo, SELECTED)
    write_strategy(repo, WHOLE)
    m = commit(repo, "loosen")
    assert not decide(mod, repo, main, m, api=fake_api({m}))[0]
