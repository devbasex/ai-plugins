"""段階 `prepare` の手順が書いたファイルを、`ndf run --release` が版上げのコミットに入れる（#6834。本物の git と、偽の GitHub）。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.domains.run import release as run_release

from . import test_run_release

made = test_run_release.made  # 1.2.3 を出した後のリポジトリと偽の GitHub

SUMMARY = "docs/summary.md"
# 断片（docs/parts/ の下）を名前の順につないだファイルを組み立てる
BUILD = "import pathlib; p = sorted(pathlib.Path('docs/parts').iterdir()); pathlib.Path('docs/summary.md').write_text(''.join(f.read_text() for f in p))"


@pytest.fixture(autouse=True)
def _real_sleep(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """`made` が待ちを禁じた後に、本物の待ちへ戻す（手順のプロセスの終わりを待つ）。"""
    monkeypatch.setattr(run_release.time, "sleep", test_run_release.REAL_SLEEP)


def _configure(made: SimpleNamespace, command: list[str], writes: list[str], branch: str = "main") -> None:
    """断片を 2 つ置き、段階 prepare の手順を 1 つ書いた設定を `branch` へ送る。"""
    for name, text in (("a.md", "一\n"), ("b.md", "二\n")):
        path = made.work / "docs/parts" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    step = {"name": "断片から組み立てる", "stage": "prepare", "command": command, "writes": writes}
    test_run_release._write(made.work, ".ndf/release.json", {"version": 1, "steps": [step]})
    git_sandbox.sh(made.work, "add", "-A")
    git_sandbox.sh(made.work, "commit", "-q", "-m", "断片とリリースの設定")
    git_sandbox.sh(made.work, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")


def _show(made: SimpleNamespace, ref: str, rel: str = SUMMARY) -> str:
    return git_sandbox.sh(made.origin, "show", f"{ref}:{rel}")


def test_prepare_writes_go_into_the_bump_pull(made: SimpleNamespace) -> None:
    _configure(made, ["python3", "-c", BUILD], ["docs/summary.md"])
    assert run_release.release("patch", made.work)["version"] == "1.2.4"
    assert _show(made, "release/v1.2.4") == "一\n二\n"
    assert _show(made, "main") == "一\n二\n"
    changed = git_sandbox.sh(made.origin, "diff", "--name-only", "release/v1.2.4^", "release/v1.2.4").split()
    assert SUMMARY in changed and test_run_release.PLUGIN in changed  # バージョンと同じ 1 つのコミットに入る


def test_prepare_on_unversioned_develop_reaches_develop_after_the_sync(made: SimpleNamespace) -> None:
    """バージョンの保存先を持たない設定（`version_store` が `none`）でも組み立てて入れ、戻す PR の後は develop も main と同じになる。"""
    test_run_release._unversioned(made)
    test_run_release._develop_to_main(made)
    _configure(made, ["python3", "-c", BUILD], ["docs/summary.md"], branch="develop")
    assert test_run_release._approved(made)["version"] == "0.0.1"
    assert _show(made, "release/v0.0.1") == "一\n二\n"
    assert made.hub.created[1]["title"] == "Sync: main を develop へ戻す"
    assert _show(made, "develop") == _show(made, "main") == "一\n二\n"


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (["python3", "-c", f"{BUILD}; open('stray.txt', 'w').write('x')"], "の外が変わった: stray.txt"),
        (["python3", "-c", "raise SystemExit(4)"], "終了コード 4 で失敗"),
    ],
    ids=["outside_writes", "failed"],
)
def test_prepare_stops_without_a_pull(made: SimpleNamespace, command: list[str], reason: str) -> None:
    """`writes` の外を変えたか落ちたら、ブランチを送らず PR も作らずに理由を出して止まる（`report` のように先へ進まない）。"""
    _configure(made, command, ["docs/summary.md"])
    with pytest.raises(run_release.ReleaseError, match=f"段階 prepare の手順で止めた.*{reason}"):
        run_release.release("patch", made.work)
    assert made.hub.created == []
    assert git_sandbox.sh(made.origin, "branch", "--list", "release/v1.2.4") == ""


def test_prepare_without_changes_releases_as_before(made: SimpleNamespace) -> None:
    """組み立てた結果が今のものと同じで差分が空でも、版上げは今までどおり進む。"""
    (made.work / "docs").mkdir()
    (made.work / SUMMARY).write_text("一\n二\n", encoding="utf-8")
    _configure(made, ["python3", "-c", BUILD], ["docs/summary.md"])
    assert run_release.release("patch", made.work)["release"].endswith("sample--v1.2.4")
    changed = git_sandbox.sh(made.origin, "diff", "--name-only", "release/v1.2.4^", "release/v1.2.4").split()
    assert changed == [test_run_release.PLUGIN]


def test_rerun_does_not_commit_the_prepare_twice(made: SimpleNamespace, tmp_path: Path) -> None:
    """CI で止まった版上げを流し直しても、組み立ては流し直さず、版上げのブランチのコミットは 1 つのまま。"""
    ran = tmp_path / "ran.txt"  # リポジトリの外に、手順を流した回数を残す
    _configure(made, ["python3", "-c", f"{BUILD}; open({str(ran)!r}, 'a').write('x')"], ["docs/summary.md"])
    made.hub.conclusion = "failure"
    with pytest.raises(run_release.ReleaseError):
        run_release.release("patch", made.work)
    made.hub.conclusion = "success"
    assert run_release.release("patch", made.work)["version"] == "1.2.4"
    assert ran.read_text() == "x"
    assert len(made.hub.created) == 1
    tip = git_sandbox.sh(made.origin, "rev-parse", "main^1", strip=True)  # 版上げの前の main
    assert git_sandbox.sh(made.origin, "rev-list", "--count", f"{tip}..release/v1.2.4", strip=True) == "1"
    assert _show(made, "main") == "一\n二\n"


def test_版上げの_PR_に設定のラベルが付く(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    path = made.work / ".ndf/project.json"
    setting = {"labels": ["auto"], "labels_by_kind": {"other": ["release"]}}
    test_run_release._write(made.work, ".ndf/project.json", {**json.loads(path.read_text()), "workflow": {"pull_request": setting}})
    git_sandbox.sh(made.work, "commit", "-qam", "PR の設定")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    marked: list[tuple[int, list[str]]] = []
    monkeypatch.setattr(run_release.pull_marks.issues_gh, "add_labels", lambda hub, pr, labels: marked.append((pr, labels)))
    run_release.release("patch", made.work)
    assert marked == [(9, ["auto", "release"])]
