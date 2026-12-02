"""ルールセット変更の許可の記録（提示・許可・意図・結果）の書式・識別子・信用の判定（#5099 の決定 4）。

GitHub へつながない純粋な層である。`ndf ci queue-setup` が、ルールセットを変える前に「利用者が見た変更」と「適用する変更」を
結び付けるために使う。記録の行の形（`見出し: 値`）は `core.merge_approval` と同じにする。

- 変更の識別子（`change_id`）: 対象のルールセットの今の規則・足す規則・実際の適用範囲（条件と、リポジトリごとに解決したブランチ）・
  外すチェック（変更 C）から作る。どれかが変わると別の値になる（規則が同じでも適用範囲が広がれば、既存の許可は効かない）。
  適用範囲は全部を解決できたもの（`RulesetReach` の `complete` が真）だけを受け、取得漏れがあれば `UnresolvedReach` で止まる。
  リポジトリのルールセットの適用先は、対象のリポジトリ 1 件だけである（別のリポジトリが混ざれば `UnresolvedReach`）
- 提示のハッシュ（`presentation_hash`）: 提示のコメントの本文の SHA-256。回答がそれを持つので、利用者が見た差分に結び付く
- 信用の判定（`trusted_permission`・`trusted_record`）: 編集されていない（`lastEditedAt` が無く `includesCreatedEdit` が偽）
  ・書き手と承認者がともに管理者（許可）か実行アカウント（意図・結果）・提示のハッシュ・識別子・対象が一致する記録だけを数える

コードで確かめられる範囲は、ここまでである。**実際に人が承認したこと**そのものは、この層からは確かめられない。ゲートの
証跡は呼び手が読んで確認し（`verify_evidence`）、会話での回答は、承認者本人が提示のハッシュ・識別子・対象を含む承認の文
（`approval_statement`）だけを返したことの記録を数えるだけである。回答は空白をそろえて承認の文と一致するときだけ受け、
前後に別の文がある回答（引用した上での拒否・条件付きの承認・否定の語）は許可にしない。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.core.canonical_digest import canonical_json, sha256_of

_NS = identity.FIXED_WORDS["workflow_namespace"]
PRESENTATION_MARK = f"<!-- {_NS}:ruleset-presentation -->"
PERMISSION_MARK = f"<!-- {_NS}:ruleset-permission -->"
INTENT_MARK = f"<!-- {_NS}:ruleset-intent -->"
APPLIED_MARK = f"<!-- {_NS}:ruleset-applied -->"

# 承認の経路。どの経路でも同じ形の回答コメントで記録する
DESIGN_GATE, RELEASE_GATE, CHAT = "design_gate", "release_gate", "chat"
ROUTES = (DESIGN_GATE, RELEASE_GATE, CHAT)
APPLIED = "applied"

# 欄の見出し
CHANGE, KIND, REPO, ORG, RULESET = "変更", "種類", "リポジトリ", "組織", "ルールセット"
BASE, IMPACT, ADDED_RULES = "本番ブランチ", "影響", "足す規則"
PIN_REPO, PIN_PATH, PIN_SHA = "固定先のリポジトリ", "固定先のパス", "固定先の SHA"
SHOWN_HASH, ID, ROUTE, BY, EVIDENCE, QUOTE = "提示のハッシュ", "識別子", "経路", "回答した人", "証跡", "回答の抜粋"
QUOTE_SHA, REACH, REMOVED = "原文のハッシュ", "適用範囲のハッシュ", "外すチェック"
EXPECTED, BEFORE_PATH, BEFORE_SHA, PERMISSION = "期待値のハッシュ", "変更前の保存先", "変更前のハッシュ", "許可"
APPLIED_AT, SOURCE = "適用の時刻", "結果の種類"

_NONE = "-"
# ルールセットの適用条件のキー（GitHub のルールセットの `conditions`）
CONDITIONS = "conditions"
# 記録の種類ごとの、無いと読めない欄
_REQUIRED = {
    PRESENTATION_MARK: (CHANGE, KIND, REPO, ORG, RULESET, REACH, ADDED_RULES, REMOVED),
    PERMISSION_MARK: (SHOWN_HASH, ID, REPO, ORG, RULESET, ROUTE, BY),
    INTENT_MARK: (ID, REPO, ORG, RULESET, EXPECTED, BEFORE_PATH, BEFORE_SHA, PERMISSION),
    APPLIED_MARK: (ID, REPO, ORG, RULESET, PERMISSION, ROUTE, BEFORE_PATH, APPLIED_AT, SOURCE),
}


class Scope(NamedTuple):
    """変更の対象。`org` が無ければリポジトリのルールセット。組織のルールセットでは `repo` は対象のリポジトリで、
    同じルールセットかの判定には使わない。"""

    repo: str
    org: Optional[str]
    ruleset_id: int


class CommentEdit(NamedTuple):
    """GraphQL で読んだコメント。`last_edited_at` が `None` で `includes_created_edit` が偽のものだけが編集されていない。
    `created_at` はコメントの作成時刻（GraphQL の `createdAt`）。ゲートの回答は、これが無いと証跡との前後を確かめられないので数えない。"""

    comment_id: int
    author: str
    author_id: int
    body: str
    url: str
    last_edited_at: Optional[str]
    includes_created_edit: bool
    created_at: Optional[str] = None


class Answer(NamedTuple):
    """`verify_evidence` へ渡す、判定中の回答コメント。同じ証跡の URL を指す回答が複数あっても、ID・作成時刻・経路で区別できる。"""

    comment_id: int
    url: str
    created_at: str
    route: str


class RulesetReach(NamedTuple):
    """実際の適用範囲。`conditions` はルールセットの適用条件、`branches` は対象になるリポジトリの全件から、そのリポジトリで
    条件を解決したブランチの一覧への対応（`{"o/r": ["<branch>"]}`）。`~DEFAULT_BRANCH` のような条件は、既定ブランチが変わっても
    同じ値のままなので、解決した先を入れて適用範囲の変化をハッシュに表す。
    リポジトリの値は、そのリポジトリのブランチを読み終えたときだけ一覧にする。読み終えて条件に当たるブランチが無ければ
    空の一覧（`[]`）にする（組織のルールセットで、条件のブランチを持たないリポジトリ）。まだ読んでいなければ `None` にする。
    `complete` は、呼び手が適用先を最後まで（ページを残さず）取得できたときだけ真にする。読んでいる途中のリポジトリがあれば偽にする。"""

    conditions: Any
    branches: Any
    complete: bool


class UnresolvedReach(ValueError):
    """適用範囲を全部は解決できていない（取得漏れ・不明な適用先）。識別子も提示も作らず、書き込みの前に止まる。"""


class Record(NamedTuple):
    """読んだ記録。`fields` は見出しから値への写し。`comment_id`・`author`・`url` は信用の判定を通ったコメントのもの。"""

    fields: Mapping[str, str]
    comment_id: int = 0
    author: str = ""
    url: str = ""

    def raw(self, head: str) -> str:
        """欄の値（書かれたまま）。欄が無ければ空。"""
        return self.fields[head] if head in self.fields else ""

    def lossless(self, head: str) -> str:
        """`_code_span` で書いた欄（固定先・影響・対象の名前など）を原文へ戻す。コードスパンの JSON 文字列でなければ書かれた値のまま返す。"""
        raw = self.raw(head)
        val = _decoded(raw)
        return raw if not isinstance(val, str) else val

    def data(self, head: str) -> Any:
        """`_code_span` で書いた配列・オブジェクトの欄を読み戻す。欄が無い・読めないときは `None`。"""
        return _decoded(self.raw(head))


def _decoded(raw: str) -> Any:
    """`_code_span` で書いた値（コードスパンに入れた JSON）を最後まで復号できればその値、できなければ `None`。"""
    if len(raw) < 2 or raw[0] != "`" or raw[-1] != "`":
        return None
    try:
        val = json.loads(raw[1:-1])
    except (ValueError, RecursionError):  # 不正な JSON・入れ子の深い値
        val = None
    return val


class Shown(NamedTuple):
    """提示に書く欄。`kind` は変更 A・B・C。固定先（B のとき）は 3 つ組で、無ければ空。

    `reach` は実際の適用範囲（`RulesetReach`）。`change_id` に渡す値と同じものを渡す。
    提示にはそのハッシュだけを書く（公開されていないリポジトリ名や条件を、コメントへ出さないため）。
    `impact` はコメントへそのまま載るので、公開してよい要約（対象のリポジトリ数など）だけを渡す。
    `removed` は変更 C で外すチェック（`{"context": ..., "integration_id": ...}` の配列）。C のときだけ空にできない。
    `added` はコメントへそのまま載るので、今回足す差分だけを渡す（既存の規則の項目を含む更新の全体は `change` の識別子が縛る）。
    `disclose_pin` は固定先（リポジトリの完全名・パス・SHA）を載せてよいか（呼び手が、固定先が公開か書き先と同じリポジトリと確かめた
    ときだけ真）。偽なら固定先の欄には伏せたこと（`HIDDEN_PIN`）だけを書き、パスと SHA の欄を書かない。`added` の固定先の項目も、
    呼び手が伏せた形にして渡す。"""

    scope: Scope
    change: str
    kind: str
    added: Sequence[dict]
    impact: str
    base: str
    reach: Any
    removed: Sequence[dict] = ()
    workflow_repo: str = ""
    workflow_path: str = ""
    workflow_sha: str = ""
    disclose_pin: bool = False


class Given(NamedTuple):
    """回答に書く欄。`design_gate`・`release_gate` は `evidence`（人の承認の証跡の URL）を持つ。

    `chat` は `answered_at`（回答の日時。時差付きの ISO 8601）と `original`（会話の回答の原文）を持つ。`render_permission` は、原文が
    空白をそろえて今の提示への承認の文（`approval_statement`）と一致することを確かめ、原文から SHA-256 を作る。コメントへ載せるのは承認の文と日時と
    そのハッシュだけで、原文は載せない。承認者は、載る範囲をこの文で確認できる。原文は呼び手がアクセスを制限した保存先に置く。"""

    shown_hash: str
    change: str
    scope: Scope
    route: str
    by: str
    evidence: str = ""
    answered_at: str = ""
    original: str = ""


class Intent(NamedTuple):
    """適用の意図に書く欄。`before_json` はコメントへ載せられるときだけ持つ（上限を超えるときや、公開範囲が確かめられない
    書き先のときは `before_sha256` だけ。原文は `before_path` のアクセスを制限した保存先に残す。`before_disclosable` を見る）。"""

    scope: Scope
    change: str
    expected: str
    before_path: str
    before_sha256: str
    permission_url: str
    before_json: str = ""


class Applied(NamedTuple):
    """結果に書く欄。`source` は `applied`（NDF が書き込んだ）か `observed`（変更後の状態の観測）。"""

    scope: Scope
    change: str
    permission_url: str
    route: str
    before_path: str
    applied_at: str
    source: str


def ruleset_digest(value: Any, chars: int = 16) -> str:
    """キーを並べ替えた JSON の SHA-256 の先頭 `chars` 桁。"""
    return sha256_of(value, chars)


def rules_hash(rules: Sequence[dict]) -> str:
    """規則の配列の SHA-256 の全桁（変更後の規則との期待値の比較用）。"""
    return ruleset_digest(list(rules), 64)


def _scope_key(scope: Scope) -> list:
    """同じルールセットを指す値。組織のルールセットは対象のリポジトリによらない。"""
    return ["org", scope.org.lower(), scope.ruleset_id] if scope.org else ["repo", scope.repo.lower(), scope.ruleset_id]


def _as_set(value: Any) -> Any:
    """適用範囲の中の文字列だけの配列（リポジトリ・ブランチ・パターン）は集合として扱い、並びを昇順にそろえる。"""
    if isinstance(value, Mapping):
        return {k: _as_set(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return sorted(value) if all(isinstance(v, str) for v in value) else [_as_set(v) for v in value]
    return value


def _resolved(scope: Scope, reach: Any) -> dict:
    """全部を解決できた適用範囲を、ハッシュに入れる形にする。型が違う・`complete` が偽・条件か適用先が無い・
    適用先のリポジトリかブランチに空や文字列でない値がある・リポジトリのブランチを読んでいない（`None`）なら `UnresolvedReach`。
    リポジトリのルールセット（`scope.org` が無い）では、適用先は `scope.repo` の 1 件だけで、それ以外なら `UnresolvedReach`。
    読み終えて当たるブランチが無いリポジトリ（空の一覧）は受け、ハッシュに入れる（当たるブランチが後でできれば別の値になる）。"""
    if not isinstance(reach, RulesetReach) or reach.complete is not True or not isinstance(reach.conditions, Mapping):
        raise UnresolvedReach("適用範囲を全部は解決できていない")
    branches = reach.branches
    if not isinstance(branches, Mapping) or not branches or not all(isinstance(r, str) and r for r in branches):
        raise UnresolvedReach("適用先のリポジトリを全部は解決できていない")
    if scope.org is None and [r.lower() for r in branches] != [scope.repo.lower()]:
        raise UnresolvedReach("リポジトリのルールセットの適用先が、対象のリポジトリ 1 件と一致しない")
    for names in branches.values():
        if not isinstance(names, (list, tuple)) or not all(isinstance(b, str) and b for b in names):
            raise UnresolvedReach("適用先のブランチを全部は解決できていない")
    return _as_set({CONDITIONS: dict(reach.conditions), "branches": {r: list(b) for r, b in branches.items()}})


def reach_digest(scope: Scope, reach: Any) -> str:
    """実際の適用範囲（適用条件と、リポジトリごとに解決したブランチ）のハッシュ（16 桁）。提示に書く。
    文字列だけの配列は集合として並びをそろえるので、列挙の順が変わっても同じ値になる。解決できていない・リポジトリのルールセットで
    適用先が対象のリポジトリ 1 件でなければ `UnresolvedReach`。"""
    return ruleset_digest(_resolved(scope, reach))


def change_id(scope: Scope, current: Sequence[dict], added: Sequence[dict], reach: Any, removed: Sequence[dict] = ()) -> str:
    """変更の識別子（16 桁）。対象と今の規則・足す規則・実際の適用範囲・外すチェックのハッシュを連結して、もう一度ハッシュを取る。
    提示の時と適用の直前に同じ `reach` を読んで再計算するので、規則が同じでも適用範囲が変わっていれば許可と一致しない。
    `reach` を全部は解決できていなければ（`RulesetReach` でない・`complete` が偽など）、またリポジトリのルールセットで適用先が
    `scope.repo` の 1 件でなければ、ハッシュにせず `UnresolvedReach` を投げる。"""
    parts = [
        ruleset_digest([_scope_key(scope), list(current)], 64),
        *(ruleset_digest(v, 64) for v in (list(added), _resolved(scope, reach), list(removed))),
    ]
    return ruleset_digest("".join(parts))


def presentation_hash(body: str) -> str:
    """提示のコメントの本文の SHA-256（全桁）。回答はこれを持つ。"""
    return ruleset_digest(body, 64)


def _flat_text(value: object) -> str:
    """値を 1 行にする。改行で別の欄を偽造できないようにする（書く側と読む側の行の区切りを同じにする）。"""
    return re.sub(r"\s+", " ", str(value)).strip()


def _code_span(value: Any) -> str:
    """値を 1 行のまま可逆に、Markdown として解釈されない形で書く（コードスパンに入れた JSON）。`Record.lossless`・`Record.data` で戻せる。
    コードスパンの中では、`*`・`_`・`[]`・`<>`・`@`・`:`・`$` などが解釈されない。コードスパンを閉じる `` ` ``、行の区切りになる文字、
    HTML の表示で潰れる連続した空白は、JSON の `\\uXXXX` に書き換える。"""
    text = canonical_json(value)
    text = re.sub(r"[`\x85\u2028\u2029]", lambda m: f"\\u{ord(m.group()):04x}", text)
    return "`" + re.sub(r"  +", lambda m: " " + "\\u0020" * (len(m.group()) - 1), text) + "`"


