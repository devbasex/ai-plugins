"""`ndf.progress` の工程の呼び出しのテストが共有する、スプリントの作業場所と worker の既定の差し替え。"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import strategy_fixture

from ndf.adapters import github
from ndf.core import route
from ndf.progress import gate


def sprint_repo(tmp_path: Path, project: dict | None = None) -> Path:
    """ブランチ sprint/s1 に居る作業場所（リモート無し）。マージ先はブランチ戦略の設定（web-develop）のベースブランチ develop、
    `project` は `.ndf/project.json` のほかのセクション。"""
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "sprint/s1", str(repo)], check=True)
    strategy_fixture.write(repo, "web-develop", project)
    return repo


def with_remote(repo: Path) -> Path:
    """作業場所にリモート origin（隣の裸のリポジトリ）を足して返す。工程「実装」は単位を調べるために開始時にリモートから
    ブランチを取得し、取得できなければ止まる（#4369）。リモートにブランチが無いことは確かめられるので、そのまま流れる。"""
    remote = repo.parent / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(remote)], check=True)
    return remote


def with_github_remote(repo: Path, slug: str = "o/r") -> None:
    """作業場所にリモート origin（GitHub の `slug` の URL。取得はしない）を足す。設計 PR のマージ先はこのリモートの
    リポジトリから読む（`route.design_pr_base`。#3702）。"""
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", f"https://github.com/{slug}.git"], check=True)


def with_design_pr_base(monkeypatch, base: str = "main") -> list[tuple[str, int]]:
    """設計 PR のマージ先を読む GitHub の問い合わせ（`GitHub.pull`）を、マージ先 `base` を返す偽物に替える。

    問い合わせた `(リポジトリ, PR の番号)` を返り値の並びに集める。"""
    asked: list[tuple[str, int]] = []

    class Hub:
        def __init__(self, slug: str, client: object) -> None:
            self.slug = slug

        def pull(self, number: int) -> SimpleNamespace:
            asked.append((self.slug, number))
            return SimpleNamespace(base_ref=base)

    monkeypatch.setattr(github, "GitHub", Hub)
    monkeypatch.setattr(github, "client", lambda *a, **k: None)
    return asked


def with_worker(monkeypatch) -> None:
    """params.json の worker の既定を偽の起動に替える（プランに載ったことを見分けるため）。"""
    _set_worker(monkeypatch, ["ndf-worker"])


def without_worker(monkeypatch) -> None:
    """params.json の worker の既定を外す（差し込みがどの出所からも決まらない場合を作るため）。"""
    _set_worker(monkeypatch, None)


def review_values(issue: int, head: str) -> dict:
    """standard の工程「計画」・設計の PR のレビュー・単位の確かめが出す値（#3702）。`head` はレビューしたコミット。"""
    unit = {
        "kind": "unit",
        "file": f"issues/issue-{issue}-plan.units.json",
        "name": "単位",
        "order": 1,
        "merge": 1,
        "after": [],
        "issues": [issue],
        "tasks": [{"id": "T1", "issue": issue}],
        "criteria": [f"{issue}:1"],
        "lines": 10,
        "touches": ["a.py"],
    }
    reviewed = {"repo": "o/r", "pr": 7, "head": head, "base": "main"}
    units = {
        "head": head,
        "branch": "sprint/s1",
        "issues": [issue],
        "handling": {str(issue): {"handling": "実装する", "into": None}},
        "omitted": [],
        "limits": {"target": 400, "max": 1000},
        "criteria": {str(issue): 1},
        "units": [unit],
    }
    return {"plan_omitted": [], "reviewed": reviewed, "design_units": units}


def observed(values: dict):
    """設計承認ゲートが読む今の PR（レビューした対象のまま）を返す観測を作る。"""

    def observe(q, *, material=True):
        got = values["reviewed"]
        return gate.Target(got["head"], None, got["repo"], got["pr"], got["base"], False)

    return observe


def _set_worker(monkeypatch, default: list[str] | None) -> None:
    held = route.params()
    monkeypatch.setattr(route, "params", lambda: {**held, "worker": replace(held["worker"], default=default)})
