"""ルールセット変更の許可の記録（提示・許可・意図・結果）の書式・識別子・信用の判定（#5099 の決定 4）。

GitHub へつながない純粋な層である。`ndf ci queue-setup` が、ルールセットを変える前に「利用者が見た変更」と「適用する変更」を
結び付けるために使う。記録の行の形（`見出し: 値`）は `core.merge_approval` と同じにする。

- 変更の識別子（`change_id`）: 対象のルールセットの今の規則と、足す規則から作る。今の規則が変わると別の値になる
- 提示のハッシュ（`presentation_hash`）: 提示のコメントの本文の SHA-256。回答がそれを持つので、利用者が見た差分に結び付く
- 信用の判定（`trusted_permission`・`trusted_record`）: 編集されていない（`lastEditedAt` が無く `includesCreatedEdit` が偽）
  ・書き手が管理者（許可）か実行アカウント（意図・結果）・提示のハッシュ・識別子・対象が一致する記録だけを数える
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.core.canonical_digest import sha256_of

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
SHOWN_HASH, ID, ROUTE, BY, EVIDENCE, QUOTE = "提示のハッシュ", "識別子", "経路", "回答した人", "証跡", "回答の原文"
EXPECTED, BEFORE_PATH, BEFORE_SHA, PERMISSION = "期待値のハッシュ", "変更前の保存先", "変更前のハッシュ", "許可"
APPLIED_AT, SOURCE = "適用の時刻", "結果の種類"

_NONE = "-"
# 記録の種類ごとの、無いと読めない欄
_REQUIRED = {
    PRESENTATION_MARK: (CHANGE, KIND, REPO, ORG, RULESET, ADDED_RULES),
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
    """GraphQL で読んだコメント。`last_edited_at` が `None` で `includes_created_edit` が偽のものだけが編集されていない。"""

    comment_id: int
    author: str
    author_id: int
    body: str
    url: str
    last_edited_at: Optional[str]
    includes_created_edit: bool


class Record(NamedTuple):
    """読んだ記録。`fields` は見出しから値への写し。`comment_id`・`author`・`url` は信用の判定を通ったコメントのもの。"""

    fields: Mapping[str, str]
    comment_id: int = 0
    author: str = ""
    url: str = ""

    def lossless(self, head: str) -> str:
        """`_lossless` で書いた欄（固定先のパス・回答の原文）を原文へ戻す。JSON の文字列でなければ書かれた値のまま返す。"""
        raw = self.fields[head] if head in self.fields else ""
        val = _decoded(raw)
        return raw if val is None else val


def _decoded(raw: str) -> Optional[str]:
    """`_lossless` で書いた値を最後まで復号できれば原文、できなければ `None`。"""
    if not raw.startswith(
        '"'
    ):  # 配列・オブジェクトは復号へ渡さない（入れ子の深い値の `RecursionError` を避ける）。文字列の構文は `json.loads` が確かめる
        return None
    try:
        val = json.loads(raw)
    except ValueError:
        val = None
    return val if isinstance(val, str) else None


class Shown(NamedTuple):
    """提示に書く欄。`kind` は変更 A・B・C。固定先（B のとき）は 3 つ組で、無ければ空。"""

    scope: Scope
    change: str
    kind: str
    added: Sequence[dict]
    impact: str
    base: str
    workflow_repo: str = ""
    workflow_path: str = ""
    workflow_sha: str = ""


class Given(NamedTuple):
    """回答に書く欄。`design_gate`・`release_gate` は `evidence`（人の承認の証跡の URL）、`chat` は `quote`（回答の原文と日時）を持つ。"""

    shown_hash: str
    change: str
    scope: Scope
    route: str
    by: str
    evidence: str = ""
    quote: str = ""


class Intent(NamedTuple):
    """適用の意図に書く欄。`before_json` はコメントへ載せられるときだけ持つ（上限を超えるときは `before_sha256` だけ）。"""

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


def change_id(scope: Scope, current: Sequence[dict], added: Sequence[dict]) -> str:
    """変更の識別子（16 桁）。対象と今の規則のハッシュ・足す規則のハッシュを連結して、もう一度ハッシュを取る。"""
    return ruleset_digest(ruleset_digest([_scope_key(scope), list(current)], 64) + ruleset_digest(list(added), 64))


def presentation_hash(body: str) -> str:
    """提示のコメントの本文の SHA-256（全桁）。回答はこれを持つ。"""
    return ruleset_digest(body, 64)


def _flat_text(value: object) -> str:
    """値を 1 行にする。改行で別の欄を偽造できないようにする（書く側と読む側の行の区切りを同じにする）。"""
    return re.sub(r"\s+", " ", str(value)).strip()


def _lossless(value: object) -> str:
    """値を 1 行のまま可逆に書く（JSON の文字列）。改行・連続する空白を保ち、`Record.lossless` で原文へ戻せる。"""
    text = json.dumps(str(value), ensure_ascii=False)
    # `splitlines()`（読み手の行境界）が切る文字のうち、JSON が書き換えないもの（U+0085・U+2028・U+2029）も書き換える
    return re.sub("[\x85\u2028\u2029]", lambda m: f"\\u{ord(m.group()):04x}", text)


def _scope_lines(scope: Scope) -> list[str]:
    return [
        f"{REPO}: {_flat_text(scope.repo)}",
        f"{ORG}: {_flat_text(scope.org) if scope.org else _NONE}",
        f"{RULESET}: {int(scope.ruleset_id)}",
    ]


def _body(mark: str, title: str, lines: Sequence[str], tail: str = "") -> str:
    return f"{mark}\n## {title}\n\n" + "\n".join(lines) + "\n" + tail


def render_presentation(shown: Shown) -> str:
    """提示のコメントの本文（変更・対象・足す規則・影響・固定先）。"""
    lines = [
        f"{CHANGE}: {_flat_text(shown.change)}",
        f"{KIND}: {_flat_text(shown.kind)}",
        *_scope_lines(shown.scope),
        f"{BASE}: {_flat_text(shown.base)}",
    ]
    if shown.workflow_repo or shown.workflow_path or shown.workflow_sha:
        lines += [
            f"{PIN_REPO}: {_flat_text(shown.workflow_repo)}",
            f"{PIN_PATH}: {_lossless(shown.workflow_path)}",
            f"{PIN_SHA}: {_flat_text(shown.workflow_sha)}",
        ]
    lines += [
        f"{IMPACT}: {_flat_text(shown.impact)}",
        f"{ADDED_RULES}: {json.dumps(list(shown.added), sort_keys=True, ensure_ascii=False)}",
    ]
    return _body(PRESENTATION_MARK, "ルールセット変更の提示", lines)


def render_permission(given: Given) -> str:
    """回答のコメントの本文。経路に合う証跡の欄（`evidence` か `quote`）を書く。"""
    lines = [
        f"{SHOWN_HASH}: {_flat_text(given.shown_hash)}",
        f"{ID}: {_flat_text(given.change)}",
        *_scope_lines(given.scope),
        f"{ROUTE}: {_flat_text(given.route)}",
        f"{BY}: {_flat_text(given.by)}",
    ]
    if given.evidence:
        lines.append(f"{EVIDENCE}: {_flat_text(given.evidence)}")
    if given.quote:
        lines.append(f"{QUOTE}: {_lossless(given.quote)}")
    return _body(PERMISSION_MARK, "ルールセット変更の許可", lines)


def render_ruleset_intent(intent: Intent) -> str:
    """適用の意図のコメントの本文。変更前の JSON は、渡されたときだけ折りたたみで載せる。"""
    lines = [
        f"{ID}: {_flat_text(intent.change)}",
        *_scope_lines(intent.scope),
        f"{EXPECTED}: {_flat_text(intent.expected)}",
        f"{BEFORE_PATH}: {_flat_text(intent.before_path)}",
        f"{BEFORE_SHA}: {_flat_text(intent.before_sha256)}",
        f"{PERMISSION}: {_flat_text(intent.permission_url)}",
    ]
    tail = (
        f"\n<details>\n<summary>変更前の JSON</summary>\n\n```json\n{intent.before_json}\n```\n\n</details>\n" if intent.before_json else ""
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
    + (EXPECTED, BEFORE_PATH, BEFORE_SHA, PERMISSION, APPLIED_AT, SOURCE)
)


def record_scope(record: Record) -> Optional[Scope]:
    """記録の対象。ルールセットの ID が整数でなければ `None`。"""
    f = record.fields
    rid = f[RULESET] if RULESET in f else ""
    if not (rid.isascii() and rid.isdigit()):
        return None
    org = f[ORG] if ORG in f else _NONE
    try:
        number: Optional[int] = int(rid)
    except ValueError:  # 桁数が整数変換の上限を超えた
        number = None
    if number is None:
        return None
    return Scope(f[REPO] if REPO in f else "", None if org == _NONE else org, number)


def _same_target(record: Record, scope: Scope) -> bool:
    got = record_scope(record)
    return got is not None and _scope_key(got) == _scope_key(scope)


def _unedited(c: CommentEdit) -> bool:
    return c.last_edited_at is None and not c.includes_created_edit


def _evidenced(record: Record) -> bool:
    """経路に合う証跡があるか。ゲートは `evidence` だけ、`chat` は `quote` だけ（両方は不可）。"""
    f = record.fields
    route, evidence, quote = f.get(ROUTE), f.get(EVIDENCE), f.get(QUOTE)
    if route in (DESIGN_GATE, RELEASE_GATE):
        return bool(evidence) and not quote
    return route == CHAT and quote is not None and bool(_decoded(quote)) and not evidence


def _with_comment(c: CommentEdit, rec: Record) -> Record:
    return Record(rec.fields, c.comment_id, c.author, c.url)


def _newest(found: list[tuple[CommentEdit, Record]]) -> Optional[Record]:
    if not found:
        return None
    return _with_comment(*max(found, key=lambda pair: pair[0].comment_id))


def trusted_permission(
    comments: Sequence[CommentEdit], shown_hash: str, change: str, scope: Scope, is_admin: Callable[[str], bool]
) -> Optional[Record]:
    """提示のハッシュ・識別子・対象が一致し、書き手が管理者で、編集されていない回答のうち最も新しいもの。
    `is_admin` はコメントの書き手のアカウントで判定する（回答の本文の「回答した人」は見ない）。
    新しい順に判定して最初の有効なもので終える。同じ書き手の判定は使い回す（組織向けの照会は API 呼び出しになるため）。"""
    candidates = []
    for c in comments:
        rec = parse_ruleset_record(c.body, PERMISSION_MARK) if _unedited(c) else None
        if rec is None or rec.fields[SHOWN_HASH] != shown_hash or rec.fields[ID] != change:
            continue
        if _same_target(rec, scope) and _evidenced(rec):
            candidates.append((c, rec))
    admin: dict[str, bool] = {}
    for c, rec in sorted(candidates, key=lambda pair: pair[0].comment_id, reverse=True):
        if c.author not in admin:
            admin[c.author] = is_admin(c.author)
        if admin[c.author]:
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