def _scope_lines(scope: Scope) -> list[str]:
    return [
        f"{REPO}: {_code_span(scope.repo)}",
        f"{ORG}: {_code_span(scope.org) if scope.org else _NONE}",
        f"{RULESET}: {int(scope.ruleset_id)}",
    ]


def _body(mark: str, title: str, lines: Sequence[str], tail: str = "") -> str:
    return f"{mark}\n## {title}\n\n" + "\n".join(lines) + "\n" + tail


def _iso_time(value: str) -> Optional[str]:
    """時差付きの日時を、秒までの ISO 8601（`2026-12-02T10:00:00+09:00`）にする。日時でない・時差が無ければ `None`。"""
    try:
        at = datetime.fromisoformat(value)
    except (TypeError, ValueError):  # noqa: NDF401 ネットワーク: GitHub から読んだ日時の形が違えば None で返し、その回答を数えない
        return None
    return at.isoformat(timespec="seconds") if at.tzinfo is not None else None


# 固定先を開示できないときに、固定先の欄と足す規則の `workflows` の項目へ書く値。名前・パス・SHA・ID と名前のハッシュのどれも
# 持たない（推測できる名前はハッシュから当てられる）。固定先を含む更新の全体は変更の識別子（`change_id`）が縛る
HIDDEN_PIN = "組織内の非公開のリポジトリ（名前・パス・SHA は伏せる。更新の全体は変更の識別子が縛る）"


