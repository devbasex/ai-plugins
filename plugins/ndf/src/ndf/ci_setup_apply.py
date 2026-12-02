"""`ndf ci queue-setup --apply`: 利用者が許可したルールセットの変更を書き込む（#5099 の決定 4。受け入れ条件 3・4・5）。

信用できる許可の記録（`rp.trusted_permission`）があり、変更の識別子が今のルールセットから計算し直した値と同じときだけ書き込む。
順序は打ち直しの突き合わせ（手順 0）・許可の確かめ（1）・空の差分（2）・B の条件の確かめ直し（3）・変更前の保存（4）・意図の記録（5）・
書き込み（6）・書き込みの後の読み直し（7）・結果の記録（8）である。手順 6 より前で止まれば書き込みは送らない。書き込みの後に失敗しても、
同じ `--apply` を打ち直せば、意図の期待値と今の規則を比べて書き込みを送らずに結果だけを書く。

読み取り・提示・回答の部品は `ci_setup` が持ち、このモジュールはそれを使う（`ci_setup` からは import しない）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from typing import NamedTuple, Optional

from ndf import ci_setup as setup
from ndf import contracts
from ndf.adapters import github_rules
from ndf.adapters.github import GitHub, GitHubError
from ndf.ci_queue import TOOL
from ndf.contracts import result
from ndf.core import places
from ndf.core import ruleset_permission as rp
from ndf.core.ruleset_permission import APPLIED

# 結果の種類（`outputs.applied.source`）。`applied` は NDF が書き込んで確かめた、`observed` は打ち直しで変更後の状態を観測した
_, OBSERVED = contracts.schema_enum(contracts.schema_path("result"), "/$defs/outputs/properties/applied/properties/source")
# 変更前の JSON を意図のコメントへ載せる上限の文字数（GitHub のコメントの上限 65536 文字から、ほかの欄の分を引いた値）
_INLINE_LIMIT = 60000
_RECORD_MARKS = (rp.PERMISSION_MARK, rp.INTENT_MARK, rp.APPLIED_MARK)


class Saved(NamedTuple):
    """保存した変更前の JSON。`inline` は意図のコメントへ載せる原文（載せないときは空）、`sha256` は原文の SHA-256。"""

    path: str
    inline: str
    sha256: str


class Run(NamedTuple):
    """1 回の適用の文脈。`on` は記録を書く PR か Issue、`perm` は信用できる許可の記録、`again` は同じ適用を打ち直すコマンド。"""

    hub: GitHub
    on: int
    scope: rp.Scope
    change: str
    perm: rp.Record
    again: dict


def _same_scope(a: Optional[rp.Scope], b: Optional[rp.Scope]) -> bool:
    if a is None or b is None:
        return False
    return (a.repo.lower(), str(a.org).lower(), a.ruleset_id) == (b.repo.lower(), str(b.org).lower(), b.ruleset_id)


def _aware_time(value: object) -> Optional[datetime]:
    """時差付きの日時。日時でない・時差が無ければ None。"""
    if not isinstance(value, str):
        return None
    try:
        got = datetime.fromisoformat(value)
    except ValueError:  # noqa: NDF401 ネットワーク: GitHub が返した日時でない値は、前後を決められないとして呼び手が数えない
        return None
    return got if got.tzinfo is not None else None


def _evidence_checker(hub: GitHub) -> Callable[[str, str, str, str, rp.Scope, rp.Answer], bool]:
    """ゲートの回答の証跡を読んで確かめる（`rp.trusted_permission` の `verify_evidence`）。証跡は PR か Issue のコメントの URL で、
    回答より前に書かれ、本文に承認者・提示のハッシュか識別子・対象（組織のルールセットは組織、リポジトリのルールセットはリポジトリ）を
    含むものだけを数える。読めない・形が違う証跡は数えない。"""

    def verify(url: str, by: str, shown_hash: str, change: str, scope: rp.Scope, answer: rp.Answer) -> bool:
        m, comment = setup._ON_URL.match(url.strip()), setup._ON_COMMENT.search(url.strip())
        if m is None or comment is None or int(comment["comment"]) == answer.comment_id or not by:
            return False
        try:
            raw = setup._sibling(hub, m["repo"]).comment(int(comment["comment"]))
        except GitHubError:  # noqa: NDF401 ネットワーク: 読めない証跡はゲートの回答として数えない
            return False
        if not isinstance(raw, dict) or not isinstance(raw.get("body"), str):
            return False
        body, made, answered = raw["body"], _aware_time(raw.get("created_at")), _aware_time(answer.created_at)
        named = str(scope.org if scope.org else scope.repo).lower() in body.lower()
        return (
            made is not None
            and answered is not None
            and made < answered
            and by in body
            and named
            and (shown_hash in body or change in body)
        )

    return verify


def _apply_records(hub: GitHub, on: int, since: Optional[str]) -> list[rp.CommentEdit]:
    """`on` の、`since`（提示の作成時刻。無ければ全部）より後の許可・意図・結果のコメント（編集の情報つき）。読み切れなければ、
    許可が無いとは言えないので、何も書かずに `github` で止まる。"""
    try:
        listed = github_rules.comments_since(hub, on, since) if since is not None else github_rules.comments_since(hub, on)
        rows = [c for c in listed if str(c.get("body")).startswith(_RECORD_MARKS)]
        return [rp.CommentEdit(**e) for e in github_rules.comment_edits_of(hub, rows)]
    except GitHubError as exc:
        raise setup.Stop("github", f"{hub.repo}#{on} の許可と適用の記録を読み切れないので、ルールセットを書かない（{exc}）") from None


def _trusted_permission(hub: GitHub, rows: Sequence[rp.CommentEdit], shown_hash: str, change: str, scope: rp.Scope) -> Optional[rp.Record]:
    """信用できる許可の記録（`rp.trusted_permission`。書き手と承認者がルールセットの管理者か、ゲートの証跡を読んで確かめる）。"""
    sib = setup._sibling(hub, scope.repo)
    try:
        return rp.trusted_permission(
            rows, shown_hash, change, scope, lambda login: github_rules.is_admin(sib, scope, login), _evidence_checker(hub)
        )
    except GitHubError as exc:
        raise setup.Stop("github", f"許可を書いた人と承認者の権限を読めない（{exc}）。ルールセットは変えていない") from None


def _applied_result(change: str, source: str, url: str, before: str) -> dict:
    note = "（書き込みを NDF が確かめた結果ではなく、変更後の状態の観測）" if source == OBSERVED else ""
    summary = f"変更 {change} をルールセットへ適用した{note}。結果は {url}、変更前の JSON は {before}"
    outputs = {"applied": {"change": change, "source": source, "record": url, "before": before}}
    return result.result(TOOL, result.OK, summary, outputs=outputs)


def _record_applied(run: Run, before: str, source: str) -> dict:
    """結果のコメントを書き、`outputs.applied` を返す。書けなければ `transient`（打ち直しは書き込みを送らず、結果だけを書く）。"""
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    body = rp.render_applied(rp.Applied(run.scope, run.change, run.perm.url, run.perm.raw(rp.ROUTE), before, at, source))
    try:
        made = setup._post_unchanged(run.hub, run.on, body, "結果")
    except GitHubError as exc:
        detail = f"ルールセットは変えたが、結果のコメントを書けない（{exc}）。同じ --apply で結果だけを書く"
        raise setup.Stop("transient", detail, run.again) from None
    return _applied_result(run.change, source, made.url, before)


def _already_applied(run: Run, rows: Sequence[rp.CommentEdit]) -> Optional[dict]:
    """打ち直しの突き合わせ（手順 0）。信用する意図があり、今の規則のハッシュが意図の期待値と同じなら、書き込まずに結果を返す。
    結果のコメントが既にあればそれを、無ければ観測した結果（`observed`）を書く。当たらなければ None（手順 1 から行う）。"""
    viewer = run.hub.viewer().account_id
    intent = rp.trusted_record(rows, rp.INTENT_MARK, viewer, run.change, run.scope, run.perm.url)
    if intent is None or rp.rules_hash(setup._rules_of(setup._read_scope(run.hub, run.scope))) != intent.raw(rp.EXPECTED):
        return None
    before = intent.raw(rp.BEFORE_PATH)
    done = rp.trusted_record(rows, rp.APPLIED_MARK, viewer, run.change, run.scope, run.perm.url)
    if done is not None:
        return _applied_result(run.change, done.raw(rp.SOURCE), done.url, before)
    return _record_applied(run, before, OBSERVED)


def _repo_private(hub: GitHub) -> Optional[bool]:
    """書き先（`hub.repo`）が非公開か（社内は非公開でないとする）。読めなければ None（変更前の JSON をコメントへ載せない）。"""
    try:
        seen = hub.visibilities([hub.repo]).get(hub.repo)
    except GitHubError:  # noqa: NDF401 ネットワーク: 公開範囲が不明なら原文を載せない側に倒す
        return None
    return seen == "PRIVATE" if seen != "UNKNOWN" else None


def _save_before(scope: rp.Scope, change: str, ruleset: dict, disclosable: bool) -> Saved:
    """変更前の JSON を本人だけが読めるローカルのファイル（`<識別子>-before.json`）へ保存し、意図のコメントへ載せる形を返す。
    原文を載せるのは、`disclosable`（`rp.before_disclosable`）が真で、上限の文字数に収まるときだけ。保存できなければ `transient`。"""
    text = json.dumps(ruleset, ensure_ascii=False, indent=2, sort_keys=True)
    try:
        path = setup._private_file(scope, f"{change}-before.json", text)
    except (OSError, places.PlaceError) as exc:
        raise setup.Stop("transient", f"変更前のルールセットの JSON を保存できない（{exc}）。ルールセットは変えていない") from None
    inline = text if disclosable and len(text) <= _INLINE_LIMIT else ""
    return Saved(path, inline, hashlib.sha256(text.encode()).hexdigest())


def _intent(run: Run, rows: Sequence[rp.CommentEdit], intent: rp.Intent) -> str:
    """意図のコメントを書き、その URL を返す（同じ本文を前に書いていれば書き足さない）。書けなければ `transient`（書き込まない）。"""
    body = rp.render_ruleset_intent(intent, may_disclose=bool(intent.before_json))
    before = setup._same_comment(rows, run.hub.viewer().account_id, body)
    if before is not None:
        return before.url
    try:
        return setup._post_unchanged(run.hub, run.on, body, "意図").url
    except GitHubError as exc:
        raise setup.Stop("transient", f"適用の意図のコメントを書けない（{exc}）。ルールセットは変えていない", run.again) from None


def _writable(ruleset: dict) -> dict:
    """ルールセットの更新（`PUT`）が受ける項目だけ。読み取りの応答の ID・時刻・リンク・発行元は除く。"""
    return {k: ruleset[k] for k in ("name", "target", "enforcement", "bypass_actors", rp.CONDITIONS, "rules") if k in ruleset}


def _put(run: Run, body: dict) -> None:
    """書き込み（手順 6）。権限が無ければ要る権限を、GitHub が断れば応答を停止理由に書く。"""
    path = github_rules.ruleset_path(run.scope)
    try:
        github_rules.put_ruleset(run.hub, run.scope, _writable(body))
    except GitHubError as exc:
        if exc.status in (401, 403, 404):
            need = github_rules.need_of(run.scope)
            detail = f"ルールセット {path} を書き換えられない（{exc.status}）。ルールセットは変えていない。トークンに {need} の権限が要る"
            raise setup.Stop("github", f"{detail}。権限を整えてから同じ --apply を打ち直す") from None
        if exc.status == 422:
            raise setup.Stop("refused", f"GitHub がルールセット {path} の更新を断った（{exc}）。ルールセットは変えていない") from None
        raise setup.Stop(
            "transient", f"ルールセット {path} の書き込みの結果が分からない（{exc}）。同じ --apply で確かめる", run.again
        ) from None


def _write(run: Run, change: setup.Change, rows: Sequence[rp.CommentEdit]) -> dict:
    """手順 4〜8: 変更前の保存・意図の記録・書き込み・書き込みの後の読み直し・結果の記録。基準は識別子を計算したときに読んだ
    ルールセット（`change.base`）で、書き込みの本体もそこから組む（保存した古い JSON を書き戻さない）。"""
    assert change.base is not None
    body = github_rules.with_rules(change.base, change.added, change.removed)
    saved = _save_before(run.scope, run.change, change.base, rp.before_disclosable(run.scope, _repo_private(run.hub)))
    intent = rp.Intent(run.scope, run.change, rp.rules_hash(setup._rules_of(body)), saved.path, saved.sha256, run.perm.url, saved.inline)
    intent_url = _intent(run, rows, intent)
    _put(run, body)
    try:
        after = github_rules.read_ruleset(run.hub, run.scope)
    except GitHubError as exc:
        raise setup.Stop("transient", f"ルールセットを書き換えた後に読み直せない（{exc}）。同じ --apply で確かめる", run.again) from None
    if _writable(after) != _writable(body):
        where = saved.path + (f" と意図のコメント {intent_url}" if saved.inline else "")
        detail = "書き換えた後のルールセットが、足した規則のほかにも変更前と違う（別の管理者の変更と重なったおそれがある）"
        raise setup.Stop("precondition", f"{detail}。自動では戻さない。変更前の JSON は {where} にある")
    return _record_applied(run, saved.path, APPLIED)


def apply(hub: GitHub, args: argparse.Namespace) -> dict:
    """打ち直しの突き合わせ、許可の確かめ、変更前の保存、意図の記録、書き込み、書き込みの後の読み直し、結果の記録を順に行う。
    許可の記録が信用できない・識別子が今のルールセットから計算し直した値と違うときは、書き込みを送らずに `precondition` で止まる。"""
    shown, presented = setup._presentation_of(hub, args)
    target = setup.resolve_target(hub, args, shown)
    scope = rp.record_scope(shown)
    assert scope is not None
    rows = _apply_records(hub, int(args.on_number), presented.created_at)
    perm = _trusted_permission(hub, rows, rp.presentation_hash(presented.body), args.change, scope)
    if perm is None:
        detail = (
            f"変更 {args.change} の、信用できる許可の記録が無い（未編集で、書き手と承認者が管理者で、提示のハッシュと識別子が合う回答）"
        )
        raise setup.Stop("precondition", f"{detail}。提示から許可を取り直す")
    run = Run(hub, int(args.on_number), scope, args.change, perm, setup._apply_command(args, shown, scope))
    done = _already_applied(run, rows)
    if done is not None:
        return done
    change = setup._wanted(target, setup.survey_setup(hub, target), args.change)
    if change.kind != shown.raw(rp.KIND) or not _same_scope(change.scope, scope) or change.base is None:
        raise setup.Stop("precondition", f"変更 {args.change} の種類か対象が、許可した提示と違う。提示から許可を取り直す")
    return _write(run, change, rows)
