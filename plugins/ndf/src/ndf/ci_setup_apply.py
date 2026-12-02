"""`ndf ci queue-setup --apply`: 利用者が許可したルールセットの変更を書き込む（#5099 の決定 4。受け入れ条件 3・4・5）。

信用できる許可の記録（`rp.trusted_permission`）があり、変更の識別子が今のルールセットから計算し直した値と同じときだけ書き込む。
順序は打ち直しの突き合わせ（手順 0）・許可の確かめ（1）・空の差分（2）・B の条件の確かめ直し（3）・変更前の保存（4）・意図の記録（5）・
書き込みの直前の読み直しと書き込み（6）・書き込みの後の読み直し（7）・結果の記録（8）である。手順 6 の書き込みより前で止まれば、
書き込みは送らない。書き込みの後に失敗しても、同じ `--apply` を打ち直せば、意図の期待値と今のルールセットを比べて、書き込みを送らずに
結果だけを書く。

読み取り・提示・回答の部品は `ci_setup` が持ち、このモジュールはそれを使う（`ci_setup` からは import しない）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple, Optional

from ndf import ci_setup as setup
from ndf import contracts
from ndf.adapters import github_rules
from ndf.adapters.github import GitHub, GitHubError
from ndf.adapters.publish import Publisher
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
    """保存した変更前の JSON。`path` は手元の絶対パス（結果と停止理由に返す。打ち直しでこの作業場所に原文を確かめられなければ `ref`）、
    `ref` はコメントに載せる主 worktree のルートからの相対パス、`inline` は意図のコメントへ載せる原文（載せないときは空）、
    `sha256` は原文の SHA-256。"""

    path: str
    ref: str
    inline: str
    sha256: str


class Run(NamedTuple):
    """1 回の適用の文脈。`on` は記録を書く PR か Issue、`again` は同じ適用を打ち直すコマンド、`pub` は意図と結果のコメントを書く
    書き手（書き先の公開範囲を 1 回だけ読む）、`admin` は管理者かの判定（同じアカウントは 1 回だけ照会する）、`evidence` はゲートの証跡の
    確かめ（同じ証跡のコメントは 1 回だけ読む）。打ち直しの突き合わせと許可の確かめが、どちらも同じ `admin` と `evidence` を使う。"""

    hub: GitHub
    on: int
    scope: rp.Scope
    change: str
    shown_hash: str
    again: dict
    pub: Publisher
    admin: Callable[[str], bool]
    evidence: Callable[[str, str, str, str, rp.Scope, rp.Answer], bool]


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
    承認者本人（`by`）が書き、回答より前に書かれ、本文に承認者・提示のハッシュか識別子・対象（組織のルールセットは組織、
    リポジトリのルールセットはリポジトリ）を含むものだけを数える。本文に承認者の名前があるだけで、別の人が書いた記録は数えない。
    読めない・形が違う証跡は数えない。読んだ証跡は覚え、1 回の適用の中で同じコメントを読み直さない。"""
    seen: dict[tuple[str, int], object] = {}

    def read(repo: str, cid: int) -> object:
        if (repo.lower(), cid) not in seen:
            try:
                seen[(repo.lower(), cid)] = setup._sibling(hub, repo).comment(cid)
            except GitHubError as exc:
                if exc.quota is not None:  # API の上限は証跡が無いとは言えない。呼び手が transient で打ち直しを返す
                    raise
                seen[(repo.lower(), cid)] = None  # 読めない証跡は None として覚え、ゲートの回答として数えない
        return seen[(repo.lower(), cid)]

    def verify(url: str, by: str, shown_hash: str, change: str, scope: rp.Scope, answer: rp.Answer) -> bool:
        m, comment = setup._ON_URL.match(url.strip()), setup._ON_COMMENT.search(url.strip())
        if m is None or comment is None or int(comment["comment"]) == answer.comment_id or not by:
            return False
        raw = read(m["repo"], int(comment["comment"]))
        if not isinstance(raw, dict) or not isinstance(raw.get("body"), str):
            return False
        user = raw.get("user")
        author = user.get("login") if isinstance(user, dict) else None
        body, made, answered = raw["body"], _aware_time(raw.get("created_at")), _aware_time(answer.created_at)
        named = str(scope.org if scope.org else scope.repo).lower() in body.lower()
        return (
            isinstance(author, str)
            and author.lower() == by.lower()
            and made is not None
            and answered is not None
            and made < answered
            and by in body
            and named
            and (shown_hash in body or change in body)
        )

    return verify