def pin_repo_hidden(label: str) -> bool:
    """提示の固定先のリポジトリが、固定先を伏せた形か。"""
    return label == HIDDEN_PIN


def render_presentation(shown: Shown) -> str:
    """提示のコメントの本文（変更・対象・適用範囲・足す規則・外すチェック・影響・固定先）。外部から得た値は `_code_span` で書く。
    外すチェックは変更 C の差分で、取り外すチェックの名前と発行元を書く。本文のハッシュが許可に結び付くので、これらも許可の対象に入る。"""
    if (shown.kind == "C") != bool(shown.removed):
        raise ValueError("外すチェックは変更 C にだけ書く（C では空にできない）")
    lines = [
        f"{CHANGE}: {_flat_text(shown.change)}",
        f"{KIND}: {_flat_text(shown.kind)}",
        *_scope_lines(shown.scope),
        f"{BASE}: {_code_span(shown.base)}",
        f"{REACH}: {reach_digest(shown.scope, shown.reach)}",
    ]
    pinned = bool(shown.workflow_repo or shown.workflow_path or shown.workflow_sha)
    if pinned and not shown.disclose_pin:
        lines.append(f"{PIN_REPO}: {_code_span(HIDDEN_PIN)}")
    elif pinned:
        lines += [
            f"{PIN_REPO}: {_code_span(shown.workflow_repo)}",
            f"{PIN_PATH}: {_code_span(shown.workflow_path)}",
            f"{PIN_SHA}: {_code_span(shown.workflow_sha)}",
        ]
    lines += [
        f"{IMPACT}: {_code_span(shown.impact)}",
        f"{ADDED_RULES}: {_code_span(list(shown.added))}",
        f"{REMOVED}: {_code_span(list(shown.removed))}",
    ]
    return _body(PRESENTATION_MARK, "ルールセット変更の提示", lines)


