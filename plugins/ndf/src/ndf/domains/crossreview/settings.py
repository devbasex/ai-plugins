"""起動の引数とレビューの設定（`drive.py` から分けた。#4076）。

起動の引数（`RunConfig`）・実行者の `.ndf/review.json`（`ReviewSettings`）・状態の保存先を、同期と担当の起動の前に確かめる。
始められないことを表す `DriveStopped` もここに置く（`drive` がここを読むので、ここから `drive` を読むと import の輪になる）。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.adapters import git
from ndf.contracts import limits
from ndf.core import places
from ndf.core.converge import participants
from ndf.domains.crossreview import criteria_decide, fix_brief, scope_decide
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.records import mvv

# ラウンドの上限の既定の方針（contracts/limits/）。実装の PR と、設計の PR で分ける（#3780）
MAX_ROUNDS = "cross-review.max-rounds"
DESIGN_MAX_ROUNDS = "cross-review.max-rounds.design"
# 予備延長枠の基本の大きさの既定の方針（#4850 の決定 4。`.ndf/review.json` の `limits.extension_rounds` を書かないとき）
EXTENSION_ROUNDS = "cross-review.extension-rounds"
# `.ndf/review.json` が秒と費用の上限を書かないときの既定の方針（#2468）
MAX_SECONDS = "cross-review.max-seconds"
MAX_USD = "cross-review.max-usd"
# 11.0.54 までの状態の移行で判定待ちのラウンドの種類を決める上限（旧版の既定。新規のレビューの既定と分ける。#5120）
LEGACY_MAX_ROUNDS = "cross-review.legacy-max-rounds"
LEGACY_DESIGN_MAX_ROUNDS = "cross-review.legacy-max-rounds.design"


def default_max_rounds(every_section: bool) -> int:
    """`--max-rounds` を省いたときの上限（`every_section` なら設計の PR の値）。"""
    return int(limits.value(DESIGN_MAX_ROUNDS if every_section else MAX_ROUNDS, "count"))


def default_extension_rounds() -> int:
    """`limits.extension_rounds` を書かないときの予備延長枠の基本の大きさ（#4850 の決定 4・#5120）。"""
    return int(limits.value(EXTENSION_ROUNDS, "count"))


def legacy_max_rounds(every_section: bool) -> int:
    """11.0.54 までの状態の移行に渡す上限（`every_section` なら設計の PR の値）。設定の値も新規のレビューの既定も使わない
    （既定を上げると、旧版が旧い上限で回した判定待ちが移行で別の種類になる。#5120）。"""
    return int(limits.value(LEGACY_DESIGN_MAX_ROUNDS if every_section else LEGACY_MAX_ROUNDS, "count"))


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
    名前の `base` は取得と表示にだけ使う。
    `target_commit` は起動の始めに取得したマージ先の先頭（`--base` がコミットなら PR のマージ先。差分から差し引く。#4850）、`reviewers` は起動の前に決めた席（`participants.review_seats`。書き換えない）、
    `may_fill` は席を埋めてよいか（名指しが 1 者なら偽）、`prefilled` は `allowed` のために起動の前に埋めた席（#3955）。
    `unit` はレビューの単位の指示の中身（単位の経路でなければ空。#4369）。`check_pr` は読んだ PR の確認を呼び手が求めるか
    （`--reviewed-pr-out` か `--follow-base`。真なら同じ PR を読んだラウンドだけを差分の起点と収束の再利用に使う。#4369・PR 4638 の r1-7）。`follow_base` は
    `base` でなく PR の今のマージ先を比較元にするか（`--follow-base`。真なら同じマージ先のラウンドだけを差分の起点と
    収束の再利用に使う。#3702）。"""

    worktree: Path
    branch: str
    base: str
    pr: int
    state_dir: Path
    every_section: bool
    reviewers: tuple[str, ...]
    max_rounds: int = field(default_factory=lambda: default_max_rounds(False))
    # 予備延長枠の基本の大きさ（設定の `limits.extension_rounds`、書かれなければコントラクトの既定。#5120）
    extension_rounds: int = field(default_factory=default_extension_rounds)
    handed: tuple[fin.Handed, ...] = ()
    fixer: str = participants.FIXER
    # 実行者のメインディレクトリと、そこから同期の前に読んだレビューの設定（認可と同じ解決を使う。PR 3944 の r4-1・r4-4）
    main: Optional[Path] = None
    settings: ReviewSettings = field(default_factory=lambda: ReviewSettings())
    base_commit: Optional[str] = None
    target_commit: Optional[str] = None
    may_fill: bool = True
    prefilled: tuple[scope_decide.Filled, ...] = ()
    unit: str = ""
    check_pr: bool = False
    follow_base: bool = False
    # その PR の承認ゲートの変更要求の回数（`--gate-rejections`。予備延長枠の大きさに足す。#4850 の決定 4）
    gate_rejections: int = 0
    # 区分の名前（`--round-pool`。ラウンドをこの区分だけで数える。空は既定の区分。#5042）
    round_pool: str = ""
    # 保存先の配置を作業場所のリモートの URL から決めたときの対象のリポジトリ（`--repo` も `--state-dir` も無い起動だけ）。
    # レビュー対象の口を作るときにリモートを読み直さないために持つ。取得元の確かめには使わない（取得の直前に読む。PR 5594 の r4-1）
    remote_target: Optional[str] = None
    # 修正の入力のうち同期の前に決まる値（設計文書の探索は同期の後。#5304）
    brief_args: fix_brief.BriefArgs = field(default_factory=fix_brief.BriefArgs)
    # 静的解析の合格の記録の保存先（`--lint-log-dir`。空なら渡されていない）
    lint_log_dir: str = ""


