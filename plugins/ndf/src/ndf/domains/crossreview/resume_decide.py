"""修正担当が前のラウンドの会話を続けるかの判断（#4013。純粋な関数）。

前の修正担当の記録（`Previous`）・その起動の 1 ラウンドの文脈の増分の最大・窓の手前の余白から、続けるかと
続けない理由を決める。上の条件から順に見て、最初に当たった理由で新しい会話にする。
"""

from __future__ import annotations

from typing import Any, NamedTuple, Optional

FIRST = "その工程で初めて"
OTHER = "別の工程"
OTHER_PR = "別の PR"
FAILED = "前の修正担当が正常に終わらなかった"
NOT_TAKEN = "前の修正の結果をマージできなかった"
COMPACTED = "前の会話で自動の要約が起きた"
UNREAD = "前の会話の文脈を読めない"
LARGE = "前の会話の文脈が窓に収まらない"


class Previous(NamedTuple):
    """その起動で最後に起動した修正担当の会話の ID・DONE で終わったか・結果をマージできたか・出力に自動の要約の行が
    あったか・最後の文脈のトークン数・主モデルの文脈の窓。`carry` は続けるときに引き継ぐ値（会話の最初に選んだモデルと effort と
    使用量ログの行の書き手。#2944）で、判断には使わない。"""

    session_id: str
    finished: bool
    taken: bool
    compacted: bool
    context: Optional[int]
    window: Optional[int]
    carry: Any = None


class Choice(NamedTuple):
    """続けるか。続けないときは理由（続けるときは None）。"""

    resume: bool
    reason: Optional[str]


def choose(previous: Optional[Previous], growth: int, margin: int, first: str = FIRST) -> Choice:
    """前の記録・1 ラウンドの増分の最大（`growth`）・余白（`margin`）から、続けるかと理由を決める。記録が無いときの理由は `first`。"""
    if previous is None:
        return Choice(False, first)
    if not previous.finished:
        return Choice(False, FAILED)
    if not previous.taken:
        return Choice(False, NOT_TAKEN)
    if previous.compacted:
        return Choice(False, COMPACTED)
    if previous.context is None or previous.window is None:
        return Choice(False, UNREAD)
    if previous.context + growth + margin > previous.window:
        return Choice(False, LARGE)
    return Choice(True, None)


class Kept(NamedTuple):
    """会話と一緒に状態ファイルへ残す値。`readme` は会話に渡した copy-dup の README の手順（コミット・対象のディレクトリ・README の
    パス・セクション。渡していなければ None）、`choice` は使用量ログの行のための、会話の最初に選んだ値の欄（`ChoiceRun.meta`。選ばなかった
    会話は None）、`next_seq` は会話の次の行の `session_seq`、`effort` は会話の最初に子へ渡した effort の環境変数の値（外したなら None）。"""

    readme: Optional[tuple[str, ...]] = None
    choice: Optional[dict[str, Any]] = None
    next_seq: int = 0
    effort: Optional[str] = None


class Resumed(NamedTuple):
    """状態ファイルの記録を今のラウンドの区分と PR で読んだ結果。`first` は記録を使えないときの理由（`FIRST`・`OTHER`・`OTHER_PR`）。
    `kept` は記録を使えるときの、会話と一緒に残した値。"""

    previous: Optional[Previous]
    growth: int
    first: str
    kept: Optional[Kept] = None


# 状態ファイルへ書く `Previous` の欄（`carry` は書かない）
_SAVED = Previous._fields[:-1]


def previous_of(raw: object, pool: str, pr: int) -> Resumed:
    """状態ファイルの `fixer_session` を、今のラウンドの区分 `pool` と今の PR の番号 `pr` で読む。区分が空・記録の形が違う
    ときは記録が無いものとし、区分が違えば別の工程、PR が違えば（巻き直しの前の記録）別の PR とする（空の区分どうしを同じとみなさない。
    #5304 の I4・受け入れ条件 18）。"""
    if not pool or not isinstance(raw, dict):
        return Resumed(None, 0, FIRST)
    session, finished, taken, compacted, context, window = (raw.get(k) for k in _SAVED)
    flags = (finished, taken, compacted)
    kept = _kept_of(raw)
    if not isinstance(session, str) or not session or not all(isinstance(f, bool) for f in flags) or kept is None:
        return Resumed(None, 0, FIRST)
    if raw.get("pool") != pool:
        return Resumed(None, 0, OTHER)
    if raw.get("pr") != pr:
        return Resumed(None, 0, OTHER_PR)
    previous = Previous(session, finished, taken, compacted, _whole_or_none(context), _whole_or_none(window))
    growth = _whole_or_none(raw.get("growth"))
    return Resumed(previous, 0 if growth is None else growth, FIRST, kept)


def _kept_of(raw: dict[str, Any]) -> Optional[Kept]:
    """記録のうち、会話と一緒に残した値。形が違えば None（README の手順が同じと確かめられない記録を使わない）。"""
    readme, choice, effort = raw.get("readme"), raw.get("choice"), raw.get("effort")
    seq = _whole_or_none(raw.get("next_seq"))
    if readme is not None and not (isinstance(readme, list) and len(readme) == 4 and all(isinstance(v, str) for v in readme)):
        return None
    if choice is not None and not (isinstance(choice, dict) and _whole_or_none(choice.get("request_try")) is not None):
        return None
    if seq is None or not (effort is None or isinstance(effort, str)):
        return None
    return Kept(None if readme is None else tuple(readme), choice, seq, effort)


def saved_of(previous: Previous, pool: str, growth: int, pr: int, kept: Kept = Kept()) -> dict[str, Any]:
    """`previous`・増分の最大・会話を作った PR の番号・会話と一緒に残す値を、状態ファイルへ書く形にする（`previous_of` で読み戻せる）。"""
    saved = {**kept._asdict(), "readme": None if kept.readme is None else list(kept.readme)}
    return {"pool": pool, "pr": pr, **{k: getattr(previous, k) for k in _SAVED}, "growth": growth, **saved}


def _whole_or_none(value: object) -> Optional[int]:
    """0 以上の整数ならその値、ほかは None。"""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def grown(context: Optional[int], carried: Optional[int], compacted: bool, window: Optional[int]) -> int:
    """1 ラウンドで増えた文脈。自動の要約が起きたら増分を測れないので窓（読めなければ 0）。新しい会話（`carried` が
    None）は `context`、続けた会話は前の文脈からの差（負なら 0）。`context` を読めなければ 0。"""
    if compacted:
        return 0 if window is None else window
    if context is None:
        return 0
    if carried is None:
        return context
    return max(0, context - carried)