def approval_statement(shown_hash: str, change: str, scope: Scope, by: str) -> str:
    """会話での許可に必要な承認の文（1 行）。承認者が提示のハッシュ・識別子・対象を挙げて許可したことを表す。
    AI は提示を書いた後、この文を承認者に示し、承認者が返した文を `Given` の抜粋にする。"""
    target = " ".join(str(x) for x in _scope_key(scope))
    return _flat_text(f"{by} は提示 {shown_hash} の変更 {change}（対象 {target}）を許可する")


def _approves_current(original: str, statement: str) -> bool:
    """会話の回答の原文が、今の提示への承認の文そのものか。原文の空白（改行の折り返しを含む）は 1 つの空白として比べ、前後の空白は除く。
    部分一致では受けない: 承認の文を引用して拒否した回答・条件を足した回答・別の提示の文を含む回答から、許可を作らないため。"""
    return _flat_text(original) == statement


def render_permission(given: Given) -> str:
    """回答のコメントの本文。経路に合う証跡の欄を書く。`chat` は承認の文と日時だけを抜粋として載せ、原文のハッシュを添える。
    `chat` の原文（`given.original`）が、空白をそろえて今の提示への承認の文と一致しなければ `ValueError`
    （前後に別の文がある回答・前の提示への回答をうっかり渡しても記録を作らない）。原文のハッシュは、その原文の UTF-8 の SHA-256 である。
    `chat` の日時は解析して秒までの ISO 8601 で書く。日時でない・時差の無い値は `ValueError`。"""
    lines = [
        f"{SHOWN_HASH}: {_flat_text(given.shown_hash)}",
        f"{ID}: {_flat_text(given.change)}",
        *_scope_lines(given.scope),
        f"{ROUTE}: {_flat_text(given.route)}",
        f"{BY}: {_code_span(given.by)}",
    ]
    if given.evidence:
        lines.append(f"{EVIDENCE}: {_flat_text(given.evidence)}")
    if given.route == CHAT:
        statement = approval_statement(given.shown_hash, given.change, given.scope, given.by)
        if not _approves_current(given.original, statement):
            raise ValueError(
                "会話の回答が今の提示の承認の文と一致しない（前後の文・否定や条件・別の提示の文を含む回答は許可にしない）。"
                f"利用者に、承認の文だけを返してもらう: {statement}"
            )
        at = _iso_time(given.answered_at)
        if at is None:
            raise ValueError("回答の日時は時差付きの日時で渡す")
        lines += [
            f"{QUOTE}: {_code_span(statement + chr(10) + at)}",
            f"{QUOTE_SHA}: {hashlib.sha256(given.original.encode()).hexdigest()}",
        ]
    return _body(PERMISSION_MARK, "ルールセット変更の許可", lines)