def _admin_check(hub: GitHub, scope: rp.Scope) -> Callable[[str], bool]:
    """ルールセットの管理者かの判定（`github_rules.is_admin`）。打ち直しの突き合わせと許可の確かめで同じアカウントを照会し直さない。"""
    sib = setup._sibling(hub, scope.repo)
    seen: dict[str, bool] = {}

    def check(login: str) -> bool:
        if login not in seen:
            seen[login] = github_rules.is_admin(sib, scope, login)
        return seen[login]

    return check


def _apply_records(hub: GitHub, on: int, since: Optional[str]) -> list[rp.CommentEdit]:
    """`on` の、`since`（提示の作成時刻。無ければ全部）より後の許可・意図・結果のコメント（編集の情報つき）。読み切れなければ、
    許可が無いとは言えないので、何も書かずに `github` で止まる。"""
    try:
        listed = github_rules.comments_since(hub, on, since) if since is not None else github_rules.comments_since(hub, on)
        rows = [c for c in listed if str(c.get("body")).startswith(_RECORD_MARKS)]
        return [rp.CommentEdit(**e) for e in github_rules.comment_edits_of(hub, rows)]
    except GitHubError as exc:
        raise setup.Stop("github", f"{hub.repo}#{on} の許可と適用の記録を読み切れないので、ルールセットを書かない（{exc}）") from None


# 打ち直しの突き合わせ（手順 0）で許可を確かめられなかったときの文。前の --apply の書き込みが済んでいるかは、まだ確かめていない
_RESUME_UNKNOWN = (
    "この実行ではルールセットを書き換えていない。前の --apply が適用済みかは確かめられていないので、同じ --apply の次の実行で確かめる"
)
# 書き込み（PUT）が失敗したときの文。共通のクライアントは 5xx と上限で要求を送り直すので、最後の応答より前の送信が反映されていることがある
_PUT_UNKNOWN = (
    "書き込みが反映されたかは確かめていない（GitHub の失敗で要求を送り直すことがあり、最後の応答より前の送信が反映されている場合がある）。"
    "同じ --apply を打ち直すと、今のルールセットを意図の期待値と比べて確かめる"
)


def _trusted_permission(run: Run, rows: Sequence[rp.CommentEdit], resuming: bool = False) -> Optional[rp.Record]:
    """信用できる許可の記録（`rp.trusted_permission`。書き手と承認者がルールセットの管理者か、ゲートの証跡を読んで確かめる）。
    書き手と承認者の権限を照会できなければ、許可が無いとは言わない。API の上限（`quota`）なら `transient` で打ち直しを、
    トークンに照会の権限が無い（403）なら要る権限を示して `github` で止まる。`resuming` は打ち直しの突き合わせ（手順 0）からの
    呼び出しで、前の --apply の書き込みが済んでいることがあるので、「ルールセットは変えていない」とは書かず、適用済みかを確かめて
    いないことを書く。"""
    try:
        return rp.trusted_permission(rows, run.shown_hash, run.change, run.scope, run.admin, run.evidence)
    except GitHubError as exc:
        who = f"組織 {run.scope.org} のオーナー" if run.scope.org else f"リポジトリ {run.scope.repo} の管理者"
        state = _RESUME_UNKNOWN if resuming else "ルールセットは変えていない"
        if exc.quota is not None:
            detail = f"GitHub の API の上限に当たり、許可を書いた人・承認者が{who}か、または承認の証跡を確かめられない。{state}"
            raise setup.Stop("transient", f"{detail}。時間をおいて同じ --apply を打ち直す", run.again) from None
        if exc.status == 403:
            need = github_rules.admin_lookup_need_of(run.scope)
            detail = f"許可を書いた人と承認者が{who}かを照会できない（403）。{state}"
            raise setup.Stop("github", f"{detail}。トークンに {need} が要る。権限を整えてから同じ --apply を打ち直す") from None
        raise setup.Stop("github", f"許可を書いた人と承認者の権限を読めない（{exc}）。{state}") from None


