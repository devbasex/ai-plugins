"""起動の引数とレビューの設定（`drive.py` から分けた。#4076）。

起動の引数（`RunConfig`）・実行者の `.ndf/review.json`（`ReviewSettings`）・状態の保存先を、同期と担当の起動の前に確かめる。
始められないことを表す `DriveStopped` もここに置く（`drive` がここを読むので、ここから `drive` を読むと import の輪になる）。
"""

from __future__ import annotations

import errno
import json
import os
import stat
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.adapters import git
from ndf.contracts import facts, limits, worker_paths
from ndf.core.converge import participants
from ndf.domains.crossreview import criteria_decide, scope_decide
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.records import mvv

# ラウンドの上限の既定の方針（contracts/limits/）。実装の PR と、設計の PR で分ける（#3780）
MAX_ROUNDS = "cross-review.max-rounds"
DESIGN_MAX_ROUNDS = "cross-review.max-rounds.design"
# `.ndf/review.json` が秒と費用の上限を書かないときの既定の方針（#2468）。ラウンド数には置かない
MAX_SECONDS = "cross-review.max-seconds"
MAX_USD = "cross-review.max-usd"


def default_max_rounds(every_section: bool) -> int:
    """`--max-rounds` を省いたときの上限（`every_section` なら設計の PR の値）。"""
    return int(limits.value(DESIGN_MAX_ROUNDS if every_section else MAX_ROUNDS, "count"))


class DriveStopped(Exception):
    """駆動を始められない（同期の衝突・修正の記録の欠け）。`kind` は停止理由の表の種類。"""

    def __init__(self, kind: str, detail: str):
        self.kind = kind
        super().__init__(detail)


@dataclass(frozen=True)
class RunConfig:
    """1 回の起動の引数。`purpose` は PR の目的（設計のプランのテンプレートの purpose ならセクションを必ず詳細レビューへ通す）。
    `base_commit` は起動の始めに `base` が指していたコミット（#4090。MVV を読むコミットとは違うことがある）。差分と
    前回の結果を再利用できるかはこれで決め、
    名前の `base` は取得と表示にだけ使う。`reviewers` は起動の前に決めた席（`participants.review_seats`。書き換えない）、
    `may_fill` は席を埋めてよいか（名指しが 1 者なら偽）、`prefilled` は `allowed` のために起動の前に埋めた席（#3955）。
    `unit` はレビューの単位の指示の中身（単位の経路でなければ空。#4369）。`check_pr` は読んだ PR の確認を呼び手が求めるか
    （`--reviewed-pr-out`。真なら同じ PR を読んだラウンドだけを差分の起点と収束の再利用に使う。#4369）。"""

    worktree: Path
    branch: str
    base: str
    pr: int
    state_dir: Path
    every_section: bool
    reviewers: tuple[str, ...]
    max_rounds: int = field(default_factory=lambda: default_max_rounds(False))
    handed: tuple[fin.Handed, ...] = ()
    fixer: str = participants.FIXER
    # 実行者のメインディレクトリと、そこから同期の前に読んだレビューの設定（認可と同じ解決を使う。PR 3944 の r4-1・r4-4）
    main: Optional[Path] = None
    settings: ReviewSettings = field(default_factory=lambda: ReviewSettings())
    base_commit: Optional[str] = None
    may_fill: bool = True
    prefilled: tuple[scope_decide.Filled, ...] = ()
    unit: str = ""
    check_pr: bool = False


def settings_path(root: Path, file_id: str) -> Path:
    """設定のファイル（表 ndf-files の行）のパス（`root` の下）。"""
    where = facts.value("ndf-files", file_id, "location")
    return root / facts.value("locations", where, "path") / facts.value("ndf-files", file_id, "path")


class ReviewSettings(NamedTuple):
    """実行者のメインディレクトリの `.ndf/review.json`（同期の前に読む。PR 3944 の r4-1）。`focus` は重点（基準 3。#3941）、
    `raw` はファイルのバイト列（無ければ None。PR の head の同じパスと比べる）。`fixer_sessions` は修正担当の会話を
    保存して続けるか（#4013。既定は偽）。`limits` は費用と時間の上限で、`read_settings` が秒と費用の既定を入れて返す（#2468）。"""

    focus: tuple[str, ...] = ()
    raw: Optional[bytes] = None
    fixer_sessions: bool = False
    limits: criteria_decide.ProjectLimits = criteria_decide.ProjectLimits()