def ruleset_store_dir(scope: Scope) -> str:
    """対象ごとの手元の保存先（`ndf-var` の下の `queue-setup/<リポジトリまたは組織>/<ルールセット ID>`）。会話の回答の原文と
    変更前の JSON を置く。コメントには、この相対パスだけを載せる（手元の絶対パスを公開先へ出さない）。"""
    owner = scope.org if scope.org else scope.repo.replace("/", "_")
    return f"queue-setup/{owner}/{int(scope.ruleset_id)}"


def before_disclosable(scope: Scope, repo_private: Optional[bool]) -> bool:
    """変更前の JSON の原文をコメントへ載せてよいか。リポジトリのルールセットを、非公開と確かめたリポジトリのコメントへ書くときだけ真。
    組織のルールセット（公開されていない適用条件や資源 ID を含み得る）・公開のリポジトリ・公開範囲が不明（`None`）は偽で、ハッシュだけを載せる。"""
    return scope.org is None and repo_private is True


def render_ruleset_intent(intent: Intent, may_disclose: bool = False) -> str:
    """適用の意図のコメントの本文。変更前の JSON は、渡され、かつ `may_disclose`（`before_disclosable` の結果）が真のときだけ
    折りたたみで載せる。既定は載せない（公開先・公開範囲が不明な書き先ではハッシュだけ。原文は `before_path` の保存先に残す）。"""
    lines = [
        f"{ID}: {_flat_text(intent.change)}",
        *_scope_lines(intent.scope),
        f"{EXPECTED}: {_flat_text(intent.expected)}",
        f"{BEFORE_PATH}: {_flat_text(intent.before_path)}",
        f"{BEFORE_SHA}: {_flat_text(intent.before_sha256)}",
        f"{PERMISSION}: {_flat_text(intent.permission_url)}",
    ]
    tail = (
        f"\n<details>\n<summary>変更前の JSON</summary>\n\n```json\n{intent.before_json}\n```\n\n</details>\n"
        if intent.before_json and may_disclose
        else ""
    )
    return _body(INTENT_MARK, "ルールセット変更の意図", lines, tail)


