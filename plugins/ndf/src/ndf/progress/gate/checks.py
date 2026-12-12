"""MVV 判定の前の機械の検査（`ndf.progress.gate` の部品）。

承認済み MVV のハッシュ・承認の記録・モード・レッドラインのパス・MVV の設定を変えない、の 5 つ（3364-3）と、出し直しの
指摘への対応表が「記載した」と書く PR 本文のセクションに中身があるか（#2853）。検査 1（承認済み MVV のハッシュ）だけが
判定を止め（`judgeable`）、ほかは判定を止めずに承認ゲートの省略だけを止める（#3959）。判定が「従う」でも、レッドラインが
あれば省かない（`may_skip`。#3017）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
import re

import pathspec

from ndf import contracts
from ndf.contracts import facts
from ndf.core import places
from ndf.progress import model
from ndf.progress.gate.asking import bullets

# 承認ゲートを省かないモード（MVV 判定の前の検査 3）
EXCLUDED_MODES = contracts.schema_enum(model.CONTEXT, "/$defs/gated_mode")
# 利用者の MVV の設定のファイルの名前（拡張子を除く。表 ndf-files の設定の行から引く。MVV 判定の前の検査 5。共通原則の C7）
MVV_STEM = "mvv"
# MVV 判定の語（判定の応答の verdict）
FOLLOW, NOT_FOLLOW, UNKNOWN = "follow", "not_follow", "unknown"
VERDICTS = (FOLLOW, NOT_FOLLOW, UNKNOWN)

# --- MVV 判定の前の機械の検査 --------------------------------------------------------------------------


@dataclass(frozen=True)
class Changed:
    """PR が変えたファイル。`previous` は名前を変えた前のパス、`renamed` は名前の変更か。"""

    path: str
    previous: Optional[str] = None
    renamed: bool = False


@dataclass(frozen=True)
class ExemptEnv:
    """突き合わせに使う環境 1 つ。`targets` は対象の記述の数、`active` は有効か（終わっていない）。"""

    name: str
    targets: int
    active: bool


@dataclass(frozen=True)
class ExemptBasis:
    """突き合わせに使う定義の値。`commit` は定義を読んだコミット。`environments` は定義の並びのまま（番号は並びの位置）。"""

    commit: str
    environments: tuple[ExemptEnv, ...]


@dataclass(frozen=True)
class MvvFacts:
    """機械の検査が読む事実。`status` はプロジェクト MVV の状態（approved・unapproved・mismatch・unreadable・absent）。

    `current` は今の MVV のファイルの sha256、`approved` は利用者の承認の記録の sha256、`referenced` はスプリントの
    状態が持つ参照の sha256。`boundary_paths` は進め方の設定のレッドラインのパス。`body` は PR 本文（Markdown）、`claimed` は
    出し直しの指摘への対応表が「記載した」と書くセクションの見出し（#2853）。`review_holds` はレビューの記録の保留（#3959）。
    `exempt_basis` は当たらない判定を突き合わせる定義の値で、None は定義が無いか読めない（#5037）。
    """

    status: str
    current: Optional[str]
    approved: Optional[str]
    referenced: Optional[str]
    mode: str
    changed: tuple[Changed, ...] = ()
    boundary_paths: tuple[str, ...] = ()
    body: Optional[str] = None
    claimed: tuple[str, ...] = ()
    review_holds: tuple[str, ...] = ()
    exempt_basis: Optional[ExemptBasis] = None


def check_mvv_hash(f: MvvFacts) -> Optional[str]:
    """検査 1: プロジェクト MVV が承認済みで、今のファイルのハッシュが承認の記録と一致する。"""
    if f.status != "approved":
        return f"プロジェクト MVV が承認済みでない（{f.status}）"
    if not f.current or f.current != f.approved:
        return f"今の MVV のハッシュ {f.current or '無し'} が承認の記録 {f.approved or '無し'} と一致しない"
    return None


def check_approval_record(f: MvvFacts) -> Optional[str]:
    """検査 2: スプリントの状態が承認の記録を参照し、その sha256 が承認の記録と一致する。"""
    if not f.referenced:
        return "スプリントの状態に承認済み MVV の参照が無い"
    if f.referenced != f.approved:
        return f"スプリントの状態の参照 {f.referenced} が承認の記録 {f.approved or '無し'} と一致しない"
    return None


def check_mode(f: MvvFacts) -> Optional[str]:
    """検査 3: モードが承認ゲートを省かないモード（operation・documentation）でない。"""
    return f"モード {f.mode} は承認ゲートを省かない" if f.mode in EXCLUDED_MODES else None


def _matches(c: Changed, patterns: Sequence[str]) -> bool:
    """変えたファイル（名前を変えた前のパスも）に、パターン（gitignore の書き方。根からの相対）のどれかが当たるか。"""
    spec = pathspec.PathSpec.from_lines("gitignore", [p for p in patterns if p.strip()])
    return any(spec.match_file(p.removeprefix("./")) for p in (c.path, c.previous) if p)


def mvv_decls() -> tuple[str, ...]:
    """利用者の MVV の設定のパス（根からの相対。表 ndf-files と locations から引く）。"""
    decls = [r for r in facts.rows("ndf-files", kind="ndf_settings") if Path(r["path"]).stem == MVV_STEM]
    return tuple(places.file_relpath(r["id"]) for r in decls)


def _hits(changed: Iterable[Changed], patterns: Sequence[str]) -> list[str]:
    out = []
    for c in changed:
        if c.renamed and not c.previous:
            out.append(f"{c.path}（名前を変えた前のパスが分からない）")
        elif _matches(c, patterns):
            out.append(f"{c.previous} → {c.path}" if c.previous else c.path)
    return out


def check_boundary(f: MvvFacts) -> Optional[str]:
    """検査 4: 変えたファイル（名前を変えた前のパスも）がレッドラインのパスに当たらない。"""
    hits = _hits(f.changed, f.boundary_paths) if f.boundary_paths else []
    return "レッドラインのパスに当たる: " + " / ".join(hits) if hits else None


def check_mvv_decl(f: MvvFacts) -> Optional[str]:
    """検査 5: 利用者の MVV の設定（`.ndf/mvv.*`）を変えない（共通原則の C7。設定では外せない）。"""
    decls = mvv_decls()
    hits = [c for c in f.changed if _matches(c, decls)]
    return "MVV の設定を変える（共通原則の C7）: " + " / ".join(c.path for c in hits) if hits else None


# Markdown のセクションの見出し（`##` から `######`）
HEADING = re.compile(r"^#{2,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)


def sections(body: str) -> dict[str, str]:
    """Markdown の見出し → そのセクションの中身（次の見出しまで。前後の空白を除く）。同じ見出しが 2 つあれば中身をつなぐ。"""
    heads = list(HEADING.finditer(body))
    out: dict[str, str] = {}
    for i, h in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(body)
        text = body[h.end() : end].strip()
        name = h.group(1).strip()
        out[name] = f"{out[name]}\n{text}".strip() if name in out else text
    return out


def check_claimed_sections(f: MvvFacts) -> Optional[str]:
    """検査 6: 対応表が「記載した」と書くセクションが PR 本文にあり、中身がある（#2853。食い違えば出し直しの中で直す）。"""
    if not f.claimed:
        return None
    held = sections(f.body) if f.body is not None else {}
    empty = [name for name in f.claimed if not held.get(name)]
    return "対応表が記載したと書くセクションに中身が無い: " + " / ".join(empty) if empty else None


