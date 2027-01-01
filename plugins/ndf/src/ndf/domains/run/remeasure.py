"""改善の測り直し（#6713）: リリースから一定の日数の後に、起票の時と同じ数値を測り直す `check:` の行の形と、確かめ始めてよい日。

課題発見（`ndf discover`）が起票する改善の Issue の受け入れ条件に `row_text` の行を付ける。行は次のように書き換わる。

| 時 | 行の確かめること | する所 |
| --- | --- | --- |
| 起票 | `リリースから 14 日後に、…` | `queue.discover_run` |
| `ndf run` が残りの確かめを着手の条件に書く | `2027-01-04 以降（リリースから 14 日後）に、…`（マージの日から数える） | `run.steps` |
| 版上げの PR を作り、バージョンの確認の Issue へ移す | `リリースから 14 日後に、…` | `run.release_checks` |
| リリース | `2027-01-05 以降（リリースから 14 日後）に、…`（リリースの日から数える） | `run.release_checks` |

設定（`verify.environments`）に測れる環境が無い改善には、`check:` の行の代わりに、マージの前に作業場所で前後を測る受け入れ条件
（`before_merge_text`）を付ける。環境の名前を作ると、確かめが「手段が足りない」で止まるためである（#6800）。

Vision への提案から作った Issue の行（`expected_text`。#7961）も同じに書き換わる。`RECORDS` の行は AI を呼ばずにスクリプトが測る（#7962）。

`ndf supervisor` は、日が来るまで行を確かめに回さない（`due_rows`）。`<日付> 以降に、…` と書いた `check:` の行も同じに待つ。
日付を行の文に書くのは、行が元の Issue からバージョンの確認の Issue へ移っても、数え始めの日を失わないためである。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any, Optional

from ndf.domains.run import criteria_marks, start_conditions

_AFTER_RELEASE = "リリースから {days} 日後"
_DAYS = _AFTER_RELEASE.format(days=r"(\d+)")
_HEAD = rf"^({start_conditions.CHECK}: [\w.-]+: )"
# NDF が初めから持つ環境の名前: `ndf run` の記録などの材料の数値を、提案の時と同じ集め方で測る行に書く（設定には書かない。#7961）
RECORDS = "ndf-records"
# 日付の決まっていない行・決まった行（ほかの `check:` の行の `<日付> 以降` も含む）
_UNDATED = re.compile(rf"{_HEAD}{_DAYS}に")
_DATED = re.compile(rf"{_HEAD}\d{{4}}-\d{{2}}-\d{{2}} 以降（{_DAYS}）に")
_NOT_BEFORE = re.compile(rf"{_HEAD}(\d{{4}}-\d{{2}}-\d{{2}}) 以降")
# 提案の効き目を測る行だけが持つ文（課題発見の改善の測り直しと見分ける。#7962）
_AS_PROPOSED = "を提案の時と同じ方法で測り"
# AI が文を変えて書き写した測り直しの行（`リリースから 14 日後、…` など。#6800）
_REWORDED = re.compile(rf"{_HEAD}(?:\d{{4}}-\d{{2}}-\d{{2}} 以降（)?{_DAYS}")


def row_text(asked: Optional[Mapping[str, Any]], days: int) -> Optional[str]:
    """測り直す数値 `asked`（`environment` 確かめる環境・`metric` 数値と測り方・`value` 起票の時の値）の、`days` 日後に測り直す `check:` の行の文。
    数値か値が空か、環境の名前の形が違えば None。"""
    if asked is None:
        return None
    environment, metric, value = (" ".join(str(asked[k]).split()) for k in ("environment", "metric", "value"))
    text = (
        f"{start_conditions.CHECK}: {environment}: {_AFTER_RELEASE.format(days=days)}に、{metric} を起票の時と同じ方法で測り直し、"
        f"起票の時の値（{value}）より良くなったことを見る"
    )
    return text if metric and value and _UNDATED.match(text) else None


def expected_text(environment: str, how: str, change: tuple[str, str], days: int) -> Optional[str]:
    """Vision への提案の効き目を `environment` で測る `check:` の行の文（#7961）。`how` は測り方、`change` は提案の時の値と期待する値。
    どれかが空か、環境の名前の形が違えば None。"""
    how, now, to = (" ".join(text.split()) for text in (how, *change))
    text = (
        f"{start_conditions.CHECK}: {environment}: {_AFTER_RELEASE.format(days=days)}に、{how} {_AS_PROPOSED}、"
        f"提案の時の値（{now}）から期待する値（{to}）へ変わったことを見る"
    )
    return text if how and now and to and _UNDATED.match(text) else None


def before_merge_text(asked: Optional[Mapping[str, Any]]) -> Optional[str]:
    """測れる環境が設定に無い改善の、マージの前に `ndf run` の作業場所で前後を測る受け入れ条件の文。数値か値が空なら None。"""
    if asked is None:
        return None
    metric, value = (" ".join(str(asked[k]).split()) for k in ("metric", "value"))
    text = f"マージの前に、`ndf run` の作業場所で {metric} を直す前と後で測り、起票の時の値（{value}）より良くなったことを PR に書く"
    return text if metric and value else None


def is_remeasure(text: str) -> bool:
    """`check:` の行の文 `text` が、改善の測り直しか。"""
    return bool(_UNDATED.match(text) or _DATED.match(text))


def is_effect(text: str) -> bool:
    """`check:` の行の文 `text` が、Vision への提案の効き目を測る行か。"""
    return is_remeasure(text) and _AS_PROPOSED in text


def is_records(text: str) -> bool:
    """`check:` の行の文 `text` が、AI を呼ばずに `ndf run` の記録などから測る行か。"""
    return text.startswith(f"{start_conditions.CHECK}: {RECORDS}: ")


def dated(text: str, released: date) -> str:
    """日付の決まっていない測り直しの行を、`released` から数えた日付の行にする。ほかの行と日付の決まった行はそのまま。"""
    found = _UNDATED.match(text)
    if found is None:
        return text
    days = int(found[2])
    after = _AFTER_RELEASE.format(days=days)
    return f"{found[1]}{released + timedelta(days=days)} 以降（{after}）に{text[found.end() :]}"


def undated(text: str) -> str:
    """日付の決まった測り直しの行を、日付の決まっていない行に戻す（リリースの日から数え直す）。ほかの行はそのまま。"""
    return _DATED.sub(lambda m: f"{m[1]}{_AFTER_RELEASE.format(days=m[2])}に", text)


def _row_due(text: str, today: date) -> bool:
    found = _NOT_BEFORE.match(text)
    if found is None:
        return not is_remeasure(text)  # 日付の決まっていない測り直しは、リリースが日付を書くまで待つ
    try:
        return today >= date.fromisoformat(found[2])
    except ValueError:  # noqa: NDF401 利用者の入力: 人が書いた無い日付（2 月 30 日など）では待たせない
        return True


def due_rows(rows: Sequence[Mapping[str, Any]], today: date) -> list[dict[str, Any]]:
    """確かめる行 `rows`（文は `text`）のうち、`today` に確かめてよいもの。"""
    return [dict(r) for r in rows if _row_due(str(r["text"]), today)]


def kept_unmet(body: str, unmet: Sequence[str]) -> list[str]:
    """実装の AI が満たせなかったと回答した条件 `unmet` に、本文 `body` の受け入れ条件の測り直しの行を必ず入れたもの。
    測り直しはマージの前に満たせないので、AI が落としても残し、AI が書いた測り直しの行（文を変えたものも）は本文の文に置き換える。"""
    rows = [text for text in criteria_marks.open_criteria(body) if is_remeasure(text)]
    return [
        *(u for u in unmet if not (rows and _REWORDED.match(" ".join(u.split())))),
        *rows,
    ]
