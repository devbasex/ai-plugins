"""段階（`phase`）のテストの、使い捨てのリポジトリと、GitHub の偽の応答（#7714・#7756）。

テストは `import phase_world` で読む。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from git_sandbox import sh

from ndf.domains.project import phase_facts as pf
from ndf.domains.project import phase_judge as pj

SCOPE_403 = "gh: You need at least read:packages scope to list packages. (HTTP 403)"
NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)


def pages_of(rows: list[Any]) -> Callable[[str], list[Any]]:
    """`rows` を、GitHub の API のパスが求めるページに分けて返す応答。"""

    def page(path: str) -> list[Any]:
        query = parse_qs(urlsplit(path).query)
        size, at = int(query["per_page"][0]), int(query["page"][0])
        return rows[(at - 1) * size : at * size]

    return page


class Hub:
    """GitHub の偽の応答。`answers` は API のパスの始まり → 応答（例外なら上げ、関数ならパスを渡す）。長いものを先に当てる。`asked` は読んだパス。"""

    def __init__(self, **repo: Any) -> None:
        self.asked: list[str] = []
        self.answers: dict[str, Any] = {
            "repos/o/r": {
                "full_name": "o/r",
                "owner": {"login": "o", "type": "User"},
                "fork": False,
                "archived": False,
                "has_pages": False,
                "permissions": {"push": True},
                "template_repository": None,
                **repo,
            },
            **{f"repos/o/r/{name}": [] for name in ("releases", "tags", "deployments", "issues", "collaborators", "pulls")},
            "repos/o/r/environments": {"total_count": 0, "environments": []},
            "users/o/packages": [],
        }

    def __call__(self, path: str) -> Any:
        self.asked.append(path)
        key = max((k for k in self.answers if path.startswith(k)), key=len)
        answer = self.answers[key]
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            return answer(path)
        return answer


class World:
    """手元のリポジトリと、GitHub の代わりの空のリモート。"""

    def __init__(self, base: Path) -> None:
        self.base, self.top, self.hub = base, base / "repo", Hub()
        sh(base, "init", "-q", "--bare", "-b", "main", "hub.git")
        sh(base, "init", "-q", "-b", "main", "repo")
        sh(self.top, "remote", "add", "origin", str(base / "hub.git"))

    def put(self, *paths: str, text: str = "x\n") -> None:
        for path in paths:
            (self.top / path).parent.mkdir(parents=True, exist_ok=True)
            (self.top / path).write_text(text, encoding="utf-8")

    def commit(self, *paths: str, text: str = "x\n", times: int = 1, message: str = "c") -> None:
        self.put(*paths, text=text)
        sh(self.top, "add", "-A")
        for _ in range(times):
            sh(self.top, "commit", "-q", "--allow-empty", "-m", message)

    def push(self, *refs: str) -> None:
        sh(self.top, "push", "-q", "origin", *(refs if refs else ("main",)))

    def facts(self) -> dict[str, pf.Fact]:
        return pf.collect_facts(self.top, time.monotonic() + 60, self.hub, "o/r")

    def judged(self) -> pj.Judged:
        return pj.judge_phase(self.facts(), pf.phase_rules(), NOW)
