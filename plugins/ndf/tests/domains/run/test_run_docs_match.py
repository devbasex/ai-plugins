"""文書の工程が AI に渡す「受け持ちの無いファイル」から、テストのファイルを外す（#6649）。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ndf.adapters.git import Git
from ndf.domains.run import docs

TESTS = ["test/a.ts", "e2e/login.ts", "e2e/support/helpers.ts", "src/a.test.ts", "src/a.spec.ts", "pkg/test_a.py"]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "始め")
    return tmp_path


def _match(repo: Path, changed: list[str], covers: list[str]) -> docs.Match:
    chapter = repo / "docs/app/detail/one.md"
    chapter.parent.mkdir(parents=True)
    chapter.write_text("---\ncovers: [" + ", ".join(f'"{c}"' for c in covers) + "]\n---\n# one\n")
    for path in changed:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("1\n")
    _git(repo, "add", "-A")
    return docs.match_chapters(Git(cwd=repo), repo, docs.chapters(repo), "HEAD")


def test_変えたのがテストのファイルだけなら_受け持ちの無いファイルは無い(repo: Path) -> None:
    assert _match(repo, TESTS, ["lib/**"]).unowned == []


def test_受け持ちの無いコードのファイルは今までどおり渡る(repo: Path) -> None:
    assert _match(repo, [*TESTS, "src/a.ts"], ["lib/**"]).unowned == ["src/a.ts"]


def test_一部の文書だけを断片へ分けた対象でも_まだ分けていない文書が受け持つ(repo: Path) -> None:
    parts = repo / "docs/app/fragments/detail/two"
    parts.mkdir(parents=True)
    (parts / "00100.md").write_text('---\ncovers: ["src/**"]\n---\n# two\n')
    (repo / "docs/app/detail").mkdir(parents=True)
    (repo / "docs/app/detail/two.md").write_text("# 組み立てた写し\n")
    (repo / "docs/app/detail/one.md").write_text('---\ncovers: ["lib/**"]\n---\n# one\n')
    names = [docs.chapter_name(repo, c) for c in docs.chapters(repo)]
    assert names == ["docs/app/detail/one.md", "docs/app/detail/two.md"]


def test_covers_で受け持つテストのファイルは章に残る(repo: Path) -> None:
    assert _match(repo, ["test/a.ts"], ["test/**"]).owned == {"docs/app/detail/one.md": ["test/a.ts"]}


def test_2_本の章が受け持つファイルと_受け持ちの無いコードを分け_文書の置き場の変更は数えない(repo: Path) -> None:
    # 現状固定（#7110）: 構造を直す前の出力をそのまま期待値にした
    (repo / "docs/web/detail").mkdir(parents=True)
    (repo / "docs/web/detail/two.md").write_text('---\ncovers: ["src/a.ts", "lib/**"]\n---\n# two\n')
    (repo / "docs/web/detail/three.md").write_text("# covers の無い章\n")
    got = _match(repo, ["src/a.ts", "src/b.ts", "lib/c.ts", "tool.ts", "README.md"], ["src/**"])
    one, two = "docs/app/detail/one.md", "docs/web/detail/two.md"
    assert got == docs.Match({one: ["src/a.ts", "src/b.ts"], two: ["lib/c.ts", "src/a.ts"]}, ["tool.ts"], {"src/a.ts": [one, two]})
