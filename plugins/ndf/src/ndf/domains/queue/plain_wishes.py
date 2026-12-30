"""`ndf supervisor --ask` の要望のうち、流す・待機中の順を変えるだけのものを、判断の AI を呼ばずにキューの並びへ写す（#7197）。

要望の文のすべてが、次の形の文（`。` か改行で区切る）だけで書かれているときに限る。1 つでも読めない文があれば、その要望は判断の AI に渡す
（読めた所だけを反映して、残りを黙って捨てないため）。頭の「オーナーの指示:」は読み飛ばし、「理由:」から後は理由として反映に使わない。
`#番号` は、Redmine のチケットの `#R番号`・`redmine#番号`・`R#番号` でもよい（#7152）。

| 文の形 | 反映 |
| --- | --- |
| `#1 #2 を流す`・`#1 を先に流して` | 挙げた順でキューの先頭に置く。キューに無ければ足す |
| `#1 を先に`・`#1 を先頭で流す`・`#1 は急ぎ`・`#1 をキューの先頭に置く` | 待機中の Issue を挙げた順でキューの先頭に置く |
| `#1 を #2 より先に（流す）` | `#1` を、待機中の `#2` の直前に置く |
| `#1 を #2 の次に（流す）`・`#2 の次に、#1 #3 の順で流す` | 挙げた順で `#2` の直後に置く。`#2` を流していればキューの先頭に置く |
| `実行中のものは止めない` | 何もしない（もともと止めない） |

「流す」と書いていない要望は、挙げた Issue がすべて待機中のときだけ読む。確かめ待ちの Issue を流す要望は、残る確かめを読む必要があるので AI に渡す。
流せるか（範囲・blocked by・承認待ち・条件待ち・止まりの捌き）は、判断の回答と同じ口（`settle.settle_answer`）が決める。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.domains.queue import judge_materials
from ndf.domains.queue.shape import handing_over, open_asks, verifying_issues
from ndf.domains.queue.wish_runs import OWN_MARK, issue_numbers, names_repo

_REF = rf"{OWN_MARK}\d+"
_REFS = rf"(?P<refs>{_REF}(?:\s*[、,・と]?\s*{_REF})*)"
_ANCHOR = rf"(?P<anchor>{_REF})"
_SOON = r"(?:先に|最初に|優先して|最優先で|急ぎで|急いで|至急|次に空いた\S{1,4}で)"
_RUN = r"(?P<run>流す|流して(?:ください|下さい)?|流し直す|流し直して(?:ください|下さい)?)"
_PUT = r"(?:置く|置いて|移す|移して|戻す|戻して|始める|始めて)(?:ください|下さい)?"
_TOP = r"(?:キューの)?先頭[にへで](?:置き|移し)?(?:、?次に空いた\S{1,4}で)?"
FRONT, BEFORE, AFTER, NOTHING = "front", "before", "after", "nothing"
# 文の形 → 置く所
_FORMS = tuple(
    (re.compile(form), place)
    for form, place in (
        (rf"{_REFS}\s*を[、\s]*(?P<how>この順で|{_SOON}|{_TOP})?、?{_RUN}", FRONT),
        (rf"{_REFS}\s*を[、\s]*(?:{_SOON}|{_TOP})(?:{_PUT})?", FRONT),
        (rf"{_REFS}\s*は、?(?:急ぎ|至急|最優先)(?:です|で)?", FRONT),
        (rf"{_REFS}\s*を[、\s]*{_ANCHOR}\s*より(?:も)?[先前]に(?:{_RUN}|{_PUT})?", BEFORE),
        (rf"{_REFS}\s*を[、\s]*{_ANCHOR}\s*の次に(?:{_RUN}|{_PUT})?", AFTER),
        (rf"{_ANCHOR}\s*の次に[、\s]*{_REFS}\s*(?:を(?:この順で)?|の順で)(?:{_RUN}|{_PUT})", AFTER),
        (r"(?:実行中|流している)の?(?:もの|Issue)は止めない", NOTHING),
    )
)
_ONLY_RUN = "how"  # 「流す」だけの文と、順も決めた文を分ける組の名前（`_FORMS` の 1 行目）
_HEAD = re.compile(r"^\s*(?:オーナーの)?(?:指示|要望)[:：]\s*")
WHY = re.compile(r"(?:^|(?<=[。\n]))\s*理由[:：]")
_SENTENCE = re.compile(r"[。\n]")


class Placement(NamedTuple):
    """要望の 1 文が頼んだ置き方: 挙げた Issue・置く所・目印の Issue・流すと書いたか・順を決めたか（「#1 を流す」だけなら偽）。"""

    numbers: list[int]
    place: str
    anchor: Optional[int]
    runs: bool
    ordered: bool