def render_applied(applied: Applied) -> str:
    """結果のコメントの本文。"""
    lines = [
        f"{ID}: {_flat_text(applied.change)}",
        *_scope_lines(applied.scope),
        f"{PERMISSION}: {_flat_text(applied.permission_url)}",
        f"{ROUTE}: {_flat_text(applied.route)}",
        f"{BEFORE_PATH}: {_flat_text(applied.before_path)}",
        f"{APPLIED_AT}: {_flat_text(applied.applied_at)}",
        f"{SOURCE}: {_flat_text(applied.source)}",
    ]
    return _body(APPLIED_MARK, "ルールセット変更の結果", lines)


def parse_ruleset_record(body: str, mark: str) -> Optional[Record]:
    """マーカー `mark` で始まる本文を行ごとに読む。先頭がマーカーでない（手で書かれた・他の記録を引用した）・必須の欄が無い・
    値が空なら `None`。同じ見出しは最初の行を使う。"""
    lines = body.splitlines()
    if not lines or lines[0].strip() != mark:
        return None
    fields: dict[str, str] = {}
    for line in lines[1:]:
        head, sep, value = line.partition(": ")
        if sep and head in _ALL_HEADS and head not in fields:
            fields[head] = value.strip()
    if any(not fields.get(name) for name in _REQUIRED[mark]):
        return None
    return Record(fields)


