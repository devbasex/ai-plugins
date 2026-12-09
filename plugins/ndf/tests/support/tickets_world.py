"""チケットの読み書きのテストが共有する、偽の Redmine と文脈の部品（`tests/domains/tickets/conftest.py` の fixture `world` が使う）。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import fake_redmine
import pytest

from ndf.adapters import redmine, run_log
from ndf.core import acceptance_port
from ndf.domains import tickets
from ndf.domains.loop import acceptance
from ndf.domains.tickets import TicketsContext, context_of, read

URL = "https://redmine.example.test"
KEY = "fake-redmine-key-0123456789"
PROJECT = {
    "issues": {
        "primary": "redmine",
        "redmine": {"project": "sample", "statuses": {"done": 5, "rejected": 6, "reopen": 2}, "branch_prefix": "feature/"},
    }
}


@dataclass
class World:
    root: Path
    main: Path
    fake: fake_redmine.FakeRedmine
    ctx: TicketsContext

    def env(self, **over: str) -> dict[str, str]:
        return {"REDMINE_URL": URL, "HOME": str(self.root / "home"), **over}

    def context(self, cwd: Path | None = None, **env: str) -> TicketsContext:
        return context_of(self.main, cwd=cwd or self.main, env=self.env(**env), state=self.root / "state" / "o" / "r", transport=self.fake)


def project(main: Path, **url: str) -> None:
    doc = json.loads(json.dumps(PROJECT))
    doc["issues"]["redmine"].update(url)
    (main / ".ndf").mkdir(parents=True, exist_ok=True)
    (main / ".ndf" / "project.json").write_text(json.dumps(doc), encoding="utf-8")


def joined(root: Path, monkeypatch: pytest.MonkeyPatch, **sections: Any) -> World:
    """キーを持つプロセスとして、偽の Redmine につないだ文脈を作る。`tickets.context_of(main)` も同じ文脈を返す。

    `sections` は `.ndf/project.json` に足すセクション（`branch_strategy` など）。"""
    monkeypatch.setattr(redmine, "_held", KEY)
    monkeypatch.setattr(run_log, "_extra_secrets", [])
    monkeypatch.setitem(acceptance_port._held, "reader", acceptance.ticket_bodies)
    monkeypatch.setattr(acceptance_port, "_overwrites", [])
    read.reset_cache()
    main = root / "main"
    (main / ".git").mkdir(parents=True, exist_ok=True)
    project(main)
    if sections:
        path = main / ".ndf" / "project.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **sections}, ensure_ascii=False), encoding="utf-8")
    w = World(root, main, fake_redmine.FakeRedmine(), None)  # type: ignore[arg-type]
    w.ctx = w.context()
    monkeypatch.setattr(tickets, "context_of", lambda given: w.context())
    return w


def without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """キーを持たないプロセスにする。"""
    monkeypatch.setattr(redmine, "_held", None)
