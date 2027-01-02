"""検査のテストの共通の前提: 一時の git リポジトリの中に、見る対象のプラグインを作る。"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

import git_sandbox
import pytest

from ndf.checks import child_deps, ratchet, run, spec_docs, spec_model
from ndf.checks.model import Finding, Scope, load_rules, walk
from ndf.checks.spec_model import SpecModel
from ndf.testing import slots

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
# 仮のディレクトリ名とプラグイン名。I1 が `identity.FINAL_NAME`（`ndf`）と別に `plugin.json` の `name` と
# ディレクトリ名も当てることを確かめるため、どちらも `ndf` と違う名前にする（docs/ndf/detail/settings.md の「決めたことと理由」）
DIR = "ndf-dev"
NAME = "ndfdev"
# 規約の規則のテストが見るディレクトリ（書き換えるテストは一時の保存先へ写し、読むだけのテストは実物を読む）
COPIED = ("contracts", "docs", "bin", "skills", "agents", "manifests")


@pytest.fixture(autouse=True)
def _in_a_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    """`ndf check` を、`ndf test-slot run` の中で流したのと同じにする（本物の順番に並ばない）。並ぶ振る舞いは `test_run_slot.py` が見る。"""
    monkeypatch.setenv(slots.HELD_ENV, "slot-0")


@dataclass
class Plugin:
    repo: Path
    root: Path

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def scope(self) -> Scope:
        scope = Scope(self.repo, self.root, NAME)
        scope.sources = run.collect(self.root, self.repo)
        return scope

    def commit(self, message: str = "c") -> str:
        git_sandbox.sh(self.repo, "add", "-A", strip=True)
        git_sandbox.sh(self.repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", message, strip=True)
        return git_sandbox.sh(self.repo, "rev-parse", "HEAD", strip=True)


@pytest.fixture
def plugin(tmp_path: Path) -> Plugin:
    repo = tmp_path / "repo"
    root = repo / "plugins" / DIR
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": NAME, "version": "0"}))
    shutil.copy(PLUGIN_ROOT / "pyproject.toml", root / "pyproject.toml")
    (root / "src" / "ndf").mkdir(parents=True)
    (root / "src" / "ndf" / "__init__.py").write_text('"""p"""\n')
    # 規則 child-deps の子の表。1 つの子が `ndf` の全体を持つ（ほかの規則のテストにオーナーの指摘を出さない）
    child = {"packages": ["ndf"], "needs": [], "order": 1, "lane": "l", "closed": False}
    (root / child_deps.CHILDREN_REL).parent.mkdir(parents=True)
    (root / child_deps.CHILDREN_REL).write_text(json.dumps({"children": {"X": child}, "tables": {}}))
    # ラチェットの基準。合成のプラグインは重複を持たない
    row = {"max": 0, "measured": "2026-01-01", "commit": "c0"}
    (root / ratchet.RATCHET_REL).write_text(json.dumps({"version": ratchet.RATCHET_VERSION, "rules": dict.fromkeys(run.RATCHETED, row)}))
    git_sandbox.sh(repo, "init", "-q", strip=True)
    return Plugin(repo, root)


@pytest.fixture
def rules() -> dict:
    return load_rules()


def _where(found: list[Finding]) -> list[tuple[str, int]]:
    return [(f.path.rsplit("/", 1)[-1], f.line) for f in found]


@pytest.fixture
def where():
    """指摘を（ファイル名, 行）の組に縮める関数（`where(found)`）。"""
    return _where


class Copy:
    """プラグインの規約の入力と生成物を写したリポジトリ。ファイルを書き換えて検査するテストだけが使う。"""

    def __init__(self, tmp: Path) -> None:
        self.repo = tmp / "repo"
        self.root = self.repo / "plugins" / "p"
        for name in COPIED:
            shutil.copytree(PLUGIN_ROOT / name, self.root / name, ignore=shutil.ignore_patterns("__pycache__"))

    def path(self, rel: str) -> Path:
        return self.root / rel

    def edit_json(self, rel: str, change) -> None:
        path = self.path(rel)
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def write(self, rel: str, text: str) -> None:
        path = self.path(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def findings(self, write_spec: bool = False):
        scope = Scope(self.repo, self.root, "p")
        scope.sources = run.collect(self.root, self.repo)
        return spec_docs.check(scope, load_rules(), write_spec)


@pytest.fixture
def copy(tmp_path: Path) -> Copy:
    return Copy(tmp_path)


@pytest.fixture
def real_scope() -> Scope:
    """実物のプラグインの、規約の入力と生成物だけを見る範囲（読むだけのテストが使う）。

    リポジトリの根を `plugins/` にするのは、このリポジトリの `.ndf` の設定を検査に含めないため。
    """
    scope = Scope(PLUGIN_ROOT.parent, PLUGIN_ROOT, "p")
    scope.sources = run.collect(PLUGIN_ROOT, scope.repo_root, [p for name in COPIED for p in walk(PLUGIN_ROOT / name)])
    return scope


@pytest.fixture(scope="module")
def real_model() -> Iterator[SpecModel]:
    """実物の規約のモデル。ファイルごとに 1 回だけ組んで共有するので、テストは書き換えず `dataclasses.replace` で差し替える。

    表の行は読み手のキャッシュと同じ辞書で、組み直しても書き換えが残る。組んだ直後の写しと比べて、書き換えたテストを見つける。
    """
    model = spec_model.load(PLUGIN_ROOT)
    built = deepcopy(model)
    yield model
    assert model == built, "テストが共有のモデル（real_model）を書き換えた"
