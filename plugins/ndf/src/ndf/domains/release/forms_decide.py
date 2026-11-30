"""設定のリリースの形を、リリースの形の表（`contracts/domains/release-forms.json`）から引く（純粋な関数。#3615 の決定 1）。

扱わない形（表の `supported` が偽）では `release-steps` の `materials`・`assemble`・`publish` が何もせずに止まり、形の名前と
表の在りかと 11.x へ回す理由を出す（I1）。形ごとに違うのは承認資料の届き方の 1 行だけで、バージョンの読み書きは保存先の
アダプター（`version_store`）が持つ。

承認の質問が問う操作（`operation`）は、形の名前でなく設定の承認の事実（`ApprovalFacts`。マージ先・タグの書式・GitHub Release
の有無・本番の届け先）から組む（#4795 の決定 1）。設定が作らないタグや GitHub Release を、承認する人に問わないためである。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.contracts import facts
from ndf.core import production_merge
from ndf.domains.release import version_decide

# リリースの形の表
TABLE = "release-forms"


class FormUnsupported(Exception):
    """設定のリリースの形を扱わない（表で扱わないとした形か、表に無い形）。"""


class Form(NamedTuple):
    """リリースの形の表の 1 行。"""

    id: str
    label: str
    supported: bool
    why: Optional[str]
    # 本番ブランチへのマージで自動に反映される形の、マージと反映の文（service の行だけが持つ。#4795）
    approve: Optional[str] = None
    # マージやタグの後に利用者が自分で取りに行く経路（package-plugin の行だけが持つ。#4795）
    pickup: Optional[str] = None


def _where() -> str:
    """表の在りか（`contracts/` からの相対）。"""
    return f"contracts/{facts.location(TABLE)}"


def form_of(name: str) -> Form:
    """設定の形の名前の行。表に無い形・扱わない形なら `FormUnsupported`。"""
    known = facts.ids(TABLE)
    if name not in known:
        raise FormUnsupported(f"リリースの形 {name!r} はリリースの形の表（{_where()}）に無い。取れる形: {', '.join(known)}")
    row = facts.row(TABLE, name)
    form = Form(row["id"], row["label"], row["supported"], facts.column(TABLE, "why").get(name), row.get("approve"), row.get("pickup"))
    if not form.supported:
        raise FormUnsupported(f"リリースの形 {name}（{form.label}）は release-steps が扱わない（{_where()}）: {form.why}")
    return form


class Delivery(NamedTuple):
    """設定の届け先（`release.deliveries`）の 1 行のうち、承認資料に載せるもの。"""

    target: str
    kind: str
    trigger: str


def reaches(row: Mapping[str, Any], channel: str) -> bool:
    """届け先の行が承認資料のチャネル（`production`・`dev`）に当たるか（`channel` が `null`・省略の行はどれにも当たる）。"""
    # 開発版はベースブランチから届く（届け先の行の channel の語は base）。選び方の規則は production_merge.on_channel にある
    return production_merge.on_channel(row, "base" if channel == version_decide.DEV else channel)


def deliveries_of(rows: Sequence[Mapping[str, Any]], channel: str) -> tuple[Delivery, ...]:
    """設定の届け先の行のうち、承認資料のチャネル（`production`・`dev`）に当たる行（`channel` が `null` の行を含む）。"""
    return tuple(Delivery(r["target"], r["kind"], r["trigger"]) for r in rows if reaches(r, channel))


def delivery_line(d: Delivery) -> str:
    """承認資料の届き方の、届け先 1 行（`manual` は人が手で届ける）。"""
    how = "手動" if d.kind == "manual" else "自動"
    return f"- {d.target}（{how}）: {d.trigger}"


class ApprovalFacts(NamedTuple):
    """承認の質問と資料が問う操作を決める事実（設定の `branch_strategy` と PR のマージ先から集める）。

    `base` は PR の実際のマージ先、`production` は設定の本番のブランチ、`tag` は設定のタグの書式（無ければ None）、
    `automatic`・`manual` は本番チャネルに当たる届け先を `kind` で分けたもの（設定の並びのまま）。`deliveries` が無く
    `cd` が値を持つ設定では、`automatic` は CD のワークフローの 1 行になる（`production_merge.automatic_rows` と同じ判定）。"""

    form: Form
    base: str
    production: str
    tag: Optional[str]
    github_release: bool
    automatic: tuple[Delivery, ...]
    manual: tuple[Delivery, ...]


def facts_of(section: Mapping[str, Any], base: str) -> ApprovalFacts:
    """設定の `branch_strategy` のセクション `section`（検証済み）と PR のマージ先 `base` の承認の事実。

    形が設定に無い・表に無い・扱わない形なら `FormUnsupported`。"""
    release = section.get("release") if isinstance(section.get("release"), Mapping) else {}
    name = release.get("form")
    if not isinstance(name, str):
        raise FormUnsupported(f"設定にリリースの形（branch_strategy.release.form）が無い（{_where()}）")
    listed = release.get(production_merge.DELIVERIES)
    rows = deliveries_of(listed if isinstance(listed, list) else [], "production")
    tag = release.get("tag")
    automatic = tuple(d for d in rows if d.kind != "manual")
    if production_merge.DELIVERIES not in release:
        automatic = _cd_delivery(release.get("cd"))
    return ApprovalFacts(
        form_of(name),
        base,
        section["branches"]["production"],
        tag if isinstance(tag, str) and tag else None,
        release.get("github_release") is True,
        automatic,
        tuple(d for d in rows if d.kind == "manual"),
    )


def _cd_delivery(cd: object) -> tuple[Delivery, ...]:
    """`deliveries` が無い設定の、`cd` から決まる自動の届け先（`cd` が null なら無し）。

    `production_merge.automatic_rows` は、`deliveries` が無く `cd` が値を持つ設定を、マージで本番へ反映される
    （`AUTOMATIC`）と判定する。質問も同じ判定にそろえ、承認する人がマージで CD が環境へ反映することを読めるようにする
    （#4795 の r1-3）。届け先の名前は設定に無いので、CD のワークフローの名前で示す。"""
    if not isinstance(cd, Mapping):
        return ()
    workflow = cd.get("workflow")
    name = f"CD のワークフロー {workflow} が反映する環境" if isinstance(workflow, str) and workflow else "CD が反映する環境"
    return (Delivery(name, "auto", "本番のブランチへのマージ"),)