def _with_defaults(declared: criteria_decide.ProjectLimits) -> criteria_decide.ProjectLimits:
    """書かれた上限に、書かれていない秒と費用の既定を足す（#2468）。"""
    seconds = limits.value(MAX_SECONDS, "seconds") if declared.seconds is None else declared.seconds
    usd = limits.value(MAX_USD, "count") if declared.usd is None else declared.usd
    return declared._replace(seconds=seconds, usd=usd)


def _inside(path: Path, tree: Path) -> bool:
    """`path` が `tree` そのものか、その下にあるか（どちらもたどった先の実体のパスで渡す）。"""
    return path == tree or tree in path.parents


def _root(path: Path) -> Path:
    """絶対パス `path` の起点。先頭の `//` は Linux では `/` と同じなのに `Path` が別の起点として扱うので、`/` にそろえる。"""
    return Path("/" if path.anchor == "//" else path.anchor)


# 経路の途中のディレクトリを開くフラグ。パスの解決と同じく、読み取りの権限が無く検索の権限だけのディレクトリも通る
_PASS_DIR = getattr(os, "O_PATH", getattr(os, "O_SEARCH", os.O_RDONLY)) | os.O_DIRECTORY | os.O_NOFOLLOW


def _link_target(name: str, parent: int) -> Optional[Path]:
    """ディレクトリの記述子 `parent` の下の `name` がシンボリックリンクならリンク先、ほかは None。"""
    if not stat.S_ISLNK(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode):
        return None
    return Path(os.readlink(name, dir_fd=parent))


def _read_regular(name: str, parent: int) -> bytes:
    """ディレクトリの記述子 `parent` の下の `name` をリンクを追わずに開き、通常のファイルならその記述子から読む。"""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "通常のファイルでない", name)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            return stream.read()
    finally:
        os.close(fd)


def _restart(dirs: list[tuple[int, Path]], path: Path) -> None:
    """開いた記述子をすべて閉じ、絶対パス `path` の起点だけを積む。OS と同じく起点から解き直す
    （手前の記述子を残すと、起点の `..` でリンク元へ戻る）。"""
    while dirs:
        os.close(dirs.pop()[0])
    dirs.append((os.open(_root(path), _PASS_DIR), _root(path)))


def _read_resolved(path: Path) -> tuple[bytes, tuple[Path, ...]]:
    """`path` をリンクを 1 つずつたどって開き、中身と、途中で引いた名前（リンクを含み、最後が読んだ実体）を返す。

    解決した後の実体だけを見ると、worktree の中のリンクを経由して外のファイルに着く経路を見落とす。名前は開いている
    ディレクトリの記述子からリンクを追わずに引き、そこで開いた記述子から読むので、返す経路と中身は食い違わない
    （確かめた後にパスから開き直さない。#2468）。"""
    absolute = path.absolute()
    rest = list(absolute.parts[1:])
    looked: list[Path] = []
    links = 0
    dirs: list[tuple[int, Path]] = []
    try:
        _restart(dirs, absolute)
        while rest:
            part = rest.pop(0)
            if part == ".." and len(dirs) > 1:
                os.close(dirs.pop()[0])
            if part == "..":
                continue
            parent, current = dirs[-1]
            entry = current / part
            looked.append(entry)
            target = _link_target(part, parent)
            if target is None and rest:
                dirs.append((os.open(part, _PASS_DIR, dir_fd=parent), entry))
                continue
            if target is None:
                return _read_regular(part, parent), tuple(looked)
            links += 1
            if links > worker_paths.MAX_LINKS:  # 解決の途中で輪になったリンクで回り続けない
                raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), str(path))
            if target.is_absolute():
                _restart(dirs, target)
            rest[:0] = target.parts[1:] if target.is_absolute() else target.parts
        raise OSError(errno.EISDIR, os.strerror(errno.EISDIR), str(path))
    finally:
        for fd, _ in dirs:
            os.close(fd)


