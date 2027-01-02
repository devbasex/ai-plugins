"""リリースの承認資料（Markdown）を、集めた事実から組む（純粋な関数）。

資料は人が一度で読み切れる量にし、判定の材料をそろえる。

- 含む PR は PR ごとに CI の件数を出す。件数は PR の HEAD のチェックを GitHub から読んだ値で、手元の検査の状態や
  レーンの記録を読まない（並列リリースでも同じ値になる。#2655）。実行されなかったチェックは内訳に出す（#3169）
- 「利用者向けの変化」の件数の行と「利用者向けの変化なし」は、リリース対象のファイルの変化だけで決める。PR 本文の文は
  読まない（#2601）。その後に、単位の振り分けの 3 行と、単位ごとの `### <単位> <バージョン>` と変更点のブロック（含む PR の本文から
  組んだもの。`notes_decide`）を出す。ブロックは組んだものだけで、組まなかった材料（バージョンを上げない設定など）では出さない（#4882）
- 手での移行が必要な変更を含むバージョンでは、先頭に「移行が要る」を出す（ブロックの同じ欄の写し。#8168）
- 「指示書と設定の変化」は指示書と `.ndf/` の下の変化を並べる（設定の変更を人が見られる。#3110）
- 対象のコミットの行に並べて「マージ先:」「設定のバージョン:」の行を書く（`material_lines`。#4795）
- 「届き方」は承認の質問と同じ操作（`forms_decide.reach_line`。#4795）と、設定の届け先（`release.deliveries`）のうち
  そのチャネルの行（ストアの提出・業務文書の提出先など）を出す。バージョンを持たない保存先（`none`）では
  「バージョン」のセクションを出さない（#3615）
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple, Optional

from ndf.domains.release import changes_decide, checks_decide, forms_decide, notes_decide, version_decide


# 資料の、対象のコミット・マージ先・設定のバージョンの行の頭
HEAD_LINE, BASE_LINE, CONFIG_LINE = "提示したコミット:", "マージ先:", "設定のバージョン:"


def material_lines(head: str, base: str, config: str) -> list[str]:
    """資料の、対象のコミット・マージ先・設定のバージョンの 3 行。"""
    return [f"{HEAD_LINE} `{head}`", f"{BASE_LINE} `{base}`", f"{CONFIG_LINE} `{config}`"]


class PullFact(NamedTuple):
    """含む PR 1 件の事実。`body` は PR の本文（変更点を組む材料。#4882）。
    `files` は変えたファイルのパスで、全部を読めなければ None（#7803）。`merge_sha` はマージのコミットで、読めなければ空（#8110）。"""

    number: int
    title: str
    tally: checks_decide.Tally
    body: str = ""
    files: Optional[tuple[str, ...]] = None
    merge_sha: str = ""


class Facts(NamedTuple):
    """承認資料の材料。`notes` は単位ごとの変更点、`representative` は単位の外の PR を載せる代表の単位、`outside` はそこへ
    載せた単位の外の PR、`unplaced` はどの単位の変更点にも載らない PR、`unmatched` は当たらなかった置き換える箇条（#4882）。"""

    channel: str
    planned: tuple[version_decide.Planned, ...]
    pulls: tuple[PullFact, ...]
    changes: tuple[changes_decide.Change, ...]
    instructions: tuple[str, ...]
    head: str
    # 届き方の行を質問と同じ操作で組む承認の事実（#4795）。質問と同じく、リリースの PR の HEAD の設定から組む
    approval: forms_decide.ApprovalFacts
    versioned: bool
    # 資料を組んだときに読んだ PR のマージ先と、マージ先の `.ndf/project.json` の blob の oid（同じ照会の応答の値。#4795）
    base: str
    config_oid: str
    deliveries: tuple[forms_decide.Delivery, ...] = ()
    notes: tuple[notes_decide.UnitNotes, ...] = ()
    representative: str = ""
    outside: tuple[int, ...] = ()
    unplaced: tuple[int, ...] = ()
    unmatched: tuple[notes_decide.Replace, ...] = ()
    # PR 自身がリリースの設定を変えるときの、マージ先の設定での操作（変えなければ None。#4795）
    before: Optional[str] = None


# 範囲の起点の SHA を承認資料に出す桁数
SHORT_SHA = 12


def _versions(planned: Sequence[version_decide.Planned]) -> list[str]:
    if not planned:
        return ["- バージョンを上げるユニットは無い"]
    return [f"- {p.plugin}: {p.current} → {p.next}（範囲の起点 {p.since[:SHORT_SHA]}）" for p in planned]