def operation(f: ApprovalFacts) -> str:
    """承認の質問の {操作}（設計の「質問の文・選択肢の説明・承認資料の届き方」の表と「並べる順」）。

    本番でないマージ先は、そのマージ先へのマージだけを問う。本番宛ては、マージと自動の反映・タグの作成・手動の届け先の
    3 つを起きる順に並べ、無い部分は飛ばす。マージの部分の後には「し、」、「作成し」「公開し」で終えたタグの部分の後には
    「、」を挟む（「作成しし、」にしない）。どの部分も「作成」「公開」「リリース（…）」のように「する」を付けられる語で終え、
    質問の「{操作}してよいですか」と選択肢の「{操作}します」に入れても文が崩れないようにする（PR 4854 の r1-3）。
    同じ引数から同じ文を返す。"""
    if f.base != f.production:
        return f"{f.base} へマージ"
    text = _merge_part(f)
    if f.tag is not None:
        text += "し、" + _tag_part(f, followed=bool(f.manual))
    if f.manual:
        text += ("、" if f.tag is not None else "し、") + f"マージの後に手動でリリース（届け先: {'・'.join(d.target for d in f.manual)}）"
    return text


def _merge_part(f: ApprovalFacts) -> str:
    """並べる順の 1（マージと自動の反映）。形の approve は、tag があり自動の届け先があるときだけ「へマージして」の後に入れる。

    マージ先と自動の届け先はいつも文に入れる。固定の文だけでは、どのブランチへのマージがどの環境への反映を始めるかを
    承認する人が質問から読めないためである（#4795 の r1-3）。"""
    if not f.automatic:
        return f"{f.base} へマージ"
    targets = "・".join(d.target for d in f.automatic)
    if f.tag is not None and f.form.approve:
        return f"{f.base} へマージして{f.form.approve}（届く先: {targets}）"
    return f"{f.base} へマージ（届く先: {targets}）"