def _applied_result(change: str, source: str, url: str, before: str, where: str = "") -> dict:
    """`where` は、変更前の JSON をこの作業場所で確かめられなかったときの案内（確かめられたら空）。"""
    note = "（書き込みを NDF が確かめた結果ではなく、変更後の状態の観測）" if source == OBSERVED else ""
    summary = f"変更 {change} をルールセットへ適用した{note}。結果は {url}、変更前の JSON は {before}{where}"
    outputs = {"applied": {"change": change, "source": source, "record": url, "before": before}}
    return result.result(TOOL, result.OK, summary, outputs=outputs)


def _record_applied(run: Run, perm: rp.Record, saved: Saved, source: str) -> dict:
    """結果のコメントを書き、`outputs.applied` を返す。書けなければ `transient`（打ち直しは書き込みを送らず、結果だけを書く）。
    コメントには変更前の JSON の相対パスを、`outputs.applied.before` には手元の絶対パス（確かめられなければ相対パス）を載せる。"""
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    body = rp.render_applied(rp.Applied(run.scope, run.change, perm.url, perm.raw(rp.ROUTE), saved.ref, at, source))
    try:
        made = setup._post_unchanged(run.hub, run.on, body, "結果", run.pub)
    except GitHubError as exc:
        detail = f"ルールセットは変えたが、結果のコメントを書けない（{exc}）。同じ --apply で結果だけを書く"
        raise setup.Stop("transient", detail, run.again) from None
    return _applied_result(run.change, source, made.url, saved.path, _unverified(saved))


def _expected_digest(ruleset: dict) -> str:
    """意図の期待値: 書き込みの本体として比べる項目（`_writable`）全体のハッシュ。規則だけでなく、有効かどうか（`enforcement`）・
    適用条件・迂回の設定も含めるので、手順 7 の書き込みの後の突き合わせと同じ状態のときだけ打ち直しが適用済みと見なす。"""
    return rp.ruleset_digest(_writable(ruleset), 64)


def _intent_permissions(run: Run, rows: Sequence[rp.CommentEdit], viewer: int) -> list[str]:
    """実行アカウントが書いた、この変更と対象の意図が参照する許可の URL（新しい意図の順。重複は除く）。"""
    urls: list[str] = []
    for c in sorted(rows, key=lambda r: r.comment_id, reverse=True):
        rec = rp.parse_ruleset_record(c.body, rp.INTENT_MARK) if c.author_id == viewer else None
        if rec is not None and rec.fields[rp.ID] == run.change and rec.fields[rp.PERMISSION] not in urls:
            urls.append(rec.fields[rp.PERMISSION])
    return urls


def _already_applied(run: Run, rows: Sequence[rp.CommentEdit]) -> Optional[dict]:
    """打ち直しの突き合わせ（手順 0）。信用する意図があり、その意図が参照した許可が今も信用でき、今のルールセットが意図の期待値と
    同じなら、書き込まずに結果を返す。後から同じ提示への別の許可が記録されても、意図が実際に参照した許可で確かめる。
    結果のコメントが既にあればそれを、無ければ観測した結果（`observed`）を書く。当たらなければ None（手順 1 から行う）。"""
    viewer = run.hub.viewer().account_id
    current: Optional[str] = None
    for url in _intent_permissions(run, rows, viewer):
        intent = rp.trusted_record(rows, rp.INTENT_MARK, viewer, run.change, run.scope, url)
        perm = _trusted_permission(run, [c for c in rows if c.url == url], resuming=True) if intent is not None else None
        if intent is None or perm is None:
            continue
        if current is None:
            current = _expected_digest(setup._read_scope(run.hub, run.scope))
        if current != intent.raw(rp.EXPECTED):
            continue
        saved = _saved_of(run, intent)
        done = rp.trusted_record(rows, rp.APPLIED_MARK, viewer, run.change, run.scope, url)
        if done is not None:
            return _applied_result(run.change, done.raw(rp.SOURCE), done.url, saved.path, _unverified(saved))
        return _record_applied(run, perm, saved, OBSERVED)
    return None


