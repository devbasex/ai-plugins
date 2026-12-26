"""`ndf supervisor` の外の口（`world.World`）のうち、衝突しやすい文書の切り替え（`doc_split`。#6837）の口。`World` が継ぐ。

ベースブランチの先頭と履歴を git で読み、どの文書を断片へ切り替えるかを AI を使わずに決める（`split_look`）。

- 選ぶ: 直近の期間に多くの PR が変えたか、`ndf run` が多くの Issue で衝突した `.md` の文書と用語集の元データ（基準は `queue.doc-split`）
- 外す: リポジトリの設定（`workflow.split_docs`）・断片に分けない文書の一覧（表 `whole-docs`）・コマンドで作り直すファイル・断片の保存先の無い文書・
  分けて組み立て直すと元と違う文書
- 済んでいる: 断片を持つ文書・語の断片を持つ用語集・追跡していない文書（先頭のコミットに無いので数えない）
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import git_untracked
from ndf.adapters.git import Git
from ndf.contracts import facts, limits
from ndf.core import branch_strategy, json_pointer, upgrades
from ndf.domains.queue import authors, debt_run, upgrade_look
from ndf.domains.queue.scope import is_issue
from ndf.domains.records import doc_parts, glossary
from ndf.domains.records import doc_parts_decide as dp
from ndf.domains.records import glossary_decide as gd
from ndf.domains.release.record_decide import glob_matches
from ndf.domains.run import destination, record, regenerate
from ndf.domains.run.issues import GitHubIssues

# 衝突しやすい文書を選ぶ基準の方針・断片に分けない文書の表
POLICY = "queue.doc-split"
DAY = 24 * 3600
WHOLE = "whole-docs"
# 行わない選び方の設定の位置と、その形
SETTING = "/workflow/split_docs"
SETTING_SCHEMA = contracts.schema_path("ndf-settings/project") + "#/$defs/SplitDocs"
# この切り替えに当たる対応の項目（#6855）
UPGRADE = "split-docs"
# 切り替えの Issue の題の先頭（開いている Issue を見分ける）
TITLE_HEAD = "衝突しやすい文書を断片に分ける: "
# 切り替え方
SPLIT, TERMS, ASSEMBLE = "断片へ分ける", "語の断片の保存先を決める", "まとめの文書の置き方に合わせる"


class SplitTarget(NamedTuple):
    """切り替える文書。`pulls` は変えた PR の数、`conflicts` は `ndf run` が衝突した Issue の数、`how` は切り替え方。"""

    path: str
    pulls: int
    conflicts: int
    how: str


class SplitLook(NamedTuple):
    """1 回見た結果。`off` は設定か対応の記録で行わないと決めてあるか、`targets` は切り替える文書（変えた PR の多い順）、`passed` は衝突しやすいが切り替えない文書と理由。
    `keep` は変えないまとめの文書の置き方（まだ選んでいなければ None）、`releases` は版上げの PR で文書を組み立てられるか（ブランチ戦略に `release` がある）。"""

    base: str
    off: bool
    targets: list[SplitTarget]
    passed: list[tuple[str, str]]
    keep: Optional[str]
    releases: bool


class _Tree(NamedTuple):
    """ベースブランチの先頭 `head` の、判定に使う値。"""

    git: Git
    head: str
    paths: frozenset[str]
    exclude: list[str]  # 設定で外す文書のパターン
    made: list[str]  # コマンドで作り直すファイルのパターン（`workflow.regenerate`）
    mode: str  # まとめの文書の置き方
    words: Optional[gd.Layout]  # 用語集の保存先（使っていなければ None）


def pull_counts(git: Git, head: str, seconds: float) -> Counter[str]:
    """直近 `seconds` 秒に `head` へ入った PR（最初の親をたどったコミット）のうち、ファイルごとの変えた PR の数。"""
    since = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat(timespec="seconds")
    log = git.run("-c", "core.quotepath=off", "log", "--first-parent", "-m", f"--since={since}", "--format=%x01", "--name-only", head)
    return Counter(path for commit in log.split("\x01") for path in {line for line in commit.splitlines() if line})


def conflict_counts(records: Mapping[int, Mapping[str, Any]], seconds: float) -> Counter[str]:
    """`ndf run` の記録（番号 → 記録）の、直近 `seconds` 秒にファイルごとに AI が解いた衝突のあった Issue の数。"""
    since = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    out: Counter[str] = Counter()
    for data in records.values():
        rows = data["conflicted"] if "conflicted" in data else []  # 前のバージョンの記録は衝突したファイルを持たない
        out.update({f for row in rows if datetime.fromisoformat(row["at"]) >= since for f in row["files"]})
    return out


def _glossary_kind(tree: _Tree, path: str) -> Optional[str]:
    """`path` が用語集のファイルなら切り替え方（済んでいれば空）。用語集のファイルでなければ None。"""
    if tree.words is None:
        return None
    if path == tree.words.source:
        return "" if tree.words.terms_dir else TERMS
    if path == tree.words.document or Path(path).parent.as_posix() == tree.words.document_dir:
        return "" if tree.mode == doc_parts.RELEASE else ASSEMBLE
    return None


def _split_way(tree: _Tree, path: str) -> tuple[str, str]:
    """文書 `path` の（切り替え方, 切り替えない理由）。どちらか一方が空。"""
    if any(glob_matches(p, path) for p in tree.exclude):
        return "", f"設定の {SETTING.lstrip('/').replace('/', '.')} で外してある"
    if any(glob_matches(p, path) for p in tree.made):
        return "", "マージで衝突しても、設定の workflow.regenerate のコマンドで作り直す"
    kind = _glossary_kind(tree, path)
    if kind is not None:
        return kind, "" if kind else "切り替えが済んでいる"
    row = next((r for r in facts.rows(WHOLE) if glob_matches(r["pattern"], path)), None)
    if row is not None:
        return "", row["reason"]
    try:
        folder = doc_parts.fragments_of(Path(), path).as_posix()
    except dp.PartsError as exc:  # noqa: NDF401 断片の保存先は docs/<対象>/ の下の文書だけにある
        return "", str(exc)
    if any(p.startswith(f"{folder}/") for p in tree.paths):
        return "", "切り替えが済んでいる"
    gap = dp.roundtrip_gap(tree.git.run_bytes("show", f"{tree.head}:{path}").decode("utf-8"))
    return (SPLIT, "") if gap is None else ("", gap)


def _glossary_at(git: Git, head: str, paths: frozenset[str]) -> Optional[gd.Layout]:
    where = glossary.settings_file(Path()).as_posix()
    return glossary.layout_from_settings(json.loads(git.run("show", f"{head}:{where}"))) if where in paths else None


def _tree_at(git: Git, head: str, project: Any, exclude: list[str]) -> _Tree:
    """`head` のコミットと、その設定 `project` から、判定に使う値を読む。"""
    paths = frozenset(git_untracked.tracked_files(git, head))
    made = [p for row in json_pointer.value_of(project, regenerate.REGENERATE, []) for p in row["paths"]]
    mode = json_pointer.value_of(project, doc_parts.SETTING)
    return _Tree(git, head, paths, exclude, made, mode or doc_parts.UNTRACKED, _glossary_at(git, head, paths))


def _hot_docs(tree: _Tree, pulls: Counter[str], conflicts: Counter[str]) -> list[str]:
    """基準（`queue.doc-split`）より多くの PR が変えたか、多くの Issue で衝突した文書と用語集の元データ。変えた PR の多い順。"""
    often, clashed = limits.value(POLICY, "pulls"), limits.value(POLICY, "conflicts")
    source = None if tree.words is None else tree.words.source
    hot = [p for p in tree.paths if (p.endswith(".md") or p == source) and (pulls[p] >= often or conflicts[p] >= clashed)]
    return sorted(hot, key=lambda p: (-pulls[p], -conflicts[p], p))


def _has_parts(path: str) -> bool:
    """`path` が断片の保存先（`docs/<対象>/fragments/`）のファイルか。"""
    return path.startswith(f"{doc_parts.ROOT}/") and path.split("/")[2:3] == [doc_parts.PARTS]


def look_docs(main: Path, base: str, head: str, records: Mapping[int, Mapping[str, Any]]) -> SplitLook:
    """ベースブランチ `base` の先頭 `head` で、断片へ切り替える文書を選ぶ。`records` は `ndf run` の記録。設定の形が違えば `ContractError`。"""
    project = destination.project_at(main, head)
    setting = json_pointer.value_of(project, SETTING, {})
    contracts.require_schema(setting, SETTING_SCHEMA, contracts.ContractError, SETTING)
    if upgrade_look.is_declined(main, head, UPGRADE) or ("enabled" in setting and not setting["enabled"]):
        return SplitLook(base, True, [], [], None, False)
    git, seconds = Git(main), limits.seconds(POLICY)
    tree = _tree_at(git, head, project, setting["exclude"] if "exclude" in setting else [])
    pulls, conflicts = pull_counts(git, head, seconds), conflict_counts(records, seconds)
    found = [(p, *_split_way(tree, p)) for p in _hot_docs(tree, pulls, conflicts)]
    chosen = json_pointer.value_of(project, doc_parts.SETTING) is not None or any(map(_has_parts, tree.paths))
    return SplitLook(
        base,
        False,
        [SplitTarget(p, pulls[p], conflicts[p], how) for p, how, _why in found if how],
        [(p, why) for p, how, why in found if not how],
        tree.mode if chosen else None,
        "release" in json_pointer.value_of(project, f"/{branch_strategy.SECTION}", {}),
    )


class DocSplitOps:
    """衝突しやすい文書の切り替えと、新しいバージョンへの対応（`upgrade_issue`）の外の口。"""

    def split_look(self: Any, main: str) -> SplitLook:
        """ベースブランチを取得し直して、断片へ切り替える文書を選ぶ（`look_docs`）。"""
        base = debt_run.patrol_base(Path(main))
        return look_docs(Path(main), base.branch, base.head, record.read_all(self._run_folder(main)))

    def upgrades_left(self: Any, main: str) -> list[upgrades.Item]:
        """ベースブランチを取得し直して、NDF の新しいバージョンへの対応で残る項目を選ぶ（#6855）。"""
        return upgrade_look.left_at(Path(main), debt_run.patrol_base(Path(main)).head)

    def titled_all(self: Any, main: str, head: str) -> dict[int, str]:
        """題が `head` で始まる開いている Issue の番号 → 題（ほかのマシンが作ったものも含む）。作成者で絞るリポジトリでは、外の人の Issue を数えない。"""
        issues = self._issues(main)
        usable = authors.reusable(issues.trust_source(), self.limits(main))
        rows = (r for r in self._open_rows(main, issues) if is_issue(r) and str(r["title"]).startswith(head))
        return {int(r["number"]): str(r["title"]) for r in rows if usable(dict(r))}

    def titled_open(self, main: str, head: str) -> Optional[int]:
        """題が `head` で始まる開いている Issue の番号（`titled_all` の最初の 1 件）。無ければ None。"""
        return next(iter(self.titled_all(main, head)), None)

    def open_pull_count(self: Any, main: str) -> int:
        """開いている PR の数。Issue の管理先が GitHub でなくても、PR は GitHub で数える。"""
        return sum(not is_issue(r) for r in GitHubIssues.of(self._hub(main)).open_rows())
