"""未公開環境の定義で決まる、担当への指示の範囲と、PR へ書く文の伏せ方・保留（#5037）。

定義の `private` の値（未公開の接続先・アカウント名など）は、相手役が指摘に引用しうる。GitHub と Redmine へ書く本文は
どれも `publish.Publisher.guarded` を通るので、その検査の後に伏せ字を重ねる（`MaskedPublisher`）。1 回の実行か公開につき
`Masking` を 1 つ作り、定義の読み取りと伏せ字の関数を、実行の始め（`attach_definition`）と公開（`ready`）で使い回す。

定義を読めないときは伏せる値が分からないので、自由記述を公開しない。状態ファイルに保留の記録（`HELD_KEY`）を置き、次の起動の
公開が、保留した時点の定義も読めたときだけ、読んだ定義すべての値を伏せて公開する。保留した指摘には保留した時点の定義の値が
引用されていて、今の定義だけでは、その後に定義から消えた環境の値を伏せられないためである。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional, Protocol

from ndf import contracts
from ndf.adapters import publish, run_log
from ndf.adapters.github import GitHub
from ndf.domains.crossreview import report_decide, store
from ndf.domains.records import environments, mvv
from ndf.domains.records import environments_decide as ed
from ndf.progress.gate import checks

# 状態ファイルのキー（保留の記録の並び。`{"cause", "at", "base", "commit"}`。公開し終えたら消す）
HELD_KEY = "report_held"
# 一時的な照会の失敗で保留したときの注意（利用者の操作は不要）
HELD = "投稿を保留した。次の cross-review の起動が自動で投稿する"
# 保留した時点の定義が JSON として読めず、伏せる範囲を確かめられないときの注意
PAST_UNKNOWN = (
    "投稿を保留した。前に保留した時点の未公開環境の定義が JSON として読めず、その時点の伏せる範囲を確かめられないので投稿できない"
)

Recheck = Callable[
    [ed.Definition, Sequence[str], Optional[str]],
    tuple[Optional[ed.Definition], dict[str, ed.Definition]],
]


class DefinitionUnread(Exception):
    """定義を読めず伏せる値が分からないので、文を伏せられない。"""


class Blocked(NamedTuple):
    """公開しない理由。`kind` は単独の `cross-review report` の停止の種類。"""

    text: str
    kind: str


def _withheld_for(cause: Optional[ed.UnreadableCause]) -> Blocked:
    """今の定義を読めない原因ごとの理由。設定か定義の誤りだけ、利用者が直すものを書く。"""
    if cause is None or cause not in ed.HOW_TO_FIX:
        return Blocked(HELD, "transient")
    return Blocked(
        f"未公開環境の定義を読めないので投稿を保留した。{ed.HOW_TO_FIX[cause]}。直した後の cross-review の起動が自動で投稿する", "invalid"
    )


def _held_values(d: ed.Definition) -> tuple[str, ...] | Blocked:
    """保留した時点の定義 `d` の伏せる値。形に合わない定義も、JSON として読めれば値を集める。分からなければ公開しない理由。"""
    if d.state != ed.UNREADABLE:
        return ed.private_values(d)
    if d.cause is not ed.UnreadableCause.definition_invalid:
        return _withheld_for(None)
    return Blocked(PAST_UNKNOWN, "precondition") if d.loose is None else d.loose


class Masking:
    """1 回の実行か公開の、定義と伏せ字の関数。`read` は今の起点の定義を読み、`again` は今の定義と過去の時点の定義を読み直す。"""

    def __init__(self, read: Callable[[], ed.Definition], again: Recheck) -> None:
        self._read, self._again = read, again
        self._definition: Optional[ed.Definition] = None
        self._mask: Optional[report_decide.Cleaner] = None

    def definition(self) -> ed.Definition:
        """最初に読んだ定義（1 回だけ読む）。"""
        return self._settle(self._read()) if self._definition is None else self._definition

    def _settle(self, d: ed.Definition) -> ed.Definition:
        self._definition = d
        self._mask = None if d.state == ed.UNREADABLE else ed.masker(ed.private_values(d))
        return d

    def __call__(self, texts: Sequence[str]) -> Sequence[str]:
        """定義の値を伏せる。定義を読めなければ `DefinitionUnread`（伏せていない文を返さない）。"""
        if self._mask is None:
            self.definition()
        if self._mask is None:
            raise DefinitionUnread("未公開環境の定義を読めず、伏せる値が分からない")
        return self._mask(texts)

    def ready(self, data: Mapping[str, Any]) -> Optional[Blocked]:
        """状態 `data` の記録を公開できるようにする。公開できなければ理由を返す（呼び手は何も投稿せずに `hold` を打つ）。"""
        holds = [h for h in store.list_of(data, HELD_KEY) if isinstance(h, Mapping)]
        if holds:
            return self._ready_held(holds)
        known = self._definition is not None
        d = self.definition()
        if known and d.cause is ed.UnreadableCause.query_failed:
            # 実行の始めの照会だけが一時的に失敗したのなら、読み直してこの回で投稿する
            d = self._settle(self._read())
        return _withheld_for(d.cause) if d.state == ed.UNREADABLE else None

    def _ready_held(self, holds: Sequence[Mapping[str, Any]]) -> Optional[Blocked]:
        """保留した投稿の公開の前に、今の定義と保留した時点の定義を読み、すべての値を伏せる関数にする。"""
        before = self._before(holds)
        if not before.base:
            return _withheld_for(before.cause)
        commits = list(dict.fromkeys(str(h["commit"]) for h in holds if h.get("commit")))
        # 起点のコミットを読めなかった保留は、その時刻までの起点の最後のコミットで確かめる（照会に載るのは 1 つずつ）
        untils = list(dict.fromkeys(str(h.get("at")) for h in holds if not h.get("commit")))
        now, read = self._again(before, commits, untils[0] if untils else None)
        past = list(read.values())
        for until in untils[1:]:
            if now is None:
                break
            now, read = self._again(before, (), until)
            past += read.values()
        if now is None:
            return _withheld_for(None)
        if now.state == ed.UNREADABLE:
            return _withheld_for(now.cause)
        values = {*ed.private_values(now), *(ed.private_values(self._definition) if self._definition is not None else ())}
        for d in past:
            found = _held_values(d)
            if isinstance(found, Blocked):
                return found
            values.update(found)
        self._mask = ed.masker(tuple(values))
        return None

    def _before(self, holds: Sequence[Mapping[str, Any]]) -> ed.Definition:
        """起点の名前を持つ定義。この実行か保留の記録が起点を知っていれば照会しない。"""
        if self._definition is not None and self._definition.base:
            return self._definition
        base = next((str(h["base"]) for h in reversed(holds) if h.get("base")), "")
        return ed.Definition(ed.ABSENT, (), base) if base else self._read()

    def hold(self, data: MutableMapping[str, Any]) -> None:
        """保留の記録を状態 `data` に足し、公開済みの記録を外す（次の起動が未投稿として拾う）。起点のコミットが同じ記録は足さない。"""
        holds = [h for h in store.list_of(data, HELD_KEY) if isinstance(h, Mapping)]
        data.pop(report_decide.PUBLISHED_KEY, None)
        d = self._definition
        if d is None:
            return  # 前の起動が残した記録だけを公開しようとした（足す指摘が無い）
        # 起点を決められなかった定義の `commit` は既定ブランチのもので、伏せる範囲を表さない
        commit = d.commit if d.base else ""
        if not commit or all(h.get("commit") != commit for h in holds):
            at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            holds.append({"cause": None if d.cause is None else d.cause.value, "at": at, "base": d.base, "commit": commit})
        data[HELD_KEY] = holds


def of_github(hub: GitHub) -> Masking:
    """GitHub の今の起点の定義で伏せる `Masking`。"""
    return Masking(lambda: environments.current(hub), lambda before, commits, until: environments.recheck(hub, before, commits, until))


@dataclass
class MaskedPublisher(publish.Publisher):
    """公開範囲の検査の後に定義の値を伏せるエントリポイント。題・本文・指摘のスレッド・返信・起票のどれもここを通る。"""

    masking: Masking = field(kw_only=True)

    def guarded(
        self, *texts: str, assume_public: bool = False, steady: Optional[publish.Steady] = None
    ) -> tuple[list[str], dict[str, int]]:
        safe, dropped = super().guarded(*texts, assume_public=assume_public, steady=steady)
        return [str(t) for t in self.masking(safe)], dropped


class MaskedRun(Protocol):
    """実行の始めに定義から決める値（`drive._Run`）。"""

    definition: ed.Definition
    scope: str
    basis: Optional[checks.ExemptBasis]
    clean: report_decide.Cleaner


class Cleaning(NamedTuple):
    """実行の結果と MVV の記録に残す自由記述の伏せ方。`clean` は秘密と公開範囲の伏せ字（省けば秘密だけ）、`masking_for` は定義の
    値の伏せ方を作る（省けば、定義を読めない扱い）。"""

    clean: report_decide.Cleaner = run_log.redact
    masking_for: Optional[Callable[[], Masking]] = None


def attach_definition(run: MaskedRun, masking_for: Optional[Callable[[], Masking]]) -> None:
    """実行の始めに定義を 1 回読み、担当へ渡す範囲の文・突き合わせの値・伏せ方を `run` に置く。GitHub の口を作れなければ
    読めない定義として、レビューは続ける。"""
    failed = Masking(lambda: ed.Definition(ed.UNREADABLE, (), cause=ed.UnreadableCause.query_failed), lambda *_: (None, {}))
    try:
        masking = failed if masking_for is None else masking_for()
    except Exception:  # noqa: BLE001 ネットワーク: PR の口を作れない失敗は、読む側（`carry.reader`）と公開が注意に残す
        masking = failed
    d = run.definition = masking.definition()
    principles = (contracts.contracts_dir() / mvv.PRINCIPLES).read_text(encoding="utf-8")
    run.scope = ed.block(principles, d)
    run.basis = ed.basis_of(d) if d.state == ed.DEFINED else None
    before = run.clean
    run.clean = lambda texts: masking(before(texts))
