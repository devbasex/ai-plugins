"""check-benchmark-repos.py（#5782）のテスト。この木の NDF と、取ったことにした一時のリポジトリを照らす。"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("check_benchmark_repos", REPO_ROOT / "scripts/check-benchmark-repos.py")
chk = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = chk
_SPEC.loader.exec_module(chk)

KNOWN = chk.Known(REPO_ROOT)


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    return tmp_path


def test_removed_skill_and_command_name_the_file_and_line(tmp_path: Path) -> None:
    top = _repo(
        tmp_path,
        {
            "AGENTS.md": "# 開発\n\n`/ndf:development-workflow` で進める。\n`/ndf:removed-skill` と `ndf gone-command` も使う。\n`ndf run 12`\n",
            ".claude/skills/x/SKILL.md": "plugins/ndf/skills/removed-skill/SKILL.md を読む。ndf:researcher に渡す\n",
        },
    )
    assert chk.check(top, KNOWN) == [
        "`AGENTS.md` の 4 行目: Skill `ndf:removed-skill` が新しい NDF に無い",
        "`AGENTS.md` の 4 行目: コマンド `ndf gone-command` が新しい NDF に無い",
        "`.claude/skills/x/SKILL.md` の 1 行目: Skill `plugins/ndf/skills/removed-skill` が新しい NDF に無い",
    ]


def test_settings_are_read_with_the_new_schema(tmp_path: Path) -> None:
    top = _repo(
        tmp_path,
        {
            ".ndf/release.json": json.dumps({"version": 1, "steps": []}),
            ".ndf/worktree.json": json.dumps({"version": 1, "base_branch": "develop"}),
            ".ndf/old.json": "{}",
            ".ndf/notes.md": "本文",
        },
    )
    found = chk.check(top, KNOWN)
    assert found[0] == "`.ndf/old.json`: 新しい NDF が読まない設定ファイル"
    assert found[1].startswith("`.ndf/worktree.json` の `(最上位)`: 新しい NDF の設定のスキーマに合わない（") and "base_branch" in found[1]
    assert len(found) == 2


def test_record_file_listed_in_the_contract_is_not_a_finding(tmp_path: Path) -> None:
    """保存先の表にあるファイルは、人が決める設定でなく記録でも食い違いに数えない（#7728）。"""
    top = _repo(tmp_path, {".ndf/upgrades.json": "{}", ".ndf/old.json": "{}"})
    assert chk.check(top, KNOWN) == ["`.ndf/old.json`: 新しい NDF が読まない設定ファイル"]


def test_settings_findings_do_not_carry_the_values(tmp_path: Path) -> None:
    """載せる先は公開の PR なので、非公開のリポジトリの設定の値を出さない（#6125）。"""
    step = {"name": "a", "stage": "private-value", "command": ["t"]}
    top = _repo(tmp_path, {".ndf/release.json": json.dumps({"version": 1, "steps": [step]})})
    assert chk.check(top, KNOWN) == ["`.ndf/release.json` の `steps/0/stage`: 新しい NDF の設定のスキーマに合わない（スキーマの enum）"]


def test_unreadable_repos_are_warned_without_stopping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """認証が無く読めないリポジトリがあれば、表の前の警告に名前を書き、終了コードは 0 のまま（#6125）。"""
    monkeypatch.setattr(chk, "fetch", lambda repo, dest: "could not read Username" if repo == "o/private" else None)
    config = tmp_path / "repos.json"
    config.write_text(json.dumps({"repos": [{"repo": r, "phase": "初期開発"} for r in ("o/public", "o/private")]}), encoding="utf-8")
    assert chk.main(["--config", str(config)]) == 0
    warning, table = capsys.readouterr().out.split("| リポジトリ |")
    assert "> [!WARNING]" in warning and "o/private" in warning and "o/public" not in warning
    assert "| o/private | 初期開発 | **照らせていない** |" in table


def test_report_has_no_warning_when_every_repo_was_read() -> None:
    assert "WARNING" not in chk.report([({"repo": "o/a", "phase": "初期開発"}, None, [])])


def test_report_lists_findings_and_unreadable_repos() -> None:
    rows = [
        ({"repo": "o/a", "phase": "初期開発"}, None, ["`AGENTS.md` の 4 行目: Skill `ndf:x` が新しい NDF に無い"]),
        ({"repo": "o/b", "phase": "運用中"}, "remote: Repository not found.\nfatal: ...", []),
        ({"repo": "o/c", "phase": "運用中"}, None, []),
    ]
    text = chk.report(rows)
    assert "| o/a | 初期開発 | 食い違い 1 件 |" in text
    assert "| o/c | 運用中 | 食い違いなし |" in text
    assert "- o/a の `AGENTS.md` の 4 行目: Skill `ndf:x` が新しい NDF に無い" in text
    assert "- o/b: 読めなかった（remote: Repository not found. fatal: ...）" in text


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_stopped_run_removes_its_temporary_folder(tmp_path: Path, sig: signal.Signals) -> None:
    """途中で止められても、一時のディレクトリ（`ndf-benchmark-*`）を残さない（#6754）。"""
    bin_dir, tmp = tmp_path / "bin", tmp_path / "tmp"
    bin_dir.mkdir()
    tmp.mkdir()
    started = tmp_path / "started"
    fake_git = bin_dir / "git"
    fake_git.write_text(f'#!/bin/sh\ntouch "{started}"\nexec sleep 60\n', encoding="utf-8")
    fake_git.chmod(0o755)
    config = tmp_path / "repos.json"
    config.write_text(json.dumps({"repos": [{"repo": "o/r", "phase": "initial"}]}), encoding="utf-8")
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(tmp)}
    run = subprocess.Popen([sys.executable, str(REPO_ROOT / "scripts/check-benchmark-repos.py"), "--config", str(config)], env=env)
    try:
        deadline = time.monotonic() + 30
        while not started.exists():
            assert time.monotonic() < deadline, "git の代わりが起動しない"
            time.sleep(0.05)
        assert list(tmp.glob("ndf-benchmark-*"))
        run.send_signal(sig)
        assert run.wait(timeout=30) == 128 + sig
    finally:
        run.kill()
    assert list(tmp.glob("ndf-benchmark-*")) == []