def _before_name(change: str, sha256: str) -> str:
    """変更前の JSON の保存名。識別子は有効かどうか・迂回の設定を含まないので、原文の SHA-256 も入れ、別の原文で前の原文を上書きしない。"""
    return f"{change}-{sha256}-before.json"


def _saved_of(run: Run, intent: rp.Record) -> Saved:
    """打ち直しで、意図が参照する変更前の JSON を、この作業場所で確かめる。意図のハッシュと同じ原文のファイルがあるときだけ、その
    絶対パスを `path` にする。無い・違う・読めない（別の端末やクローンから打ち直した）ときは、`path` を意図に書いた相対パス、
    `inline` を意図のコメントの URL にする（`_unverified` が案内に使う）。"""
    ref, sha = intent.raw(rp.BEFORE_PATH), intent.raw(rp.BEFORE_SHA)
    if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):  # ファイル名に使う値は SHA-256 の形だけを受ける
        return Saved(ref, ref, intent.url, sha)
    try:
        local = setup._original_dir(run.scope) / _before_name(run.change, sha)
        found = hashlib.sha256(local.read_bytes()).hexdigest() == sha if local.is_file() else False
    except (OSError, places.PlaceError):  # 確かめられない原文は、この作業場所に無いものとして案内する
        found = False
    return Saved(str(local), ref, "", sha) if found else Saved(ref, ref, intent.url, sha)


def _unverified(saved: Saved) -> str:
    """変更前の JSON をこの作業場所で確かめられなかったときの案内（`_saved_of` が `inline` に意図の URL を入れたとき）。"""
    if not saved.inline.startswith("https://"):
        return ""
    return f"（この作業場所では、意図のハッシュと同じ原文のファイルを確かめられなかった。保存した端末の主 worktree を見る。意図は {saved.inline}）"


def _repo_private(run: Run) -> Optional[bool]:
    """書き先（`hub.repo`）が非公開か（社内は非公開でないとする）。組織のルールセットは原文を載せないので読まない（None）。
    読むときは意図と結果を書く `run.pub` の公開範囲を使い、同じ値を照会し直さない。読めなければ None（変更前の JSON をコメントへ載せない）。"""
    if run.scope.org:
        return None
    try:
        seen = run.pub.visibility()
    except GitHubError:  # noqa: NDF401 ネットワーク: 公開範囲が不明なら原文を載せない側に倒す
        return None
    return seen == "PRIVATE" if seen != "UNKNOWN" else None


def _save_before(scope: rp.Scope, change: str, ruleset: dict, disclosable: bool) -> Saved:
    """変更前の JSON を本人だけが読めるローカルのファイル（`<識別子>-<原文の SHA-256>-before.json`。既にあれば書き換えず、中身のハッシュが
    名前と合うかを確かめる。合わなければ `precondition`）へ保存し、意図のコメントへ載せる形を返す。
    原文を載せるのは、`disclosable`（`rp.before_disclosable`）が真で、上限の文字数に収まるときだけ。保存できなければ `transient`。"""
    text = json.dumps(ruleset, ensure_ascii=False, indent=2, sort_keys=True)
    sha = hashlib.sha256(text.encode()).hexdigest()
    name = _before_name(change, sha)
    try:
        path = setup._private_file(scope, name, text, keep=True)
        kept = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except (OSError, places.PlaceError) as exc:
        raise setup.Stop("transient", f"変更前のルールセットの JSON を保存できない（{exc}）。ルールセットは変えていない") from None
    if kept != sha:  # 前に置いた同じ名前のファイルが壊れている。変更前の JSON を確保できていないので書き込まない
        detail = f"変更前の JSON の保存先 {path} の中身が、名前のハッシュと合わない（壊れている）。ルールセットは変えていない"
        raise setup.Stop("precondition", f"{detail}。このファイルを退避してから同じ --apply を打ち直す")
    inline = text if disclosable and len(text) <= _INLINE_LIMIT else ""
    ref = f"{places.relpath(places.VAR)}/{rp.ruleset_store_dir(scope)}/{name}"
    return Saved(path, ref, inline, sha)