def said_sentences(text: str) -> list[str]:
    """要望の文 `text` の、頭の前置きと理由を除いた文の並び。"""
    said = WHY.split(_HEAD.sub("", text), maxsplit=1)[0]
    return [s.strip() for s in _SENTENCE.split(said) if s.strip()]


def read_sentence(sentence: str) -> Optional[Placement]:
    """要望の 1 文が頼んだ置き方。決まった形の文でなければ None。"""
    found, place = next(((m, p) for form, p in _FORMS if (m := form.fullmatch(sentence))), (None, NOTHING))
    if found is None:
        return None
    parts = found.groupdict()
    anchor = issue_numbers(parts["anchor"])[0] if parts.get("anchor") else None
    ordered = place != NOTHING and not (_ONLY_RUN in parts and parts[_ONLY_RUN] is None)
    return Placement(issue_numbers(parts["refs"]) if "refs" in parts else [], place, anchor, bool(parts.get("run")), ordered)


def moved_queue(
    queue: Sequence[int], numbers: Sequence[int], place: str, anchor: Optional[int], running: Sequence[int]
) -> Optional[list[int]]:
    """`numbers` を置き直したキュー。目印 `anchor` が待機中でなければ None（流している Issue の次なら先頭に置く）。"""
    rest = [n for n in queue if n not in numbers]
    if place == FRONT or (place == AFTER and anchor in running):
        return [*numbers, *rest]
    if anchor not in rest:
        return None
    spot = rest.index(anchor) + (place == AFTER)
    return [*rest[:spot], *numbers, *rest[spot:]]


def _after_sentence(entry: Mapping[str, Any], queue: list[int], sentence: str) -> Optional[list[int]]:
    """要望の 1 文を反映したキュー。決まりで読めなければ None。"""
    asked = read_sentence(sentence)
    if asked is None or asked.place == NOTHING:
        return None if asked is None else queue
    if not asked.runs and not set(asked.numbers) <= set(queue):
        return None
    if verifying_issues(entry) & set(asked.numbers):
        return None
    return moved_queue(queue, [n for n in asked.numbers if n not in entry["running"]], asked.place, asked.anchor, entry["running"])


def _after_wish(entry: Mapping[str, Any], queue: list[int], text: str) -> Optional[list[int]]:
    """要望の文 `text` を反映したキュー。決まりで読めない文があれば None。"""
    if names_repo(text):
        return None
    said, *whys = WHY.split(_HEAD.sub("", text), maxsplit=1)
    if any(set(issue_numbers(why)) - set(issue_numbers(said)) for why in whys):  # 理由が別の Issue にも触れていれば、頼みかもしれない
        return None
    sentences = said_sentences(text)
    if not any(issue_numbers(s) for s in sentences):
        return None
    out: Optional[list[int]] = queue
    for sentence in sentences:
        out = None if out is None else _after_sentence(entry, out, sentence)
    return out


def reordered(entry: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> Optional[list[int]]:
    """リポジトリに届いた要望 `wishes` を、届いた順に反映したキュー。決まりで読めない要望が 1 つでもあれば None（後の要望が前の要望を
    取り消すことがあるので、まとめて判断の AI に渡す）。"""
    queue: Optional[list[int]] = list(entry["queue"]) if wishes else None
    for wish in wishes:
        queue = None if queue is None else _after_wish(entry, queue, str(wish["text"]))
    return queue


def answer_of(
    entry: Mapping[str, Any], queue: Sequence[int], evidence: str = "要望の文だけで決まるので、AI を呼ばずに反映した"
) -> dict[str, Any]:
    """並び `queue` だけを変える、判断の回答と同じ形の値。人への質問は、流すと頼まれた Issue のもの以外を残す。"""
    schema = contracts.load_schema(judge_materials.SCHEMA)
    lists = [key for key in schema["required"] if schema["properties"][key].get("type") == "array"]
    kept = [a for a in open_asks(entry) if a["issue"] not in queue and a not in handing_over(entry)]  # 引き継ぐ途中の質問は計画が残す
    return {**{key: [] for key in lists}, "queue": list(queue), "ask": kept, "release": None, "evidence": evidence}
