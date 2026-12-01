"""行数のチェックの振る舞いを固定する（#354 / #399）。

**基準（501 行以上）は `document-style` のルール 9 が定める。** このチェックはそれを機械で
見る。走査の対象は git が追跡する `.md` で、記録は外す。書式が 1 ファイルであることを
前提にする文書は `EXEMPT` で外し、理由を値に持つ。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CHECK = REPO / "scripts" / "check-doc-line-limit.py"


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["python3", str(CHECK), "--root", str(root), *args],
        capture_output=True,
        text=True,
    )


def output_of(result: subprocess.CompletedProcess) -> str:
    return result.stdout + result.stderr


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """git が追跡する `.md` を持つ最小のリポジトリ。

    `EXEMPT` の指し先（`docs/archive/scripts-map/inventory.md`・`plugins/ndf/docs/contracts/commands.md`）を置く。
    **除外の指し先が無いこと自体を失敗として扱う**ため、置かないとチェックそのものが落ちる（#417 の 6）。
    """
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "docs" / "archive" / "scripts-map").mkdir(parents=True)
    (tmp_path / "issues").mkdir()
    (tmp_path / "docs" / "short.md").write_text("x\n" * 10, encoding="utf-8")
    (tmp_path / "docs" / "archive" / "scripts-map" / "inventory.md").write_text("x\n" * 900, encoding="utf-8")
    (tmp_path / "plugins" / "ndf" / "docs" / "contracts").mkdir(parents=True)
    (tmp_path / "plugins" / "ndf" / "docs" / "contracts" / "commands.md").write_text("x\n" * 900, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True, capture_output=True)
    return tmp_path


def untrack(root: Path, rel: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), "rm", "-q", "--cached", rel],
        check=True,
        capture_output=True,
    )
    (root / rel).unlink()


def track(root: Path, rel: str, lines: int) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x\n" * lines, encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", rel], check=True, capture_output=True)
    return path


def test_a_document_within_the_limit_passes(repo: Path) -> None:
    track(repo, "docs/ok.md", 500)
    result = run(repo)
    assert result.returncode == 0, output_of(result)


def test_a_document_over_the_limit_fails(repo: Path) -> None:
    track(repo, "docs/long.md", 501)
    result = run(repo)
    assert result.returncode == 1
    out = output_of(result)
    assert "docs/long.md" in out and "501" in out


def test_records_are_not_scanned(repo: Path) -> None:
    """記録は起きたことをそのまま残すもので、分割の対象ではない。"""
    track(repo, "issues/plan.md", 900)
    result = run(repo)
    assert result.returncode == 0, output_of(result)


def test_untracked_files_are_not_scanned(repo: Path) -> None:
    """追跡していないファイルを入れると、実行した環境で結果が変わる。"""
    (repo / "docs" / "scratch.md").write_text("x\n" * 900, encoding="utf-8")
    result = run(repo)
    assert result.returncode == 0, output_of(result)


def test_an_exempt_document_over_the_limit_passes(repo: Path) -> None:
    """書式が 1 ファイルを前提にする文書は外す。"""
    track(repo, "docs/archive/scripts-map/inventory.md", 900)
    result = run(repo)
    assert result.returncode == 0, output_of(result)


def test_an_exempt_document_under_the_limit_fails(repo: Path) -> None:
    """外したのに基準を下回っているなら、除外そのものが要らない。"""
    track(repo, "docs/archive/scripts-map/inventory.md", 10)
    result = run(repo)
    assert result.returncode == 1
    assert "EXEMPT" in output_of(result)


def test_an_empty_scan_is_a_failure(tmp_path: Path) -> None:
    """走査対象が 0 件のまま通ると、チェックが働いていないことに気づけない。"""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    result = run(tmp_path)
    assert result.returncode == 2


def test_the_report_lists_the_longest_documents(repo: Path) -> None:
    track(repo, "docs/mid.md", 400)
    result = run(repo, "--report")
    assert result.returncode == 0, output_of(result)
    assert "docs/mid.md" in result.stdout


def test_the_check_is_wired_into_the_validation() -> None:
    """既存のチェックから呼ばれていなければ、継続的統合では実行されない。"""
    body = (REPO / "scripts" / "validate-runtime-plugins.sh").read_text(encoding="utf-8")
    lines = [line for line in body.splitlines() if "scripts/check-doc-line-limit.py" in line and not line.lstrip().startswith("#")]
    assert lines, "validate-runtime-plugins.sh から呼ばれていない"


def test_every_exemption_carries_a_reason() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("check_doc_line_limit", CHECK)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.EXEMPT
    assert all(reason.strip() for reason in module.EXEMPT.values())


def test_a_non_ascii_filename_is_scanned(repo: Path) -> None:
    """`git ls-files` は既定で非 ASCII を 8 進エスケープして返す（#417 の 1）。

    このリポジトリの文書はすべて日本語であり、日本語のファイル名を付けた時点で
    行数のチェックを素通りしていた。**失敗が表に出ない形で起きる。**
    """
    track(repo, "docs/日本語.md", 600)
    result = run(repo)
    assert result.returncode == 1, output_of(result)
    assert "日本語.md" in output_of(result)


def test_a_scan_that_is_empty_after_the_exclusions_is_a_failure(repo: Path) -> None:
    """`git ls-files` が非空でも、除外の後に 0 件ならチェックは働いていない（#417 の 2）。"""
    untrack(repo, "docs/short.md")
    untrack(repo, "docs/archive/scripts-map/inventory.md")
    untrack(repo, "plugins/ndf/docs/contracts/commands.md")
    track(repo, "issues/plan.md", 900)
    result = run(repo)
    assert result.returncode == 2, output_of(result)


def test_an_exemption_for_a_missing_file_fails(repo: Path) -> None:
    """除外は片方向ではない。指し先が無い除外は、除外そのものが古い（#417 の 6）。"""
    untrack(repo, "docs/archive/scripts-map/inventory.md")
    result = run(repo)
    assert result.returncode == 1, output_of(result)
    assert "docs/archive/scripts-map/inventory.md" in output_of(result)


def test_a_changelog_over_the_limit_fails(repo: Path) -> None:
    """変更点はファイルに持たないので、`CHANGELOG.md` も行数の上限の対象である（#4882）。"""
    track(repo, "CHANGELOG.md", 900)
    result = run(repo)
    assert result.returncode == 1, output_of(result)
    assert "CHANGELOG.md" in output_of(result)