def check_review_holds(f: MvvFacts) -> Optional[str]:
    """検査 7: レビューの記録に保留（利用者の判断が要る見送り・読めない記録）が無い（#3959）。

    保留の文（見送りの理由・指摘の本文・読めない原因）は出力の `holds` にだけ置き、ここでは件数の固定の文だけを返す。"""
    n = len(f.review_holds)
    return f"レビューの保留が {n} 件ある（内容は保留の欄）" if n else None


# 機械の検査を当てる順
CHECKS: tuple[Callable[[MvvFacts], Optional[str]], ...] = (
    check_mvv_hash,
    check_approval_record,
    check_mode,
    check_boundary,
    check_mvv_decl,
    check_claimed_sections,
    check_review_holds,
)


# 区分 → 省かない理由の検査（設計・リリースとも検査 1〜7 をこの順に当てる。リリースは #4105 まで保留を読まないので検査 7 は何も返さない。検査 1 だけが判定を止める。#3959）
CHECKS_BY_GATE: dict[str, tuple[Callable[[MvvFacts], Optional[str]], ...]] = {gate: CHECKS for gate in model.MVV_GATE_STEPS}


def judgeable(f: MvvFacts) -> Optional[str]:
    """判定を打てない理由（検査 1。PR のベースの MVV が承認済みで本文が承認の記録と合う）。打てれば None。"""
    return check_mvv_hash(f)


