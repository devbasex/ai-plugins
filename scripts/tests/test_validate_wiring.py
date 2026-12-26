"""説明文書のチェックが `scripts/validate-runtime-plugins.sh` から呼ばれていることを固定する。

チェックそのものが正しくても、既存のチェックから呼ばれていなければ CI では実行されない。
配線が外れたことを、実物のチェックを丸ごと動かさずに検出する。

確かめたいのは**呼び出しの形**であって、ファイル名に触れた行の中身ではない。呼び出し行の
近くで参照先を説明することはむしろ望ましいため、候補からコメント行を除く。
"""

from __future__ import annotations

import pytest
from doc_staleness_helpers import CHECKER, REPO_ROOT
from ruamel.yaml import YAML

VALIDATE = REPO_ROOT / "scripts/validate-runtime-plugins.sh"
CHECKER_NAME = "scripts/check-doc-staleness.py"
WORKFLOW = REPO_ROOT / ".github/workflows/runtime-plugin-validate.yml"
# 同じワークフローのジョブ light-checks が打つので、validate-runtime-plugins.sh では重ねて打たない検査（#6861）
LIGHT_JOB_CHECKS = ["scripts/build-runtime-plugins.sh", "scripts/check-doc-line-limit.py"]
# 配る Skill の外向きリンクと、旧いスクリプトの呼び出しの検査（#4883 の受け入れ条件 3・4）
KEPT_CHECKS = ["scripts/check-plugin-links.py", "scripts/check-legacy-script-calls.py"]


def invocation_lines(body: str, name: str = CHECKER_NAME) -> list[str]:
    """`name` の検査を起動している行。コメント行は候補から除く。"""
    return [line for line in body.splitlines() if name in line and not line.lstrip().startswith("#")]


def test_checker_script_exists() -> None:
    assert CHECKER.is_file()


def test_validate_invokes_the_checker() -> None:
    """コメントで名前に触れているだけの状態を、呼ばれていると読まない。"""
    assert invocation_lines(VALIDATE.read_text(encoding="utf-8"))


def test_a_comment_before_the_call_is_not_taken_as_the_call() -> None:
    body = "\n".join(
        [
            f"# 版数の書式は `{CHECKER_NAME}` の定義に揃える",
            f'run python3 "$ROOT_DIR/{CHECKER_NAME}" --root "$ROOT_DIR"',
        ]
    )
    assert invocation_lines(body) == [f'run python3 "$ROOT_DIR/{CHECKER_NAME}" --root "$ROOT_DIR"']


def test_a_body_without_the_call_has_no_candidate() -> None:
    """呼び出しが外れた状態を、素通りさせない。"""
    assert invocation_lines(f"# {CHECKER_NAME} へ触れるだけの行\n") == []


def test_validate_passes_the_repository_root() -> None:
    """`--root` を渡さないと、チェックは自分の位置から根を推測することになる。"""
    lines = invocation_lines(VALIDATE.read_text(encoding="utf-8"))
    assert lines, f"{VALIDATE} に {CHECKER_NAME} の呼び出し行が無い"
    for line in lines:
        assert "--root" in line


def test_a_call_without_the_root_option_is_detected() -> None:
    lines = invocation_lines(f'run python3 "$ROOT_DIR/{CHECKER_NAME}"\n')
    assert lines and all("--root" not in line for line in lines)


@pytest.mark.parametrize("name", KEPT_CHECKS)
def test_validate_invokes_the_kept_check_with_the_root(name: str) -> None:
    lines = invocation_lines(VALIDATE.read_text(encoding="utf-8"), name)
    assert (REPO_ROOT / name).is_file()
    assert lines, f"{VALIDATE} に {name} の呼び出し行が無い"
    for line in lines:
        assert "--root" in line


@pytest.mark.parametrize("name", LIGHT_JOB_CHECKS)
def test_a_check_in_the_light_job_runs_once_in_ci(name: str) -> None:
    """ワークフローのジョブと validate-runtime-plugins.sh を合わせて、ちょうど 1 回だけ打つ。"""
    lines = [line for path in (WORKFLOW, VALIDATE) for line in invocation_lines(path.read_text(encoding="utf-8"), name)]
    assert len(lines) == 1, lines


def test_light_checks_share_one_setup_and_all_run_after_a_failure() -> None:
    """軽い検査は 1 回の準備の後に名前つきの手順で打ち、前が落ちても残りを打ってジョブを失敗にする（#7129）。"""
    job = YAML(typ="safe").load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["light-checks"]
    setup = [step["uses"].partition("@")[0] for step in job["steps"] if "uses" in step]
    checks = [step for step in job["steps"] if "run" in step]
    assert setup == ["actions/checkout", "actions/setup-python"]
    assert [step["name"] for step in checks] == ["build", "frontmatter", "repo-assumptions", "shell-vars", "repo-secrets", "doc-line-limit"]
    assert all(step["if"] == "${{ !cancelled() }}" and "continue-on-error" not in step for step in checks)