def _intent(run: Run, rows: Sequence[rp.CommentEdit], intent: rp.Intent) -> str:
    """意図のコメントを書き、その URL を返す（同じ本文を前に書いていれば書き足さない）。書けなければ `transient`（書き込まない）。"""
    body = rp.render_ruleset_intent(intent, may_disclose=bool(intent.before_json))
    before = setup._same_comment(rows, run.hub.viewer().account_id, body)
    if before is not None:
        return before.url
    try:
        return setup._post_unchanged(run.hub, run.on, body, "意図", run.pub).url
    except GitHubError as exc:
        raise setup.Stop("transient", f"適用の意図のコメントを書けない（{exc}）。ルールセットは変えていない", run.again) from None


def _writable(ruleset: dict) -> dict:
    """ルールセットの更新（`PUT`）が受ける項目だけ。読み取りの応答の ID・時刻・リンク・発行元は除く。"""
    return {k: ruleset[k] for k in ("name", "target", "enforcement", "bypass_actors", rp.CONDITIONS, "rules") if k in ruleset}


def _unchanged_since(run: Run, base: dict) -> None:
    """書き込みの直前に読み直し、識別子を計算したときのルールセット（`base`）から変わっていないかを確かめる。PUT は規則の配列全体を
    置き換えるので、間に別の管理者が足した規則は、書き込みの後の突き合わせでも変更前の JSON でも見つからないまま消える。変わっていれば
    書き込まずに `precondition`。読めなければ `transient`（書き込まない）。"""
    try:
        now = github_rules.read_ruleset(run.hub, run.scope)
    except GitHubError as exc:
        raise setup.Stop(
            "transient", f"書き込みの直前にルールセットを読み直せない（{exc}）。ルールセットは変えていない", run.again
        ) from None
    if _writable(now) != _writable(base):
        detail = "識別子を計算した後に、ルールセットが別の変更で変わった。ルールセットは変えていない"
        raise setup.Stop("precondition", f"{detail}。読み取りから提示し直す")


def _put(run: Run, body: dict) -> None:
    """書き込み（手順 6）。権限が無ければ要る役割とトークンの権限を、GitHub が断れば応答を停止理由に書く。どの失敗でも、最後の応答より
    前の送信が反映されていることがあるので、「変えていない」とは書かず、打ち直しが期待値と比べて確かめることを書く（`_PUT_UNKNOWN`）。"""
    path = github_rules.ruleset_path(run.scope)
    try:
        github_rules.put_ruleset(run.hub, run.scope, _writable(body))
    except GitHubError as exc:
        if exc.quota is not None:  # API の上限の 403 は権限不足でない。上限の解除後に同じ --apply で打ち直せる
            detail = f"GitHub の API の上限に当たり、ルールセット {path} の書き込みが失敗した。{_PUT_UNKNOWN}"
            raise setup.Stop("transient", f"{detail}。時間をおいて打ち直す", run.again) from None
        if exc.status in (401, 403, 404):
            role, token = github_rules.need_of(run.scope), github_rules.token_need_of(run.scope, "write")
            detail = f"ルールセット {path} を書き換えられない（{exc.status}）。{role}の役割と、トークンに {token} の権限が要る"
            raise setup.Stop("github", f"{detail}。権限を整えてから同じ --apply を打ち直す。{_PUT_UNKNOWN}") from None
        if exc.status == 422:
            raise setup.Stop("refused", f"GitHub がルールセット {path} の更新を断った（{exc}）。{_PUT_UNKNOWN}") from None
        raise setup.Stop(
            "transient", f"ルールセット {path} の書き込みの結果が分からない（{exc}）。同じ --apply で確かめる", run.again
        ) from None


