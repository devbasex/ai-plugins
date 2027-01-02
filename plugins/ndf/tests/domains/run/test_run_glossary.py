"""`ndf run` の工程で用語集を使わせる（#5898）: 指示に用語集の使い方を載せ、AI が足した語から文書を作り直す。設定が無ければ使わずに進む。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from ndf.adapters.github_create import Assignees
from ndf.domains.records import glossary
from ndf.domains.run import flow, steps, terms
from ndf.domains.run.outside import Answer

from .conftest import git
from .test_run import Fake


def _with_glossary(main: Path) -> None:
    (main / ".ndf/glossary.json").write_text(json.dumps({"source": "glossary.json", "document": "docs/words.md"}))
    words = [{"context": "c", "term": "使用量ログ", "meaning": "AI の費用の記録"}]
    (main / "glossary.json").write_text(json.dumps({"contexts": [{"id": "c", "name": "c"}], "terms": words}, ensure_ascii=False))
    glossary.render(main, check=False)
    git(main, "add", "-A")
    git(main, "commit", "-m", "用語集")
    git(main, "push")


def _drive(main: Path, outside: Fake) -> flow.Job:
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, main, outside)
    flow.drive(job, flow.load("prototype"), steps.ACTIONS)
    return job


def test_用語集の使い方を指示に載せ_AI_が足した語から文書を作り直して_render_check_が通る(repo: Path) -> None:
    _with_glossary(repo)
    outside = Fake(repo)
    shown: dict[str, object] = {}

    def ask(prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        source = worktree / "glossary.json"
        g = json.loads(source.read_text(encoding="utf-8"))
        g["terms"].append({"context": "c", "term": "起動先", "meaning": "AI を起動するアカウント"})
        source.write_text(json.dumps(g, ensure_ascii=False), encoding="utf-8")
        return Fake.ask(outside, prompt, worktree, step, env)

    def create_pr(branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:  # PR を出す時点の作業場所を確かめる
        worktree = Path(job.data["worktree"])
        shown["stale"] = glossary.render(worktree, check=True)
        shown["words"] = git(worktree, "show", "HEAD:docs/words/c.md")
        return 70

    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, repo, outside)
    outside.ask, outside.create_pr = ask, create_pr  # type: ignore[method-assign]
    flow.drive(job, flow.load("prototype"), steps.ACTIONS)
    assert job.data["status"] == "done", job.data.get("reason")
    assert "用語集（glossary.json。人が読む文書は docs/words.md）" in outside.prompts[0]
    assert shown["stale"] == []
    assert "起動先" in str(shown["words"])


def test_用語集の設定が無ければ用語集を使わずに最後まで進む(repo: Path) -> None:
    outside = Fake(repo)
    job = _drive(repo, outside)
    assert job.data["status"] == "done", job.data.get("reason")
    assert terms.NONE in outside.prompts[0]


def test_AI_が用語集を壊したら作り直せない理由で止まる(repo: Path) -> None:
    _with_glossary(repo)
    outside = Fake(repo)

    def ask(prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        (worktree / "glossary.json").write_text("{", encoding="utf-8")
        return Fake.ask(outside, prompt, worktree, step, env)

    outside.ask = ask  # type: ignore[method-assign]
    job = _drive(repo, outside)
    assert job.data["status"] != "done"
    assert "用語集の文書を作り直せない" in str(job.data.get("reason"))


def test_語の断片を使う設定なら_新しい語を_1_語_1_ファイルで足させ_文書へ載せる(tmp_path: Path) -> None:
    (tmp_path / ".ndf").mkdir()
    (tmp_path / "words").mkdir()
    setting = {"source": "glossary.json", "document": "docs/words.md", "terms_dir": "words"}
    (tmp_path / ".ndf/glossary.json").write_text(json.dumps(setting))
    (tmp_path / "glossary.json").write_text(json.dumps({"contexts": [{"id": "c", "name": "c"}], "terms": []}))
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "用語集")
    assert "words/<語>.json を 1 語 1 ファイルで足す" in terms.guide(tmp_path)
    with terms.render_after(tmp_path):
        term = {"context": "c", "term": "起動先", "meaning": "AI を起動するアカウント"}
        (tmp_path / "words/起動先.json").write_text(json.dumps(term, ensure_ascii=False), encoding="utf-8")
    assert "起動先" in (tmp_path / "docs/words/c.md").read_text(encoding="utf-8")
