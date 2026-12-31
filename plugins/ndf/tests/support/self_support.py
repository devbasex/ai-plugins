"""`ndf self` のテストの共通の部品（#5214）。uv の差し替えと、ファイルを置く・結果を読む補助。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from ndf.contracts import facts
from ndf.domains.entry import place as places


def put(path: Path, text: str, mode: int = 0o644) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def advance_ctime(monkeypatch, path: Path) -> None:
    """`path` の ctime が 1 ns 進んだように見せる。続けて変えたときに実物の ctime が進むかは、環境の刻みで変わるため。"""
    real_stat = os.stat

    def stat(target, **kwargs):
        st = real_stat(target, **kwargs)
        return os.stat_result(tuple(st), {"st_ctime_ns": st.st_ctime_ns + 1}) if str(target) == str(path) else st

    monkeypatch.setattr(os, "stat", stat)


class FakeUv:
    """`run_uv` の差し替え。`tool install` は uv と同じ形（環境・導入記録・保存先のリンク）を作り、子のプロセスを起動しない。"""

    def __init__(self, tool_dir: Path | None = None, bin_dir: Path | None = None, fail: str | None = None) -> None:
        self.calls: list[tuple[list[str], dict]] = []
        self.dirs = (tool_dir, bin_dir)
        self.fail = fail
        self.during = None

    def __call__(self, args, place, environ, python_home=None):
        args = list(args)
        self.calls.append((args, {"place": place, "python_home": python_home}))
        if self.fail is not None and args[:2] == self.fail.split():
            return subprocess.CompletedProcess(args, 1, "", "error: 失敗の模擬\n")
        if args[:2] == ["tool", "dir"]:
            return subprocess.CompletedProcess(args, 0, f"{self.dirs[1] if '--bin' in args else self.dirs[0]}\n", "")
        if args[:2] == ["tool", "install"]:
            if self.during is not None:
                self.during(place, python_home)
            env = place.tool_dir / "ndf-cli"
            target = put(env / "bin" / "ndf", "#!/bin/sh\n", 0o755)
            link = place.bin_dir / "ndf"
            put(env / "uv-receipt.toml", f'[tool]\nentrypoints = [\n    {{ name = "ndf", install-path = "{link}" }},\n]\n')
            link.parent.mkdir(parents=True, exist_ok=True)
            if os.path.lexists(link):
                link.unlink()
            link.symlink_to(target)
        if args[:2] == ["tool", "uninstall"]:
            for path in places.receipt_of(place.tool_dir).paths:  # uv と同じく、記録にあるものだけを消す
                if path.is_symlink():
                    path.unlink()
            shutil.rmtree(place.tool_dir / "ndf-cli")
        return subprocess.CompletedProcess(args, 0, "", "")

    def named(self, head: str) -> list:
        return [c for c in self.calls if c[0][:2] == head.split()]


def last_result(capsys) -> dict:
    captured = capsys.readouterr()
    return {"out": json.loads(captured.out.strip().splitlines()[-1]), "err": captured.err}


def files_under(path: Path) -> set[str]:
    return {str(p.relative_to(path)) for p in path.rglob("*")} if path.exists() else set()


def old_relay_copy(config: Path, root: Path, version: str) -> dict[Path, bytes]:
    """以前の NDF の `ndf relay install` が置いた複製 `relay.py` と `relay.root`・`relay.version` を置き、置いたファイルごとの中身を返す。

    `version` を今のプラグインより古くすると、削除前の SessionStart の `follow` と `restore_entries`、
    ラッパーの `install.follow` が書き込む条件になる（#5214 の受け入れ条件 5 を、既存の導入がある環境で確かめる）。
    """
    ndf_dir = config / "ndf"
    put(ndf_dir / "relay.py", facts.row("entry-legacy", "relay-py")["shipped"][-1].replace("{code}", "3"), 0o755)
    put(ndf_dir / "relay.root", f"{root}\n")
    put(ndf_dir / "relay.version", f"{version}\n")
    return {f: f.read_bytes() for f in sorted(ndf_dir.iterdir())}