_ALL_HEADS = frozenset(
    (CHANGE, KIND, REPO, ORG, RULESET, BASE, IMPACT, ADDED_RULES, PIN_REPO, PIN_PATH, PIN_SHA, SHOWN_HASH, ID, ROUTE, BY, EVIDENCE, QUOTE)
    + (QUOTE_SHA, REACH, REMOVED)
    + (EXPECTED, BEFORE_PATH, BEFORE_SHA, PERMISSION, APPLIED_AT, SOURCE)
)


def record_scope(record: Record) -> Optional[Scope]:
    """記録の対象。ルールセットの ID が整数でなければ `None`。"""
    f = record.fields
    rid = f[RULESET] if RULESET in f else ""
    if not (rid.isascii() and rid.isdigit()):
        return None
    org = _NONE if record.raw(ORG) in ("", _NONE) else record.lossless(ORG)
    try:
        number: Optional[int] = int(rid)
    except ValueError:  # 桁数が整数変換の上限を超えた
        number = None
    if number is None:
        return None
    return Scope(record.lossless(REPO), None if org == _NONE else org, number)


def _same_target(record: Record, scope: Scope) -> bool:
    got = record_scope(record)
    return got is not None and _scope_key(got) == _scope_key(scope)


def _unedited(c: CommentEdit) -> bool:
    return c.last_edited_at is None and not c.includes_created_edit


_SHA256 = re.compile(r"[0-9a-f]{64}")
_GATES = (DESIGN_GATE, RELEASE_GATE)


def _evidenced(record: Record, shown_hash: str, change: str, scope: Scope) -> bool:
    """経路に合う証跡の形があるか。ゲートは `evidence` だけ（中身の確認は `trusted_permission` の `verify_evidence`）。
    `chat` は、承認者本人が提示のハッシュ・識別子・対象を挙げた承認の文と日時の 2 行だけの抜粋と、回答の全文のハッシュを持つもの。
    空白だけの回答・承認の文でない回答・別の提示や対象への許可は、抜粋が承認の文と一致しないので数えない。
    2 行目は `render_permission` が書く形式（秒までの時差付き ISO 8601）の日時でなければ数えない。"""
    f = record.fields
    route, evidence = f.get(ROUTE), f.get(EVIDENCE)
    if route in _GATES:
        return bool(evidence) and QUOTE not in f
    excerpt = record.data(QUOTE)
    if route != CHAT or not isinstance(excerpt, str) or evidence or not _SHA256.fullmatch(record.raw(QUOTE_SHA)):
        return False
    lines = excerpt.split("\n")
    return (
        len(lines) == 2
        and lines[0] == approval_statement(shown_hash, change, scope, record.lossless(BY))
        and _iso_time(lines[1]) == lines[1]
    )


