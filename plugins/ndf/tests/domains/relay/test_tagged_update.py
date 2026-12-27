"""取得元のマーケットプレイスに Git のタグを指定した導入の更新（#7450）: 中継の更新（`plugin_update.Updater`）と、`ndf run` の工程の境目
（`upgrade.installed_newer`。`ndf supervisor` もここで止まった記録を読んで切り替わる）を、同じ導入に続けて当てる。

`claude plugin` の代わり `Market` は、2026-12-28 に Claude Code 2.1.358 で実測した動きをまねる: マーケットプレイスの更新は登録の `ref` の
中身を取り直し（無ければ既定ブランチのHEAD）、プラグインの更新は取り直した中身のバージョンへ、新しくても古くても入れ替える。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.adapters.claude import Ran
from ndf.domains.relay import plugin_update
from ndf.domains.run import upgrade

URL = "https://example.invalid/ai-plugins.git"
OLD, OWN, LATEST = "12.20.5", "12.20.6", "12.20.7"


class Market:
    """取得元の登録（`known_marketplaces.json`）と導入を持つ `claude plugin`。公開されているバージョンは OLD・OWN・LATEST。"""

    def __init__(self, tmp_path: Path, installed: str, ref: Optional[str]) -> None:
        self.env = {"CLAUDE_CONFIG_DIR": str(tmp_path / "claude")}
        self.work = tmp_path / "work"
        self.plugins = tmp_path / "claude" / "plugins"
        self.fetched = self.installed = installed
        for version in (OLD, OWN, LATEST):
            entry = self.root(version) / "bin" / "ndf"
            entry.parent.mkdir(parents=True)
            entry.write_text("#!/bin/sh\n")
            entry.chmod(0o755)
        self.register(ref)

    def root(self, version: str) -> Path:
        return self.plugins / "cache" / "ai-plugins" / "ndf" / version

    @property
    def known(self) -> Path:
        return self.plugins / "known_marketplaces.json"

    @property
    def ref(self) -> Optional[str]:
        return json.loads(self.known.read_text())["ai-plugins"]["source"].get("ref")

    def register(self, ref: Optional[str]) -> None:
        source = {"source": "git", "url": URL, **({} if ref is None else {"ref": ref})}
        self.known.write_text(json.dumps({"ai-plugins": {"source": source}}))

    def listed(self, **_: Any) -> list[dict[str, Any]]:
        version = self.installed
        return [{"id": "ndf@ai-plugins", "version": version, "scope": "user", "enabled": True, "installPath": str(self.root(version))}]

    def run(self, args: list[str], *_: Any) -> Ran:
        if args[:2] == ["marketplace", "add"]:  # `#` の後ろの無い登録は、指定を外す
            self.register(args[2].partition("#")[2] or None)
            return Ran(0, '{"outcome":"ok"}', "")
        if args[:2] == ["marketplace", "update"]:
            self.fetched = LATEST if self.ref is None else self.ref.removeprefix("ndf--v")
            return Ran(0, '{"outcome":"ok"}', "")
        assert args[0] == "update", args
        before, self.installed = self.installed, self.fetched
        outcome = "up_to_date" if before == self.installed else "updated"
        body = {"outcome": "ok", "updateOutcome": outcome, "oldVersion": before, "newVersion": self.installed}
        return Ran(0, json.dumps(body), "")

    def relay_update(self, own: str = OWN) -> plugin_update.Updated:
        """バージョン `own` で動いている中継の、会話の切り替えの更新。"""
        lock = self.plugins.parent / "plugin-update.lock"
        return plugin_update.Updater(self.root(own), self.work, self.env, 5.0, lock, self.run, self.listed, own)()

    def run_moves_to(self, own: str = OWN) -> Optional[str]:
        """バージョン `own` で動いている `ndf run` が、工程の境目で起動し直すバージョン。続けるなら None。"""
        found = upgrade.installed_newer(self.work, self.env, self.listed, self.root(own), own)
        return None if found is None else found.after


def test_tagged_install_stays_on_the_tag_while_a_newer_version_exists(tmp_path: Path) -> None:
    market = Market(tmp_path, OWN, f"ndf--v{OWN}")
    for _ in range(2):  # 1 回の更新で指定が外れれば、次の更新で最新へ移る
        got = market.relay_update()
        assert (got.result, got.target.version) == ("up_to_date", OWN)
        assert market.run_moves_to() is None
    assert market.ref == f"ndf--v{OWN}"


@pytest.mark.parametrize("to", [LATEST, OLD])
def test_replaced_tag_moves_relay_and_run_to_that_version(tmp_path: Path, to: str) -> None:
    market = Market(tmp_path, OWN, f"ndf--v{OWN}")
    market.register(f"ndf--v{to}")
    assert market.run_moves_to() is None  # 指定を替えただけで、まだ入っていないバージョンへは移らない
    got = market.relay_update()
    assert (got.result, got.before, got.after, got.target.version) == ("updated", OWN, to, to)
    assert market.run_moves_to() == to
    assert market.run_moves_to(own=to) is None  # 移った後は、そのまま続ける
    assert market.ref == f"ndf--v{to}"


def test_untagged_install_moves_to_the_latest(tmp_path: Path) -> None:
    market = Market(tmp_path, OWN, None)
    assert market.relay_update().target.version == LATEST
    assert market.run_moves_to() == LATEST
    assert market.ref is None


@pytest.mark.parametrize("ref", [None, "main", f"ndf--v{LATEST}"])
def test_run_does_not_move_to_an_older_install_that_the_tag_does_not_name(tmp_path: Path, ref: Optional[str]) -> None:
    assert Market(tmp_path, OLD, ref).run_moves_to() is None


def test_run_does_not_move_to_an_older_install_when_the_registry_is_unreadable(tmp_path: Path) -> None:
    market = Market(tmp_path, OLD, f"ndf--v{OLD}")
    market.known.write_text("壊れた JSON")
    assert market.run_moves_to() is None