def refusals(f: MvvFacts, gate: str = "design") -> list[str]:
    """区分 `gate` の外れた機械の検査の理由（空なら承認ゲートを省ける候補）。"""
    return [why for check in CHECKS_BY_GATE[gate] if (why := check(f)) is not None]


def _exempt_number(row: dict[str, Any], basis: ExemptBasis) -> Optional[int]:
    """`row` が受け付ける条件を満たすときの環境の番号。1 つでも満たさなければ None。"""
    item, name, target, operation, matched_by, restore = (row.get(k) for k in model.EXEMPT_FIELDS)
    if not (isinstance(item, str) and model.EXEMPT_ITEM.fullmatch(item)):
        return None
    if operation not in model.EXEMPT_OPERATIONS[item] or matched_by not in model.EXEMPT_MATCHED_BY or restore not in model.EXEMPT_RESTORE:
        return None
    if not (isinstance(name, str) and isinstance(target, int) and not isinstance(target, bool)):
        return None
    for number, env in enumerate(basis.environments):
        if env.active and env.name == name:
            return number if 0 <= target < env.targets else None
    return None


def judge_exemptions(raw: object, basis: Optional[ExemptBasis]) -> list[dict[str, Any]]:
    """当たらない判定 `raw` を定義と突き合わせ、残す形の要素を要素ごとに 1 件並べる（元の値は書き換えない）。

    合う要素は 6 つの値（環境は定義の中の番号）と `matched: true`。合わない要素は、番号（C1〜C4 の形のときだけ）と
    `matched: false` だけで、ほかの値は捨てる。配列でない `raw` は合わない要素 1 件、空の配列は 0 件。定義が無い
    （`basis` が None）ときはすべて合わない。
    """
    if not isinstance(raw, list):
        return [{"item": "", "matched": False}]
    out: list[dict[str, Any]] = []
    for row in raw:
        held = row if isinstance(row, dict) else {}
        item = held.get(model.EXEMPT_FIELDS[0])
        number = _exempt_number(held, basis) if basis is not None and set(held) == set(model.EXEMPT_FIELDS) else None
        if number is None:
            out.append({"item": item if isinstance(item, str) and model.EXEMPT_ITEM.fullmatch(item) else "", "matched": False})
        else:
            out.append({**{k: held[k] for k in model.EXEMPT_FIELDS}, model.EXEMPT_FIELDS[1]: number, "matched": True})
    return out


def _exempt_kept(row: Any, basis: Optional[ExemptBasis]) -> bool:
    """残す形の 1 件が定義に合うとされ、その番号の環境と対象が今の定義で有効か（再利用した記録の行も照らす）。"""
    if basis is None or not isinstance(row, dict) or row.get("matched") is not True:
        return False
    _, number, target, *_ = (row.get(k) for k in model.EXEMPT_FIELDS)
    if type(number) is not int or type(target) is not int or not 0 <= number < len(basis.environments):
        return False
    env = basis.environments[number]
    return env.active and 0 <= target < env.targets


