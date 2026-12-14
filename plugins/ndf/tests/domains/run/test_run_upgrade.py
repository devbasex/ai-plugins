"""`ndf run` の工程の境目のバージョンの確かめ（`upgrade`・`flow`・`cli`・`detach`）: 新しい導入があれば止まり、新しいバージョンで続きから進む。
読めない形の記録では止まって理由を出す（#5856）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from ndf.contracts import exit_codes
from ndf.domains.run import cli as run_cli
from ndf.domains.run import detach, flow, procedures, steps, switch, upgrade

from .test_run import PROTOTYPE, Fake, drive


def _cache(tmp_path: Path, *versions: str) -> tuple[dict[str, str], dict[str, Path]]:
    """`CLAUDE_CONFIG_DIR` の下の導入のキャッシュに、バージョンごとの根と実行できる `bin/ndf` を作る。"""
    config = tmp_path / "claude"
    roots = {}
    for version in versions:
        root = config / "plugins/cache/ai-plugins/ndf" / version
        (root / "bin").mkdir(parents=True)
        (root / "bin/ndf").write_text("#!/bin/sh\n")
        (root / "bin/ndf").chmod(0o755)
        roots[version] = root
    return {"CLAUDE_CONFIG_DIR": str(config)}, roots


def _row(root: Path, version: str) -> dict:
    return {"id": "ndf@ai-plugins", "enabled": True, "scope": "user", "installPath": str(root), "version": version}


def test_installed_newer_reads_the_install_record_not_path(tmp_path: Path) -> None:
    env, roots = _cache(tmp_path, "12.0.1", "12.0.2")
    listed = lambda **_: [_row(roots["12.0.2"], "12.0.2")]  # noqa: E731
    got = upgrade.installed_newer(tmp_path, env, listed, roots["12.0.1"], "12.0.1")
    assert got is not None and (got.before, got.after, got.entry) == ("12.0.1", "12.0.2", roots["12.0.2"] / "bin/ndf")
    same = lambda **_: [_row(roots["12.0.1"], "12.0.1")]  # noqa: E731
    assert upgrade.installed_newer(tmp_path, env, same, roots["12.0.1"], "12.0.1") is None  # 同じバージョンなら続ける


def test_installed_newer_skips_code_outside_the_install_cache(tmp_path: Path) -> None:
    def listed(**_: object) -> list:
        raise AssertionError("開発のチェックアウトでは一覧を読まない")

    assert upgrade.installed_newer(tmp_path, {}, listed, tmp_path / "checkout", "12.0.1") is None


def test_新しいバージョンが現れると次の工程を始めずに止まり_新しいバージョンで最後まで進む(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entry = tmp_path / "12.0.2/bin/ndf"
    checks = iter([None] * 4 + [upgrade.Newer("12.0.1", "12.0.2", entry)])  # 準備・実装・文書・検査の後、PR の前に上がる
    monkeypatch.setattr(flow.upgrade, "installed_newer", lambda _main: next(checks, None))
    old = Fake(repo)
    data = drive(repo, old)
    assert (data["status"], data["step"]) == ("stopped", "pr")
    assert "12.0.2" in data["reason"] and old.calls == ["ask", "check"]  # 動いていた検査は終えてから止まる
    assert data["relaunch"] == {"from": "12.0.1", "to": "12.0.2", "entrypoint": str(entry)}
    monkeypatch.setattr(flow.upgrade, "installed_newer", lambda _main: None)  # 新しいバージョンで起動し直した
    new = Fake(repo)
    done = drive(repo, new)
    assert (done["status"], new.calls) == ("done", ["pr", "merge", "close"])  # 済んだ工程は繰り返さない
    assert done["relaunch"] is None
    assert [(u["from"], u["to"], u["step"]) for u in done["upgrades"]] == [("12.0.1", "12.0.2", "pr")]


@pytest.mark.parametrize(
    ("change", "expect"),
    [({"step": "消えた工程", "status": "stopped"}, "工程 消えた工程"), ({"times": "壊れた値"}, "値の型が違う: times")],
)
def test_読めない形の記録では止まり理由を出す(repo: Path, change: dict, expect: str) -> None:
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    outside = Fake(repo)
    job = flow.Job.open(7, folder, repo, outside)
    job.data.update(change)
    flow.drive(job, procedures.workflow_of(PROTOTYPE), steps.ACTIONS)
    assert job.data["status"] == "stopped" and outside.calls == []
    assert "記録の形を読めないので続けない" in job.data["reason"] and expect in job.data["reason"]


def test_読めないモードの記録では止まり理由を出す(repo: Path) -> None:
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    outside = Fake(repo)
    job = flow.Job.open(7, folder, repo, outside)
    job.data["mode"] = "無いモード"
    flow.run(job, switch.choose_mode, steps.ACTIONS)
    assert job.data["status"] == "stopped" and "モード 無いモード を読めない" in job.data["reason"]


def test_relaunch_stop_ends_with_relaunch_code_and_hands_entry_to_loop(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    moved = {"from": "12.0.1", "to": "12.0.2", "entrypoint": "/x/12.0.2/bin/ndf"}
    job = SimpleNamespace(data={"status": flow.STOPPED, "relaunch": moved})
    mark = tmp_path / "mark.json"
    code = run_cli._relaunch_stop([job], [], {"done": 0}, [], str(mark))
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert code == exit_codes.code_of("relaunch")
    assert (out["status"], out["cause"]["kind"], out["metrics"]["relaunch"]) == ("stopped", "relaunch", moved)
    assert Path(f"{mark}{detach.NEXT}").read_text() == moved["entrypoint"]
    assert run_cli._relaunch_stop([SimpleNamespace(data={"status": flow.STOPPED, "relaunch": None})], [], {}, [], None) is None


def _fake(path: Path, log: Path, body: str) -> Path:
    path.write_text(f'#!/bin/sh\necho "$0 $*" >> "{log}"\n{body}\n')
    path.chmod(0o755)
    return path


def test_loop_relaunches_with_new_entry_on_relaunch_code(tmp_path: Path) -> None:
    log, mark = tmp_path / "log", tmp_path / "mark.json"
    mark.write_text("{}")
    new = _fake(tmp_path / "new-ndf", log, "exit 0")
    old = _fake(tmp_path / "old-ndf", log, f'printf %s "{new}" > "{mark}{detach.NEXT}"\nexit {exit_codes.code_of("relaunch")}')
    subprocess.run(["sh", "-c", detach.loop_script(), "t", str(mark), str(old), "", "run", "1"], check=True, timeout=30)
    assert log.read_text().splitlines() == [f"{old} run 1", f"{new} run 1"]  # 同じ引数で新しいバージョンを打つ
    assert not mark.exists() and not Path(f"{mark}{detach.NEXT}").exists()
