"""チケットの読み書きのテストが共有する、偽の Redmine と文脈の部品（`tests/domains/tickets/conftest.py` の fixture `world` が使う）。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import fake_redmine

from ndf.domains.tickets import TicketsContext, context_of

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