def _with_comment(c: CommentEdit, rec: Record) -> Record:
    return Record(rec.fields, c.comment_id, c.author, c.url)


def _newest(found: list[tuple[CommentEdit, Record]]) -> Optional[Record]:
    if not found:
        return None
    return _with_comment(*max(found, key=lambda pair: pair[0].comment_id))


def trusted_permission(
    comments: Sequence[CommentEdit],
    shown_hash: str,
    change: str,
    scope: Scope,
    is_admin: Callable[[str], bool],
    verify_evidence: Optional[Callable[[str, str, str, str, Scope, Answer], bool]] = None,
) -> Optional[Record]:
    """提示のハッシュ・識別子・対象が一致し、書き手と承認者（回答した人）がともに管理者で、編集されていない回答のうち最も新しいもの。
    `is_admin` はアカウントで判定する。新しい順に判定して最初の有効なもので終え、同じアカウントの判定は使い回す（組織向けの照会は API 呼び出しになるため）。

    会話（`chat`）の回答は承認の文（`approval_statement`）で判定する。ゲートの回答は `verify_evidence(証跡の URL, 承認者, 提示のハッシュ,
    識別子, 対象, 回答)` が真のものだけを数える。`回答`（`Answer`）は判定中の回答コメントの ID・URL・作成時刻・経路で、同じ証跡を指す
    回答が複数あっても区別できる。呼び手は、証跡がその回答の作成時刻より前からある人の承認の記録で、経路に合う記録であり、承認者本人が
    提示のハッシュか識別子と対象を含めて承認していることを読んで確認する。渡さなければ、また回答の作成時刻が無ければ、ゲートの回答は数えない。
    確かめられない範囲: 承認の文を返したのが実際に人であること（会話の記録は AI が書くため）。この層は、文の内容と、承認者・書き手の権限までを確かめる。"""
    candidates = []
    for c in comments:
        rec = parse_ruleset_record(c.body, PERMISSION_MARK) if _unedited(c) else None
        if rec is None or rec.fields[SHOWN_HASH] != shown_hash or rec.fields[ID] != change:
            continue
        if _same_target(rec, scope) and _evidenced(rec, shown_hash, change, scope):
            candidates.append((c, rec))
    admin: dict[str, bool] = {}

    def admin_of(login: str) -> bool:
        if login not in admin:
            admin[login] = is_admin(login)
        return admin[login]

    for c, rec in sorted(candidates, key=lambda pair: pair[0].comment_id, reverse=True):
        by = rec.lossless(BY)
        if not (admin_of(c.author) and admin_of(by)):
            continue
        route = rec.fields[ROUTE]
        if route in _GATES:
            if not (verify_evidence and c.created_at):
                continue
            answer = Answer(c.comment_id, c.url, c.created_at, route)
            if not verify_evidence(rec.fields[EVIDENCE], by, shown_hash, change, scope, answer):
                continue
        return _with_comment(c, rec)
    return None


def trusted_record(
    comments: Sequence[CommentEdit], mark: str, viewer_id: int, change: str, scope: Scope, permission_url: str
) -> Optional[Record]:
    """意図・結果のコメントのうち、実行アカウント（`viewer_id`）が書いた・未編集・対象と識別子と許可の URL が一致するもの。"""
    if mark not in (INTENT_MARK, APPLIED_MARK):
        return None
    found = []
    for c in comments:
        rec = parse_ruleset_record(c.body, mark) if c.author_id == viewer_id and _unedited(c) else None
        if rec is not None and rec.fields[ID] == change and rec.fields[PERMISSION] == permission_url and _same_target(rec, scope):
            found.append((c, rec))
    return _newest(found)