def settings_path(root: Path, file_id: str) -> Path:
    """設定のファイル（表 ndf-files の行）のパス（`root` の下）。"""
    return root / places.file_relpath(file_id)


class ReviewSettings(NamedTuple):
    """実行者のメインディレクトリの `.ndf/review.json`（同期の前に読む。PR 3944 の r4-1）。`focus` は重点（基準 3。#3941）、
    `raw` はファイルのバイト列（無ければ None。PR の head の同じパスと比べる）。`fixer_sessions` は修正担当の会話を
    保存して続けるか（#4013。既定は偽）。`limits` はラウンドの数と費用と時間の上限で、`read_settings` が書かれない値の既定を入れて返す（#2468・#5120）。"""

    focus: tuple[str, ...] = ()
    raw: Optional[bytes] = None
    fixer_sessions: bool = False
    limits: criteria_decide.ProjectLimits = criteria_decide.ProjectLimits()
    limits_ignored: bool = False  # リンクを通した設定のため limits を読まなかった（警告に載せる）
    # プロジェクトが防ぐと決めた脅威の範囲（#5304 の決定 4）。信頼できない置き方（リンク・worktree の中の実体）では読まず空
    threat_scope: str = ""
    threat_ignored: bool = False  # 信頼できない置き方のため threat_scope を読まなかった（警告に載せる）


def _with_defaults(declared: criteria_decide.ProjectLimits) -> criteria_decide.ProjectLimits:
    """書かれた上限に、書かれていないラウンドの数・秒・費用の既定（`contracts/limits/`）を足す（#2468・#5120）。
    既定のファイルは書かれていない項目の分だけ開く（PR 5156 の r1-5）。"""
    d = declared
    return d._replace(
        design_rounds=default_max_rounds(True) if d.design_rounds is None else d.design_rounds,
        code_rounds=default_max_rounds(False) if d.code_rounds is None else d.code_rounds,
        extension_rounds=default_extension_rounds() if d.extension_rounds is None else d.extension_rounds,
        seconds=limits.value(MAX_SECONDS, "seconds") if d.seconds is None else d.seconds,
        usd=limits.value(MAX_USD, "count") if d.usd is None else d.usd,
    )


def _inside(path: Path, tree: Path) -> bool:
    """`path` が `tree` そのものか、その下にあるか（どちらもたどった先の実体のパスで渡す）。"""
    return path == tree or tree in path.parents