def _pull_line(p: PullFact) -> str:
    tail = ""
    if p.tally.failed:
        tail = f"。通らなかったチェック: {', '.join(p.tally.failed)}"
    elif p.tally.pending:
        tail = f"。終わっていないチェック: {', '.join(p.tally.pending)}"
    return f"- #{p.number} {p.title}（{p.tally.label()}{tail}）"


def _ordered(pulls: Sequence[PullFact]) -> list[PullFact]:
    """含む PR を番号の順に並べる（承認資料と機械が読む項目で同じ順）。"""
    return sorted(pulls, key=lambda p: p.number)


def _pulls(pulls: Sequence[PullFact]) -> list[str]:
    return [_pull_line(p) for p in _ordered(pulls)] if pulls else ["- 含む PR は無い"]


def _distribution(changes: Sequence[changes_decide.Change]) -> list[str]:
    if not changes_decide.distribution_changed(changes):
        return ["- 利用者向けの変化なし（リリース対象のファイルの変化が 0 件）"]
    return [f"- {c.plugin}: リリース対象のファイル {len(c.distributed)} 件" for c in changes if c.distributed]


def _notes(facts: Facts) -> list[str]:
    """振り分けの 3 行と、単位ごとの見出しとブロック。組んだ変更点が無ければ何も出さない。"""
    if not facts.notes:
        return []
    lines = notes_decide.placement_lines(facts.representative, facts.outside, facts.unplaced, facts.unmatched)
    for n in facts.notes:
        lines += ["", f"### {n.unit} {n.version}", n.block]
    return lines


def _migration(facts: Facts) -> list[str]:
    """手での移行が必要な変更を含むバージョンだけに出す、資料の先頭の欄（#8168）。"""
    found = [told for n in facts.notes if (told := notes_decide.migration_of(n.block))]
    return [f"## {notes_decide.MIGRATION_NEEDED}", *found, ""] if found else []


def _instructions(paths: Sequence[str]) -> list[str]:
    return [f"- `{p}`" for p in paths] if paths else ["- 無し"]


def _green(pulls: Sequence[PullFact]) -> bool:
    return all(p.tally.green for p in pulls)


def pull_sections(pulls: Sequence[PullFact]) -> list[str]:
    """承認資料のセクション「含む PR」と「検査の結果」の行（`render` と `pull-checks` で同じ形）。"""
    return ["## 含む PR", *_pulls(pulls), "", "## 検査の結果", f"- 含む PR の CI: {_verdict(pulls)}"]


def _verdict(pulls: Sequence[PullFact]) -> str:
    """「検査の結果」の 1 語。実行されたチェックの無い PR は、通ったと数えない。"""
    if not pulls:
        return "対象の PR は無い"
    if not _green(pulls):
        return "通っていないものがある"
    unrun = [f"#{p.number}" for p in _ordered(pulls) if p.tally.ran == 0]
    return f"実行されていない PR がある（{', '.join(unrun)}）" if unrun else "すべて通った"


def _setting_change(facts: Facts) -> list[str]:
    """PR 自身がリリースの設定を変えるときの、変更前と変更後の操作の行（変えなければ空）。変更後は届き方と同じ操作である。"""
    if facts.before is None:
        return []
    after = forms_decide.operation(facts.approval)
    return [f"- リリースの設定の変更: この PR はマージ後の操作を変える（変更前: {facts.before}。変更後: {after}）"]


def render(facts: Facts) -> str:
    """承認資料の本文。"""
    versions = ["## バージョン", *_versions(facts.planned), ""] if facts.versioned else []
    lines = [
        f"# リリースの承認資料（{facts.channel}）",
        "",
        *_migration(facts),
        *material_lines(facts.head, facts.base, facts.config_oid),
        "",
        "## 届き方",
        forms_decide.reach_line(facts.approval),
        *_setting_change(facts),
        *(forms_decide.delivery_line(d) for d in facts.deliveries),
        "",
        *versions,
        *pull_sections(facts.pulls),
        "",
        "## 利用者向けの変化",
        *_distribution(facts.changes),
        *_notes(facts),
        "",
        "## 指示書と設定の変化",
        *_instructions(facts.instructions),
    ]
    return "\n".join(lines) + "\n"


def items(facts: Facts) -> list[dict]:
    """機械が読む項目（含む PR ごとの CI の件数。分母は実行されたチェック）。"""
    return pull_items(facts.pulls)


def pull_items(pulls: Sequence[PullFact]) -> list[dict]:
    """含む PR ごとの機械が読む項目。"""
    return [
        {
            "kind": "pull",
            "number": p.number,
            "checks_passed": p.tally.passed,
            "checks": p.tally.ran,
            "checks_skipped": p.tally.skipped,
            "failed": list(p.tally.failed),
        }
        for p in _ordered(pulls)
    ]