def check_exempted(f: MvvFacts, verdict: Any) -> Optional[str]:
    """定義に合わない当たらない判定があれば、省かない理由（#5037 の I5）。件数と、C1〜C4 の形の番号だけを書き、ほかの値は写さない。"""
    missed = [row for row in verdict[model.EXEMPT_KEY] if not _exempt_kept(row, f.exempt_basis)]
    if not missed:
        return None
    items = [row.get(model.EXEMPT_FIELDS[0]) for row in missed if isinstance(row, dict)]
    told = sorted({i for i in items if isinstance(i, str) and model.EXEMPT_ITEM.fullmatch(i)})
    return f"当たらない判定が定義に合わない: {len(missed)} 件" + (f"（{'・'.join(told)}）" if told else "")


def well_formed(verdict: Any) -> bool:
    """判定の応答がコントラクトの形か（verdict・reasons・boundary・exempted がそろい、reasons と boundary が空でない文字列の配列、
    exempted が配列。exempted の要素の形は `judge_exemptions` が見る）。

    コントラクトの外は承認ゲートを省かない。boundary を欠く・空の文字を含む応答を、レッドラインが無いと読まない。
    """

    def strings(x: Any) -> bool:
        return isinstance(x, list) and all(isinstance(s, str) and s.strip() for s in x)

    return (
        isinstance(verdict, dict)
        and verdict.get("verdict") in VERDICTS
        and strings(verdict.get("reasons"))
        and strings(verdict.get("boundary"))
        and isinstance(verdict.get(model.EXEMPT_KEY), list)
    )


def may_skip(f: MvvFacts, verdict: Any, gate: str = "design") -> tuple[bool, list[str]]:
    """承認ゲートを省けるか（省けないときの理由）。外れた検査・形の違う判定・従わない判定・レッドライン・定義に合わない当たらない判定があれば省かない。"""
    why = refusals(f, gate)
    if why:
        return False, why
    if not well_formed(verdict):
        return False, ["MVV 判定の応答がコントラクトの形でない"]
    if verdict["verdict"] != FOLLOW:
        return False, [f"MVV 判定が {verdict['verdict']}"]
    if verdict["boundary"]:
        return False, ["レッドラインに当たる: " + " / ".join(verdict["boundary"])]
    unmatched = check_exempted(f, verdict)
    return unmatched is None, [] if unmatched is None else [unmatched]


def note(
    gate: str,
    verdict: Any,
    why: Sequence[str],
    holds: Optional[Sequence[str]] = None,
    head: Optional[str] = None,
    exempted: Sequence[str] = (),
) -> str:
    """MVV 判定の記録（PR のコメントと承認資料に載せる Markdown）。レッドラインの中身（#2950）とレビューの保留も載せる。

    `head` は判定した PR の head のコミット。載せると、読む人が今の変更への判定かを PR の今の HEAD と見比べられる（#3959）。
    `exempted` は当たらない判定の小見出しと一覧の行（`model.exempt_lines`。無ければ空。#5037）。
    """
    v = verdict if isinstance(verdict, dict) else {}
    reasons = [str(r) for r in v["reasons"]] if isinstance(v.get("reasons"), list) else []
    boundary = [str(b) for b in v["boundary"]] if isinstance(v.get("boundary"), list) else []
    lines = [f"## MVV 判定（{model.gate_label(gate)}）", "", f"- 判定: {v['verdict'] if 'verdict' in v else '無し'}"]
    if head is not None:
        lines.append(f"- 判定したコミット（PR の head）: {head}")
    lines += ["", "### 理由", "", *bullets(reasons)]
    lines += ["", "### レッドライン", "", *bullets(boundary)]
    if exempted:
        lines += ["", *exempted]
    if why:
        lines += ["", "### 承認ゲートを省かない理由", "", *[f"- {w}" for w in why]]
    if holds:
        lines += ["", "### レビューの保留", "", *[f"- {h}" for h in holds]]
    return "\n".join(lines) + "\n"