def reach_line(f: ApprovalFacts) -> str:
    """承認資料の届き方の 1 行「- 届き方: {表示名}: {操作}。{受け取り方}」（`pickup` が無ければ「。」以下を付けない）。

    操作は質問と同じ `operation` で組む。資料と質問が別の文になると、承認する人がタグと GitHub Release の作成を資料から
    読めなくなるためである（#4795 の決定 1）。"""
    text = f"- 届き方: {f.form.label}: {operation(f)}"
    return f"{text}。{f.form.pickup}" if f.form.pickup else text


def _tag_part(f: ApprovalFacts, followed: bool) -> str:
    """並べる順の 2（タグの作成）。後ろに手動の届け先の文が続くときは「作成し」「公開し」で終える。"""
    what = "タグと GitHub Release を" if f.github_release else "タグを"
    verb = "作って公開" if f.form.id == "package-plugin" else "作成"
    return verb.join((what, "し" if followed else ""))


# NDF 11.0.52 までの承認資料の届き方の文が示した操作の表（`contracts/domains/release-forms-legacy.json`）
LEGACY_TABLE = "release-forms-legacy"
# 古い資料のうち引き継げるのは本番チャネルの資料だけ（資料の題で見分ける）と、届き方のセクションの見出し
_LEGACY_TITLE = "# リリースの承認資料（production）"
_REACH_HEADING = "## 届き方"


def legacy_reach_lines(material: str) -> Optional[tuple[str, ...]]:
    """NDF 11.0.52 までの承認資料 `material` の「## 届き方」のセクションの行（見出しの次から空行の前まで）。

    資料の題が本番チャネルの資料でない・セクションが無ければ None（古い資料は本番チャネルの資料だけを引き継ぐ）。"""
    lines = material.splitlines()
    if not lines or lines[0] != _LEGACY_TITLE or _REACH_HEADING not in lines:
        return None
    rest = lines[lines.index(_REACH_HEADING) + 1 :]
    end = rest.index("") if "" in rest else len(rest)
    return tuple(rest[:end])


def legacy_reach_matches(lines: Sequence[str], f: ApprovalFacts) -> bool:
    """古い資料の届き方のセクションの行 `lines` が、今の事実 `f` と同じ操作と届け先を示すか（設計の「古い形の承認を引き継ぐ条件」の 1〜3）。

    形の固定の文の行は古い文面の表の行と 1 字も違わずに一致しなければならない（読めない文の操作は分からない）。タグを作ると
    示した文は今の設定の `tag` が値を持ち `github_release` も同じときだけ、作らないと示した文は `tag` が null のときだけ一致する。
    届け先の行は、今の事実から同じ `delivery_line` で組んだ行と順を問わずに同じでなければならない。マージ先が本番でなければ偽。"""
    if f.base != f.production or not lines or f.form.id not in facts.ids(LEGACY_TABLE):
        return False
    row = facts.row(LEGACY_TABLE, f.form.id)
    if lines[0] != f"- 届き方: {f.form.label}: {row['text']}":
        return False
    if (f.tag is not None) != row["tag"] or (row["tag"] and f.github_release != row["github_release"]):
        return False
    if sorted(lines[1:]) != sorted(delivery_line(d) for d in (*f.automatic, *f.manual)):
        return False
    need = row["requires"]
    return need == "any" or (need == "automatic" and bool(f.automatic)) or (need == "manual" and bool(f.manual))
