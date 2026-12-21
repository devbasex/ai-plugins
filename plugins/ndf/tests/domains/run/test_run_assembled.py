"""`ndf run` とまとめの文書を版上げで組み立てる設定（#6835）: 指示に断片を直すことと最新のまとめの文書の場所を載せ、用語集の文書を作り直さない。
マージ先のマージで、PR がまとめの文書へ直に書いた変更を AI を呼ばずに断片へ移す。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import pytest

from ndf.domains.records import doc_parts, glossary
from ndf.domains.run import terms
from ndf.domains.run.outside import Answer, Behind

from .conftest import git
from .test_run import Fake, drive

DOC = "# 設計\n\n始めの段落。\n\n終わりの段落。\n"


def _release(place: Path) -> None:
    path = place / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "workflow": {"assembled_docs": "release"}}))


@pytest.fixture
def other(repo: Path, tmp_path: Path) -> Path:
    """まとめの文書を版上げで組み立てる設定で、`docs/app/design.md` をまだ分けていないリポジトリの、別の clone。"""
    place = tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(place))
    _release(place)
    (place / "docs/app").mkdir(parents=True)
    (place / "docs/app/design.md").write_text(DOC, encoding="utf-8")
    git(place, "add", "-A")
    git(place, "commit", "-m", "文書")
    git(place, "push")
    git(repo, "pull")
    return place


class BeforeSplit(Fake):
    """AI はまとめの文書へ直に段落を書き足す。最初のマージの前に、マージ先は文書を断片へ分け、版上げで組み立て直す。"""

    def __init__(self, main: Path, other: Path):
        super().__init__(main)
        self.other = other
        self.merge_errors = [Behind("遅れている")]

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        doc = worktree / "docs/app/design.md"
        if "PR の段落" not in doc.read_text(encoding="utf-8"):
            doc.write_text(DOC.replace("終わりの段落。", "PR の段落。\n\n終わりの段落。"), encoding="utf-8")
        return answer

    def merge(self, *args: object, **kwargs: object) -> None:
        if self.merge_errors:
            doc_parts.split_doc(self.other, "docs/app/design.md")
            parts = self.other / "docs/app/fragments/design"
            (parts / "00150.md").write_text("マージ先の段落。\n", encoding="utf-8")
            doc_parts.build_docs(self.other, check=False)
            git(self.other, "add", "-A")
            git(self.other, "commit", "-m", "断片へ分けて版上げ")
            git(self.other, "push")
        super().merge(*args, **kwargs)  # type: ignore[arg-type]


def test_PR_がまとめの文書へ直に書いた変更は_AI_を呼ばずに断片へ移り_まとめの文書はマージ先の中身になる(
    repo: Path, other: Path, tmp_path: Path
) -> None:
    outside = BeforeSplit(repo, other)
    data = drive(repo, outside)
    assert (data["status"], data["conflicts"]) == ("done", 0), data.get("reason")
    assert "resolve" not in [t["step"] for t in data["times"]]
    head = outside.heads[-1]
    origin = tmp_path / "origin.git"
    assert git(origin, "show", f"{head}:docs/app/design.md") == git(other, "show", "HEAD:docs/app/design.md")
    names = git(origin, "ls-tree", "--name-only", f"{head}", "docs/app/fragments/design/").split()
    texts = [git(origin, "show", f"{head}:{n}") for n in names]
    assert "PR の段落。\n" in texts and "マージ先の段落。\n" in texts


def test_指示に断片を直すことと最新のまとめの文書の場所を載せ_用語集の文書は作り直さない(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf/project.json").write_text(json.dumps({"workflow": {"assembled_docs": "release"}}))
    (tmp_path / ".ndf/glossary.json").write_text(json.dumps({"source": "glossary.json", "document": "docs/words.md", "terms_dir": "words"}))
    (tmp_path / "glossary.json").write_text(json.dumps({"contexts": [{"id": "c", "name": "c"}], "terms": []}))
    (tmp_path / "words").mkdir()
    glossary.render(tmp_path, check=False)
    tracked = (tmp_path / "docs/words/c.md").read_text(encoding="utf-8")
    shown = terms.guide(tmp_path)
    assert "docs/<対象>/fragments/" in shown and f"{terms.view_dir(tmp_path)}/" in shown
    with terms.render_after(tmp_path):
        term = {"context": "c", "term": "起動先", "meaning": "AI を起動するアカウント"}
        (tmp_path / "words/起動先.json").write_text(json.dumps(term, ensure_ascii=False), encoding="utf-8")
    assert (tmp_path / "docs/words/c.md").read_text(encoding="utf-8") == tracked  # まとめの文書は版上げの PR が作り直す
    assert terms.view_dir(tmp_path) == ".ndf/tmp/assembled"