def read_settings(main: Path, worktree: Path) -> ReviewSettings:
    """`main` の下の `.ndf/review.json`。無ければ秒と費用の上限の既定だけを持つ。読めない・形が違えば `ReviewDeclInvalid`。

    `fixer_sessions` が真の設定と `limits` キーのある設定は、リンクの解決の経路（途中のリンクと実体）がレビューする
    `worktree` を通らないときだけ受ける（PR が書き換えられる場所の値や、そこのリンクが選んだファイルの値で会話の保存を
    有効にせず、上限も変えない。#4013・#2468）。中身は検査する経路をたどって開いた記述子から読み、
    たどる間に名前がリンクに置き換わった設定は拒む。"""
    path = settings_path(main, "review")  # 表 ndf-files の行
    try:
        present = participants.setting_present(path)
    except participants.SettingUnreadable as exc:
        raise criteria_decide.ReviewDeclInvalid(str(exc)) from exc
    if not present:
        return ReviewSettings(limits=_with_defaults(criteria_decide.ProjectLimits()))
    try:
        raw, looked = _read_resolved(path)
        parsed = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise criteria_decide.ReviewDeclInvalid(f"{path} を読めない: {exc}") from exc
    focus = criteria_decide.focus_of(parsed, str(path))
    saved = criteria_decide.fixer_sessions_of(parsed, str(path))
    declared = criteria_decide.project_limits_of(parsed, str(path))
    tree = Path(os.path.realpath(worktree))
    guarded = [key for key, used in ((criteria_decide.FIXER_SESSIONS, saved), ("limits", "limits" in parsed)) if used]
    if guarded and any(_inside(entry, tree) for entry in looked):
        raise criteria_decide.ReviewDeclInvalid(
            f"{path}（実体 {looked[-1]}）のリンクの解決の経路がレビューする worktree {tree} を通る。PR が書き換えられる経路の "
            f"{'・'.join(guarded)} は使わないので、メインディレクトリに通常のファイルとして置く"
        )
    return ReviewSettings(focus, raw, saved, _with_defaults(declared))


# PR の head のレビューの設定が実行者の設定と違うときの注意（PR 3944 の r3-1）
FOCUS_DIFFERS = (
    "PR の head の {pr_path}（ファイルの種類か中身）が実行者の {trusted} と違う。重点は実行者の設定を使い、PR での設定の変更は"
    "指示として使わずレビューの対象として扱う"
)


def proposed_differs(g: git.Git, head: str, raw: Optional[bytes]) -> bool:
    """PR の head（`head`。未送信のコミットを載せ直す前に取得した SHA。載せ直した後の HEAD は手元の変更が PR の設定を
    隠す。PR 3944 の r5-4）のツリーの `.ndf/review.json` が実行者の設定（`raw`）と違うか。作業場所のファイルを
    開かずにツリーの種別と blob の ID で比べる（シンボリックリンクをたどらず、中身を設定として解釈しない。PR 3944 の r4-2）。"""
    rel = settings_path(Path(), "review").as_posix()
    entry = g.run("ls-tree", "--full-tree", "-z", head, "--", rel).rstrip("\0")
    if not entry:
        return raw is not None
    mode, kind, oid = entry.split("\t", 1)[0].split()
    if raw is None or kind != "blob" or mode not in git.REGULAR_MODES:
        return True
    return oid != mvv.blob_id(raw, len(oid))


def outside_checkout(cfg: RunConfig) -> RunConfig:
    """状態の保存先（リンクをたどった先）が PR の worktree の外にあるかを、同期と保存先を作る前・状態を最初に読む前に確かめ、
    保存先をたどった先の実体のパスへ置き換えた設定を返す。中にあれば `precondition` で止める（PR 3944 の r7-1）。中にあると、
    同期が PR から持ち込んだ状態ファイル（`current_pr` は投稿先になる）を実行者の状態として読み、PR が置いたシンボリック
    リンクを通してラウンドの出力がリンク先を上書きする。以降は確かめた実体のパスだけを使う（元のパスが worktree の中の
    リンクを通ると、同期でリンクが置き換わった後に別の場所を読み書きする。PR 3944 の r8-1）。"""
    state = Path(os.path.realpath(cfg.state_dir))
    tree = Path(os.path.realpath(cfg.worktree))
    if _inside(state, tree):
        raise DriveStopped(
            "precondition",
            f"状態の保存先 {cfg.state_dir} がレビューする worktree {cfg.worktree} の中にある。PR のチェックアウトが書き換えられる"
            "場所の状態を読み書きしないので、worktree の外の保存先を --state-dir に渡す",
        )
    return replace(cfg, state_dir=state)
