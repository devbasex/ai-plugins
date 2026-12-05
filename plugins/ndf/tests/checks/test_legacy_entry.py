"""規則 legacy-entry: 古いエントリポイントの名前が、表の除く箇所の外の範囲に現れることを違反にする（#5214 の受け入れ条件 6）。

範囲・探す正規表現・除く箇所は表 `entry-legacy` の `check` が持つ。テストは今の表をそのまま写した一時のリポジトリで確かめる。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ndf.checks import legacy_entry, model, run
from ndf.checks.model import CheckError, Scope, load_rules

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = PLUGIN_ROOT.parents[1]
TABLE = f"contracts/{legacy_entry.table_file()}"


def _check_table() -> dict:
    return json.loads((PLUGIN_ROOT / TABLE).read_text(encoding="utf-8"))["check"]


def _old_name() -> str:
    """表の行が持つ古い名前の 1 つ（中継の複製）。テストの本文に古い名前を書かない。"""
    rows = json.loads((PLUGIN_ROOT / TABLE).read_text(encoding="utf-8"))["rows"]
    return next(r["name"] for r in rows if r["id"] == "relay-py")


class Repo:
    def __init__(self, tmp: Path) -> None:
        self.repo = tmp / "repo"
        # 範囲（表の `check.paths`）はリポジトリの根からの相対なので、プラグインを今と同じ位置に置く
        self.root = self.repo / PLUGIN_ROOT.relative_to(REPO_ROOT)
        (self.root / TABLE).parent.mkdir(parents=True)
        shutil.copy(PLUGIN_ROOT / TABLE, self.root / TABLE)

    def write(self, rel: str, text: str | bytes) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def plugin(self, rel: str) -> str:
        return f"{self.root.relative_to(self.repo).as_posix()}/{rel}"

    def run(self, only: list[str] | None = None) -> list:
        scope = Scope(self.repo, self.root, "ndf")
        found = run.select(scope, load_rules(), only or [legacy_entry.RULE])
        return [(f.path, f.line) for f in found if f.rule == legacy_entry.RULE]


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def test_clean_repository_has_no_finding(repo):
    repo.write(repo.plugin("src/ndf/a.py"), '"""doc"""\n')
    repo.write("README.md", "ndf relay run で起動する\n")
    assert repo.run() == []


def test_old_name_in_plugin_source_is_a_finding(repo):
    rel = repo.plugin("src/ndf/a.py")
    repo.write(rel, f'"""doc"""\n\nPATH = "{_old_name()}"\n')
    assert repo.run() == [(rel, 3)]


def test_each_pattern_is_a_finding(repo):
    rel = repo.plugin("skills/x/SKILL.md")
    words = ["relay" + ".root", "relay" + ".version", "ndf-relay" + " run", "bin/" + "ndf-relay"]
    repo.write(rel, "".join(f"{w}\n" for w in words))
    assert repo.run() == [(rel, n) for n in range(1, len(words) + 1)]


def test_table_itself_is_allowed(repo):
    assert _check_table()["allowed_paths"] == [repo.plugin(TABLE)]
    assert repo.run() == []


def test_file_outside_the_paths_is_not_read(repo, monkeypatch):
    """範囲の外のファイルは、本文を読まない（読めば落ちる）。構文の確かめで読むことも含む。"""
    outside = {
        repo.write(repo.plugin("tests/test_a.py"), f"X = '{_old_name()}'\n"),
        repo.write("docs/a.md", f"{_old_name()}\n"),
    }

    def guard(read):
        def wrapped(self, *args, **kwargs):
            assert self not in outside, f"範囲の外を読んだ: {self}"
            return read(self, *args, **kwargs)

        return wrapped

    monkeypatch.setattr(Path, "read_text", guard(Path.read_text))
    monkeypatch.setattr(Path, "read_bytes", guard(Path.read_bytes))
    assert repo.run() == []


def test_file_the_collector_skips_is_read(repo):
    rel = repo.plugin("skills/release/assets/slides/.npmrc")
    repo.write(rel, f"a=1\n{_old_name()}\n")
    assert repo.run() == [(rel, 2)]


def test_readme_and_claude_skills_are_read(repo):
    repo.write("README.md", f"# t\n{_old_name()}\n")
    repo.write(".claude/skills/s/SKILL.md", f"{_old_name()}\n")
    assert repo.run() == [(".claude/skills/s/SKILL.md", 1), ("README.md", 2)]


def test_binary_and_non_utf8_files_are_read(repo):
    bin_rel = repo.plugin("skills/x/blob.bin")
    raw_rel = repo.plugin("hooks/raw")
    repo.write(bin_rel, b"\x00\x01\n\xff" + _old_name().encode() + b"\x00")
    repo.write(raw_rel, b"\xff\xfe\n\n" + _old_name().encode() + b"\n")
    assert sorted(repo.run()) == sorted([(bin_rel, 2), (raw_rel, 3)])


def test_symlinks_are_not_followed(repo, tmp_path):
    inside = repo.write("docs/old.md", f"{_old_name()}\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "old.md").write_text(f"{_old_name()}\n", encoding="utf-8")
    (repo.repo / repo.plugin("skills/x")).mkdir(parents=True)
    (repo.repo / repo.plugin("skills/x/in.md")).symlink_to(inside)
    (repo.repo / repo.plugin("skills/x/out.md")).symlink_to(outside / "old.md")
    (repo.repo / repo.plugin("skills/x/dir")).symlink_to(outside, target_is_directory=True)
    (repo.repo / ".claude/skills").mkdir(parents=True)
    (repo.repo / ".claude/skills/linked").symlink_to(outside, target_is_directory=True)
    (repo.repo / ".claude/skills/in.md").symlink_to(inside)
    assert repo.run() == []


def test_skip_dirs_are_not_read(repo):
    repo.write(repo.plugin("src/.venv/lib/a.py"), f"X = '{_old_name()}'\n")
    repo.write(repo.plugin("skills/x/__pycache__/a.txt"), f"{_old_name()}\n")
    repo.write(".claude/skills/s/.ruff_cache/a.txt", f"{_old_name()}\n")
    assert repo.run() == []


def test_unreadable_table_stops_the_check(repo):
    (repo.root / TABLE).write_text("{", encoding="utf-8")
    scope = Scope(repo.repo, repo.root, "ndf")
    with pytest.raises(CheckError):
        legacy_entry.check(scope, load_rules())


def test_plugin_without_the_table_has_no_finding(repo):
    (repo.root / TABLE).unlink()
    repo.write(repo.plugin("src/ndf/a.py"), f"X = '{_old_name()}'\n")
    assert repo.run() == []


def test_table_without_check_stops_the_check(repo):
    data = json.loads((repo.root / TABLE).read_text(encoding="utf-8"))
    del data["check"]
    (repo.root / TABLE).write_text(json.dumps(data), encoding="utf-8")
    scope = Scope(repo.repo, repo.root, "ndf")
    with pytest.raises(CheckError):
        legacy_entry.check(scope, load_rules())


def test_collect_uses_the_given_walk(repo, monkeypatch):
    repo.write(repo.plugin("src/ndf/a.py"), '"""doc"""\n')
    repo.write(repo.plugin("skills/x/.npmrc"), "a=1\n")
    plain = run.collect(repo.root, repo.repo)
    walked = sorted(model.walk(repo.root))

    def no_walk(top):
        raise AssertionError("walk を呼んだ")

    monkeypatch.setattr(run, "walk", no_walk)
    given = run.collect(repo.root, repo.repo, walked)
    assert [s.path for s in given] == [s.path for s in plain]


@pytest.mark.parametrize(("only", "calls"), [([legacy_entry.RULE], 1), (["toolchain"], 0), (["review-items"], 0)])
def test_select_walks_the_plugin_at_most_once(repo, monkeypatch, only, calls):
    counted = []
    real = run.walk

    def walk(top):
        counted.append(top)
        return real(top)

    monkeypatch.setattr(run, "walk", walk)
    scope = Scope(repo.repo, repo.root, "ndf")
    try:
        run.select(scope, load_rules(), only)
    except CheckError:
        pass  # 設定や表の無い一時のリポジトリでは、表だけを読む規則が止まってよい（数えるのはたどった回数）
    assert len(counted) == calls


def _outside_table(tmp_path: Path) -> Path:
    """プラグインの外に置いた、今の表の写し（読めば検査が進んでしまう）。"""
    outside = tmp_path / "outside" / "domains"
    outside.mkdir(parents=True)
    shutil.copy(PLUGIN_ROOT / TABLE, outside / Path(TABLE).name)
    return outside


def _guard_reads(monkeypatch, forbidden: Path) -> None:
    def guard(read):
        def wrapped(self, *args, **kwargs):
            assert not self.resolve().is_relative_to(forbidden.resolve()), f"プラグインの外を読んだ: {self}"
            return read(self, *args, **kwargs)

        return wrapped

    monkeypatch.setattr(Path, "read_text", guard(Path.read_text))
    monkeypatch.setattr(Path, "read_bytes", guard(Path.read_bytes))


def test_table_link_to_outside_stops_before_reading(repo, tmp_path, monkeypatch):
    outside = _outside_table(tmp_path)
    (repo.root / TABLE).unlink()
    (repo.root / TABLE).symlink_to(outside / Path(TABLE).name)
    _guard_reads(monkeypatch, outside)
    with pytest.raises(CheckError):
        repo.run()


def test_table_parent_link_to_outside_stops_before_reading(repo, tmp_path, monkeypatch):
    outside = _outside_table(tmp_path)
    shutil.rmtree((repo.root / TABLE).parent)
    (repo.root / TABLE).parent.symlink_to(outside, target_is_directory=True)
    _guard_reads(monkeypatch, outside)
    with pytest.raises(CheckError):
        repo.run()


def test_table_link_inside_the_plugin_stops_the_check(repo):
    real = repo.root / "contracts" / "copy.json"
    shutil.move(repo.root / TABLE, real)
    (repo.root / TABLE).symlink_to(real)
    with pytest.raises(CheckError):
        repo.run()


def test_only_legacy_entry_counts_the_files_it_read(repo):
    repo.write(repo.plugin("src/ndf/a.py"), '"""doc"""\n')
    repo.write(repo.plugin("tests/test_a.py"), '"""doc"""\n')
    repo.write(repo.plugin("skills/x/.npmrc"), "a=1\n")
    repo.write("README.md", "# t\n")
    repo.write(".claude/skills/s/SKILL.md", "s\n")
    repo.write("docs/a.md", "d\n")
    scope = Scope(repo.repo, repo.root, "ndf")
    only = [legacy_entry.RULE]
    assert run.select(scope, load_rules(), only) == []
    # 範囲の中の src/ndf/a.py・skills/x/.npmrc・README.md・.claude/skills/s/SKILL.md（表は除く箇所なので読まない）
    assert run.files_counted(scope, only) == 4
