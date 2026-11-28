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
from ndf.contracts import facts, limits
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
    保存して続けるか（#4013。既定は偽）。`limits` は費用と時間の上限で、`read_settings` が秒と費用の既定を入れて返す（#2468）。
    `limits_linked` は、`.ndf` か `review.json` がシンボリックリンクだったので `limits` を読まなかったか（`review.json` が
    無くても `.ndf` がリンクなら真。上限に当たったときに
    だけ、通常のファイルへ置き直す案内を添えるため。#2468）。"""

    focus: tuple[str, ...] = ()
    raw: Optional[bytes] = None
    fixer_sessions: bool = False
    limits: criteria_decide.ProjectLimits = criteria_decide.ProjectLimits()
    limits_linked: bool = False


def _with_defaults(declared: criteria_decide.ProjectLimits) -> criteria_decide.ProjectLimits:
    """書かれた上限に、書かれていない秒と費用の既定を足す（#2468）。"""
    seconds = limits.value(MAX_SECONDS, "seconds") if declared.seconds is None else declared.seconds
    usd = limits.value(MAX_USD, "count") if declared.usd is None else declared.usd
    return declared._replace(seconds=seconds, usd=usd)


def _inside(path: Path, tree: Path) -> bool:
    """`path` が `tree` そのものか、その下にあるか（どちらもたどった先の実体のパスで渡す）。"""
    return path == tree or tree in path.parents


# リンクをたどって読んでいる間に通常のファイルへ切り替わったとき、判定からやり直す回数の上限（超えたらリンクとして扱う）
_SWITCH_RETRIES = 3


def _linked(path: Path) -> bool:
    """設定のファイル `path` か、その親の `.ndf` がシンボリックリンクか。"""
    return path.parent.is_symlink() or path.is_symlink()


def _read_settings_file(path: Path) -> tuple[bytes, Path, bool]:
    """設定のファイル `path` の中身・たどった先の実体のパス・リンクを通して読んだか。

    リンクでなければ `_read_unlinked` の中身を使う。リンクならたどった先を読み、読んだ後もリンクのままかを確かめる。
    読んでいる間に通常のファイルへ切り替わっていれば、読んだ中身がどちらの経路のものか決まらないので、判定から
    やり直す（切り替えと重なった起動で、通常のファイルに書いた上限を捨てない）。"""
    for _ in range(_SWITCH_RETRIES):
        raw = _read_unlinked(path)
        if raw is not None:
            return raw, Path(os.path.realpath(path.parent.parent)) / path.parent.name / path.name, False
        real = Path(os.path.realpath(path))
        raw = real.read_bytes()
        if _linked(path):
            return raw, real, True
    return raw, real, True