def read_settings(main: Path, worktree: Path, defaults: bool = True) -> ReviewSettings:
    """`main` の下の `.ndf/review.json`。無ければ上限の既定だけを持つ。読めない・形が違えば `ReviewDeclInvalid`。

    `defaults` が偽なら、書かれていない上限を既定で埋めず None のまま返す（検証はする）。上限を使わない `review-scope` が
    既定のファイルを開かないため（PR 5156 の r1-5）。

    `fixer_sessions` が真の設定は、たどった先の実体がレビューする `worktree` の外にあるときだけ受ける（PR が書き換えられる
    場所の値で会話の保存を有効にしない。#4013）。`limits` は、`.ndf` と `review.json` のどちらもシンボリックリンクでない
    ときだけ読む。どちらかがリンクなら、キーの有無も値も見ずに既定を使う（リンク先は PR が書き換えられることがあり、PR に
    上限を変えさせず、形の違う値でレビューを止めさせもしない。#2468）。"""
    path = settings_path(main, "review")  # 表 ndf-files の行
    try:
        present = participants.setting_present(path)
    except participants.SettingUnreadable as exc:
        raise criteria_decide.ReviewDeclInvalid(str(exc)) from exc
    fill = _with_defaults if defaults else (lambda declared: declared)
    if not present:
        return ReviewSettings(limits=fill(criteria_decide.ProjectLimits()))
    real = Path(os.path.realpath(path))
    try:
        raw = real.read_bytes()
        parsed = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise criteria_decide.ReviewDeclInvalid(f"{path} を読めない: {exc}") from exc
    focus = criteria_decide.focus_of(parsed, str(path))
    saved = criteria_decide.fixer_sessions_of(parsed, str(path))
    # 信頼できる置き方かを先に決め、リンクを通した設定の limits は検証もしない
    linked = path.parent.is_symlink() or path.is_symlink()
    declared = criteria_decide.ProjectLimits() if linked else criteria_decide.project_limits_of(parsed, str(path))
    tree = Path(os.path.realpath(worktree))
    if saved and _inside(real, tree):
        raise criteria_decide.ReviewDeclInvalid(
            f"{path} の実体 {real} がレビューする worktree {tree} の中にある。PR が書き換えられる場所の "
            f"{criteria_decide.FIXER_SESSIONS} で会話の保存を有効にしないので、メインディレクトリに通常のファイルとして置く"
        )
    # threat_scope は、リンクを通した設定と実体が worktree の中の設定では、値も形も見ない（PR が相手役と修正担当への指示を書き換えない）
    untrusted = linked or _inside(real, tree)
    threat = "" if untrusted else criteria_decide.threat_scope_of(parsed, str(path))
    return ReviewSettings(focus, raw, saved, fill(declared), linked, threat, untrusted)


LIMITS_IGNORED = "メインディレクトリの .ndf か review.json がシンボリックリンクなので、limits は読まず既定の上限を使う（リンク先は PR が書き換えられることがある）"

THREAT_IGNORED = "メインディレクトリの .ndf か review.json がシンボリックリンクか実体が worktree の中にあるので、threat_scope は読まない（PR が指示を書き換えられる）"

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
    """状態の保存先と静的解析の合格の記録の保存先（リンクをたどった先）が PR の worktree の外にあるかを、同期と保存先を作る前・
    状態を最初に読む前に確かめ、どちらもたどった先の実体のパスへ置き換えた設定を返す。中にあれば `precondition` で止める
    （PR 3944 の r7-1）。中にあると、同期が PR から持ち込んだ状態ファイル（`current_pr` は投稿先になる）を実行者の状態として
    読み、PR が置いたシンボリックリンクを通してラウンドの出力がリンク先を上書きする。合格の記録なら、PR 側が置いた記録で
    静的解析を省かせられる（#5304）。以降は確かめた実体のパスだけを使う（元のパスが worktree の中のリンクを通ると、同期で
    リンクが置き換わった後に別の場所を読み書きする。PR 3944 の r8-1）。"""
    tree = Path(os.path.realpath(cfg.worktree))
    state = _outside(cfg.state_dir, tree, cfg.worktree, "状態の保存先", "--state-dir")
    if not cfg.lint_log_dir:
        return replace(cfg, state_dir=state)
    log_dir = _outside(Path(cfg.lint_log_dir), tree, cfg.worktree, "静的解析の記録の保存先", "--lint-log-dir")
    return replace(cfg, state_dir=state, lint_log_dir=str(log_dir))


def _outside(path: Path, tree: Path, worktree: Path, what: str, option: str) -> Path:
    """`path` の実体のパス。`worktree` の実体 `tree` の中なら `precondition` で止める。"""
    real = Path(os.path.realpath(path))
    if _inside(real, tree):
        raise DriveStopped(
            "precondition",
            f"{what} {path} がレビューする worktree {worktree} の中にある。PR のチェックアウトが書き換えられる"
            f"場所を読み書きしないので、worktree の外の保存先を {option} に渡す",
        )
    return real