def _write(run: Run, perm: rp.Record, change: setup.Change, rows: Sequence[rp.CommentEdit]) -> dict:
    """手順 4〜8: 変更前の保存・意図の記録・書き込みの直前の読み直しと書き込み・書き込みの後の読み直し・結果の記録。基準は識別子を
    計算したときに読んだルールセット（`change.base`）で、書き込みの本体もそこから組む（保存した古い JSON を書き戻さない）。"""
    assert change.base is not None
    body = github_rules.with_rules(change.base, change.added, change.removed)
    saved = _save_before(run.scope, run.change, change.base, rp.before_disclosable(run.scope, _repo_private(run)))
    intent = rp.Intent(run.scope, run.change, _expected_digest(body), saved.ref, saved.sha256, perm.url, saved.inline)
    intent_url = _intent(run, rows, intent)
    _unchanged_since(run, change.base)
    _put(run, body)
    try:
        after = github_rules.read_ruleset(run.hub, run.scope)
    except GitHubError as exc:
        raise setup.Stop("transient", f"ルールセットを書き換えた後に読み直せない（{exc}）。同じ --apply で確かめる", run.again) from None
    if _writable(after) != _writable(body):
        where = saved.path + (f" と意図のコメント {intent_url}" if saved.inline else "")
        detail = "書き換えた後のルールセットが、足した規則のほかにも変更前と違う（別の管理者の変更と重なったおそれがある）"
        raise setup.Stop("precondition", f"{detail}。自動では戻さない。変更前の JSON は {where} にある")
    return _record_applied(run, perm, saved, APPLIED)


def _current_pin(hub: GitHub, target: setup.Target, shown: rp.Record) -> setup.Target:
    """固定先の SHA を、提示に載った値でなく今の値にする。提示の後に固定先のファイルが変わっていれば、計算し直した識別子が
    許可した識別子と合わなくなり、`_wanted` が書き込まずに止める（承認していないワークフローを組織のルールセットへ固定しない）。
    固定先を伏せた提示は、`resolve_target` が既に今の SHA を読んでいるので読み直さない。"""
    pin = shown.raw(rp.PIN_REPO)
    if not (target.workflow_repo and target.workflow_path and pin) or rp.pin_repo_hidden(shown.lossless(rp.PIN_REPO)):
        return target
    return target._replace(workflow_sha=setup._latest_sha(hub, target.workflow_repo, target.workflow_path))


def apply(hub: GitHub, args: argparse.Namespace) -> dict:
    """打ち直しの突き合わせ、許可の確かめ、変更前の保存、意図の記録、書き込み、書き込みの後の読み直し、結果の記録を順に行う。
    許可の記録が信用できない・識別子が今のルールセットから計算し直した値と違うときは、書き込みを送らずに `precondition` で止まる。"""
    shown, presented = setup._presentation_of(hub, args)
    target = setup.resolve_target(hub, args, shown)
    scope = rp.record_scope(shown)
    assert scope is not None
    rows = _apply_records(hub, int(args.on_number), presented.created_at)
    again = setup._apply_command(args, shown, scope)
    shown_hash = rp.presentation_hash(presented.body)
    checks = (_admin_check(hub, scope), _evidence_checker(hub))
    run = Run(hub, int(args.on_number), scope, args.change, shown_hash, again, Publisher(hub), *checks)
    done = _already_applied(run, rows)
    if done is not None:
        return done
    perm = _trusted_permission(run, rows)
    if perm is None:
        detail = (
            f"変更 {args.change} の、信用できる許可の記録が無い（未編集で、書き手と承認者が管理者で、提示のハッシュと識別子が合う回答）"
        )
        raise setup.Stop("precondition", f"{detail}。提示から許可を取り直す")
    target = _current_pin(hub, target, shown)
    change = setup._wanted(target, setup.survey_setup(hub, target), args.change)
    if change.kind != shown.raw(rp.KIND) or not _same_scope(change.scope, scope) or change.base is None:
        raise setup.Stop("precondition", f"変更 {args.change} の種類か対象が、許可した提示と違う。提示から許可を取り直す")
    return _write(run, perm, change, rows)