def _read_unlinked(path: Path) -> Optional[bytes]:
    """設定のファイル `path` を、親の `.ndf` と `path` のどちらもシンボリックリンクでないときだけ読む。どちらかがリンクなら None。

    `.ndf` をリンクをたどらずに（`O_NOFOLLOW`）開き、開いた `.ndf` の記述子を起点に `path` を同じくリンクをたどらずに
    開いて、その記述子から読む。パス名で開き直さないので、リンクでないと確かめたファイルと読んだファイルが同じになり、
    確かめの間に切り戻しと再切り替えが挟まっても、途中のリンク先の中身を読まない（#2468）。ディレクトリは `O_PATH` で
    開き、通過の権限だけで一覧を読む権限の無い `.ndf` でも読める（`O_PATH` が無い環境では読み取りで開く）。"""
    flags = getattr(os, "O_CLOEXEC", 0)
    walk = flags | getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY
    base = os.open(path.parent.parent, walk)
    try:
        try:
            parent = os.open(path.parent.name, walk | os.O_NOFOLLOW, dir_fd=base)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                return None
            raise
    finally:
        os.close(base)
    try:
        try:
            fd = os.open(path.name, flags | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return None
            raise
    finally:
        os.close(parent)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(f"{path} が通常のファイルでない")
        return f.read()


def _absent(path: Path) -> Optional[bool]:
    """設定のファイル `path` が無ければ、親の `.ndf` がリンクか（置き直しの案内の対象か）。あれば None。

    「無い」と決めた前後で `.ndf` の置き方が変わっていれば、リンクから通常のディレクトリへの切り替えと重なり、切り替えで
    現れたファイルを見落とすことがあるので、判定からやり直す（切り替えで書いた上限を既定で置き換えない）。読めないと
    決めた場合は、`.ndf` の置き方が前後で同じでも、上限の回数まで判定からやり直し、最後も読めなければ止める。判定の
    途中に切り替えと切り戻しが挟まると、新しい通常のファイルを `lstat` で見た後で、切り戻したリンク先に `review.json` が
    無く、前後ともリンクのままリンク切れと見えるためである（設定が無い元の状態を `invalid` で止めない）。本当に読めない
    設定は何度見ても読めないので、やり直しても止まる。"""
    for attempt in range(_SWITCH_RETRIES):
        before = path.parent.is_symlink()
        try:
            present = participants.setting_present(path)
        except participants.SettingUnreadable as exc:
            if attempt + 1 < _SWITCH_RETRIES:
                continue
            raise criteria_decide.ReviewDeclInvalid(str(exc)) from exc
        if present:
            return None
        if path.parent.is_symlink() == before:
            return before
    return True


def read_settings(main: Path, worktree: Path) -> ReviewSettings:
    """`main` の下の `.ndf/review.json`。無ければ秒と費用の上限の既定だけを持つ。読めない・形が違えば `ReviewDeclInvalid`。

    `fixer_sessions` が真の設定は、たどった先の実体がレビューする `worktree` の外にあるときだけ受ける（PR が書き換えられる
    場所の値で会話の保存を有効にしない。#4013）。`limits` は、`.ndf` と `review.json` のどちらもシンボリックリンクでない
    ときだけ読む。どちらかがリンクなら、キーの有無も値も見ずに既定を使う（リンク先は PR が書き換えられることがあり、PR に
    上限を変えさせず、形の違う値でレビューを止めさせもしない。#2468）。リンクかは、読んだファイルそのもので確かめる
    （`_read_unlinked`。切り替え・切り戻しと並ぶ起動に、途中のリンク先の `limits` を使わせない）。"""
    path = settings_path(main, "review")  # 表 ndf-files の行
    for attempt in range(_SWITCH_RETRIES):
        before = path.parent.is_symlink()
        absent = _absent(path)
        if absent is not None:
            # `.ndf` がリンクなら、リンク先へ review.json を足しても limits は読まれないので、置き直しの案内の対象にする
            return ReviewSettings(limits=_with_defaults(criteria_decide.ProjectLimits()), limits_linked=absent)
        try:
            # 信頼できる置き方かは、読んだファイルそのもので決める（リンクでないと確かめた記述子から読む）。リンクなら
            # たどった先を読み、limits は検証もしない
            raw, real, linked = _read_settings_file(path)
            parsed = json.loads(raw.decode("utf-8"))
            break
        except (OSError, ValueError) as exc:
            # 有無を確かめてから読むまでに `.ndf` が切り替わった（`review.json` の無いリンクへの切り戻しなど）なら、
            # 有無の判定からやり直す（設定が無い元の状態を `invalid` で止めない）。読んだときにファイルが無ければ、
            # 前後の種別が同じでも確かめ直す。有無の判定の間に切り替えと切り戻しが挟まると、前後ともリンクに見えるため
            switched = isinstance(exc, FileNotFoundError) or path.parent.is_symlink() != before
            if switched and attempt + 1 < _SWITCH_RETRIES:
                continue
            raise criteria_decide.ReviewDeclInvalid(f"{path} を読めない: {exc}") from exc
    focus = criteria_decide.focus_of(parsed, str(path))
    saved = criteria_decide.fixer_sessions_of(parsed, str(path))
    declared = criteria_decide.ProjectLimits() if linked else criteria_decide.project_limits_of(parsed, str(path))
    tree = Path(os.path.realpath(worktree))
    if saved and _inside(real, tree):
        raise criteria_decide.ReviewDeclInvalid(
            f"{path} の実体 {real} がレビューする worktree {tree} の中にある。PR が書き換えられる場所の "
            f"{criteria_decide.FIXER_SESSIONS} で会話の保存を有効にしないので、メインディレクトリに通常のファイルとして置く"
        )
    return ReviewSettings(focus, raw, saved, _with_defaults(declared), linked)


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
