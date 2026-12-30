"""`ndf supervisor --ask` の要望のうち、Issue を `#番号` で挙げて流すと頼んだもの（#6486）。

- 送る前: `owner/repo#番号` はそのリポジトリの計画へ宛て、`#番号` は打った所のリポジトリへ宛てる（`texts_by_repo`。#6715）。計画の側は
  `#番号` だけを自分の Issue と読むので、宛て先ごとに文の番号を書き直す
- `#番号` のほかに、Redmine のチケットの `#R番号`・`redmine#番号`・`R#番号` も同じ番号と読む（`OWN_MARK`。#7152）
- 送る前: 流すと頼んだ Issue が計画に無いリポジトリのもの（`unplanned_refusal`）・閉じている・無い番号（`send_refusal`）なら、送らずに理由を返す
- 判断の後: 流すと頼んだ開いた Issue は、判断の AI がキューへ入れなくてもキューへ足す（人の明示の指示。#6134 の名指しと同じ扱い）
- 判断の後: 要望ごとに、反映した（`reflected`）か断った（`refused`）かと理由（反映した要望では失敗した操作。#6730）を組む（`outcomes`）。判断の記録と `--wait` の事象に載る。
  要望が挙げて判断がキューに置いた Issue がキューに入らなければ、流す語が無い句で挙げていても断りにする（#6792）
- 判断の後: 先にマージすると頼んだ要望（`_asks_merge_first`）は、判断の回答の `merge_first` で列の順を変えたときだけ反映とし、ほかは理由を添えて断る（#6790）。
  括弧の中（Issue の題や説明）の語と、済んだマージ（「マージ済み」）は、マージの順の頼みに数えない（#6830）
- 判断の後: 流すと頼んだ Issue を判断が要望のとおり待たせた（計画の `holds`）なら、キューに無くても反映とする（#6830）

流すと頼んだかは、要望の文を句ごとに分け、流す語（`_RUN`）があり打ち消しの語（`NOT_RUN`）が無い句が挙げた番号で決める。
「#45 はやらない」「#3 を流さない」の番号は流すと頼んだことにしない。
急ぎと指定したかも同じく句ごとに、急ぎの語（`_URGENT`）で決める（`urgent_numbers`。#6820）。番号を挙げない要望でも、急ぎの語か
「今すぐ」（`_NOW`）があれば、ほかの要望とまとめるのを待たずに判断する（`hurried`。#7197）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

from ndf.core import tracker
from ndf.domains.queue.holds import holding
from ndf.domains.queue.shape import APPROVALS, issue_name

# 文が挙げた Issue: リポジトリ（`owner/repo`。付けていなければ None）と番号
Ref = tuple[Optional[str], int]
# 要望の文の句の区切り
CLAUSE = re.compile(r"[。、,，;；\n]")
# リポジトリを付けない番号の前の記号: `#` か、Redmine のチケットの記号。`owner/repo#R番号` と `my-redmine#番号` のように、名前に続く記号は後の形で読まない
OWN_MARK = rf"(?:(?<![A-Za-z0-9._-]){tracker.TICKET_MARK_FORMS}|#)"
# `#番号`（`OWN_MARK`）か `owner/repo#番号`。日本語の文に続けて書いた owner を取り違えないよう、ASCII の文字だけを読む
_ISSUE = re.compile(rf"(?:([A-Za-z0-9-]+/[A-Za-z0-9._-]+)#|{OWN_MARK})(\d+)")
# 流すと頼む語・流さないと頼む語
_RUN = re.compile(r"流す|流して|流そう|流したい|流し直")
NOT_RUN = re.compile(r"流さない|やらない|止め|やめ|後回し")
# マージの順を頼む句の、マージを指す語（「マージされたら」などの済んだ後の話と「マージ先」は除く）と、順を指す語
_MERGE = re.compile(r"マージ(?!され|した|済|して(?:から|いる)|後|の後|先(?!に|頭))|通す|通して(?!から)|通したい")
# 括弧の中（Issue の題や説明を添えた所）。マージの順の頼みを読む前に外す（#6830）
_ASIDE = re.compile(r"（[^（）]*）|\([^()]*\)|「[^「」]*」|『[^『』]*』")
_FIRST = re.compile(r"先に|先頭|最優先|優先|急|順")
# Issue を急ぎと指定する語と、その打ち消し（#6820）
_URGENT = re.compile(r"急ぎ|急ぐ|急いで|至急|最優先|緊急")
_NOT_URGENT = re.compile(r"急ぎ(?:では|じゃ)?な|急がな|急がず|(?:最優先|緊急|至急)(?:では|じゃ)な|外す|外して")
# 番号を挙げずに急ぐと頼む語（判断を待たせない。#7197）
_NOW = re.compile(r"今すぐ|いますぐ|すぐに|直ちに")
# `#` を付けずに書いた番号（「6825 は待たせる」）。日付・時刻・版数・`owner/repo#番号` の中の数は除く（#6830）
_BARE = re.compile(r"(?<![A-Za-z0-9_#/:.-])(\d+)(?![A-Za-z0-9_:.-])")
# 頼んだ位置に置けなかった記録で、挙げた文の後に続く文（#7696）
_UNPLACED = "」の順は変えない"
# 要望ごとの結果と、それを並べる判断の記録の項目
REFLECTED, REFUSED = "reflected", "refused"
WISHES = "wishes"
# 要望の結果の、挙げた Issue の反映した後の待機中の位置の項目（#7696）
POSITIONS = "positions"
# マージの列の先頭へ移せなかった記録に入る文（#6790）
_UNMOVED = "をマージの列の先頭へ移せない"
# 取り下げた版上げの質問への回答を断った記録で、挙げたバージョンの後に続く文（#6874）
_WITHDRAWN = "の版上げの質問は取り下げたので、回答を受け取らない"
# 判断の回答のとおりに、blocked by を待つ Issue（計画の `unblock`）から外した記録に入る文。要望の断りではない（#6639）
_REMOVED = "を blocked by 待ち（unblock）から外した"


def issues_named(text: str) -> list[Ref]:
    """文 `text` が挙げた Issue（挙げた順。重なりは 1 つ）。"""
    return list(dict.fromkeys((found[1], int(found[2])) for found in _ISSUE.finditer(text)))


def _run_refs(text: str) -> list[Ref]:
    """要望の文 `text` が流すと頼んだ Issue（挙げた順。重なりは 1 つ）。"""
    found = [ref for clause in CLAUSE.split(text) if _RUN.search(clause) and not NOT_RUN.search(clause) for ref in issues_named(clause)]
    return list(dict.fromkeys(found))


def issue_numbers(text: str) -> list[int]:
    """文 `text` がリポジトリを付けずに `#番号` で挙げた Issue の番号（挙げた順）。"""
    return [n for repo, n in issues_named(text) if repo is None]


def mentioned_numbers(wishes: Sequence[Mapping[str, Any]]) -> set[int]:
    """人の要望が `#番号` か、`#` を付けない番号で挙げた Issue（ほかのリポジトリの `owner/repo#番号` は入らない）。
    待たせる回答（`hold`）を受け取る相手に使う。人は「6825 は ... まで始めない」と `#` を付けずにも書く（#6830）。"""
    texts = [str(w["text"]) for w in wishes]
    return {n for t in texts for n in issue_numbers(t)} | {int(m) for t in texts for m in _BARE.findall(t)}


def run_numbers(text: str) -> list[int]:
    """要望の文 `text` が流すと頼んだ、リポジトリを付けない Issue の番号（挙げた順。重なりは 1 つ）。"""
    return [n for repo, n in _run_refs(text) if repo is None]


def urgent_numbers(text: str) -> list[int]:
    """要望の文 `text` が急ぎと指定した、リポジトリを付けない Issue の番号（挙げた順。#6820）。"""
    clauses = [c for c in CLAUSE.split(text) if _URGENT.search(c) and not NOT_RUN.search(c) and not _NOT_URGENT.search(c)]
    return list(dict.fromkeys(n for c in clauses for n in issue_numbers(c)))


def hurried(text: str) -> bool:
    """要望の文 `text` が急ぐか。急ぐ要望は、続けて届く要望を待たずに判断する（#7197）。"""
    return any((_URGENT.search(c) or _NOW.search(c)) and not _NOT_URGENT.search(c) for c in CLAUSE.split(text))


def gathered(wishes: Sequence[Mapping[str, Any]], at: datetime, gather: float) -> bool:
    """届いた要望を判断へ渡すか: 急ぐ要望があるか、最初の要望から `gather` 秒が経った（#7197）。届いた時刻の無い要望は待たせない。"""
    return gather == 0 or any(
        "at" not in w or hurried(str(w["text"])) or (at - datetime.fromisoformat(w["at"])).total_seconds() >= gather for w in wishes
    )


def names_repo(text: str) -> bool:
    """文 `text` に `owner/repo#番号` があるか。"""
    return any(repo is not None for repo, _n in issues_named(text))


def unplanned_refusal(text: str, names: Mapping[str, str]) -> Optional[str]:
    """要望の文 `text` が、計画に無いリポジトリの Issue を流すと頼んだら断る理由。`names` は計画のリポジトリ → `owner/repo`。"""
    planned = {name.lower() for name in names.values()}
    unknown = [f"{repo}#{n}" for repo, n in _run_refs(text) if repo is not None and repo.lower() not in planned]
    if not unknown:
        return None
    return f"{' '.join(unknown)} のリポジトリは計画に無いので流せない（計画にあるリポジトリ: {' '.join(names.values())}）"


def _text_for(text: str, home: str, target: str) -> str:
    """`home` で書いた要望の文を `target` から見た書き方にする: `target` の Issue は `#番号`（`home` で付けた記号は残す）、ほかは `owner/repo#番号`。"""

    def rewrite(found: re.Match[str]) -> str:
        repo = found[1] or home
        if repo.lower() != target.lower():
            return f"{repo}#{found[2]}"
        return found[0] if found[1] is None else f"#{found[2]}"

    return _ISSUE.sub(rewrite, text)


def texts_by_repo(text: str, main: str, names: Mapping[str, str]) -> dict[str, str]:
    """要望の文 `text` の宛て先（`names` のキー）→ そのリポジトリから見た書き方の文。`main` は打った所のリポジトリ。

    宛てるのは流すと頼んだ Issue のリポジトリ。`main` の Issue を挙げたか、流すと頼んだ Issue が無ければ `main` にも宛てる。"""
    mains = {name.lower(): key for key, name in reversed(names.items())}  # 同じリポジトリの clone が 2 つあれば先のもの
    mains[names[main].lower()] = main
    asked = [main if repo is None else mains[repo.lower()] for repo, _n in _run_refs(text)]
    own = any(repo is None or repo.lower() == names[main].lower() for repo, _n in issues_named(text))
    targets = dict.fromkeys([*([main] if own or not asked else []), *asked])
    return {target: _text_for(text, names[main], names[target]) for target in targets}


def run_requested(wishes: Sequence[Mapping[str, Any]]) -> list[int]:
    """届いた要望が流すと頼んだ Issue の番号（要望の順）。"""
    return list(dict.fromkeys(n for w in wishes for n in run_numbers(str(w["text"]))))


def send_refusal(repo: str, numbers: Sequence[int], facts: Sequence[Mapping[str, Any]], kind: Optional[str]) -> Optional[str]:
    """流すと頼んだ Issue `numbers` のうち、閉じている・無いものがあれば断る理由。`facts` は `repo` の管理先から読んだ Issue（`issue`・`closed`）、
    `kind` は管理先の種類（`tracker.kind_of`）。"""
    known = {int(f["issue"]): bool(f["closed"]) for f in facts}
    mark = tracker.mark_of(kind)
    closed = [f"{mark}{n}" for n in numbers if known.get(n)]
    missing = [f"{mark}{n}" for n in numbers if n not in known]
    parts = [f"{' '.join(closed)} は閉じている"] if closed else []
    parts += [f"{' '.join(missing)} は Issue に無い番号"] if missing else []
    if not parts:
        return None
    return f"{repo} で番号を引くと、{'・'.join(parts)}。流せないので、開いた Issue の番号を挙げて送り直す"


def with_requested(answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """判断の回答の `queue` の先頭へ、要望が流すと頼んだのに判断が入れなかった Issue を足した回答。"""
    missed = [n for n in run_requested(wishes) if n not in answer["queue"]]
    return {**answer, "queue": [*missed, *answer["queue"]]}


def removed_note(name: str, why: str) -> str:
    """計画の `unblock` から外した Issue の番号（`shape.issue_name` の形）と理由の 1 文。判断の記録の `errors` に残す。"""
    return f"{name} {_REMOVED}（{why}）"


def merge_first(answer: Mapping[str, Any]) -> list[int]:
    """判断がマージの列の先頭へ移すと回答した Issue（先にマージする順。#6790）。"""
    return list(dict.fromkeys(answer["merge_first"])) if "merge_first" in answer else []  # 前のバージョンの判断の回答は持たない


def unmoved(name: str) -> str:
    """マージの列の先頭へ移せなかった Issue の番号（`shape.issue_name` の形）の文。理由を添えて判断の記録の `errors` に残す。"""
    return f"{name} {_UNMOVED}"


def withdrawn_answer(versions: Sequence[str], released: str) -> str:
    """取り下げた質問のバージョン `versions` を挙げた回答を断る文。判断の記録の `errors` に残す。`released` は出たバージョン（#6874）。"""
    return f"{'・'.join(versions)} {_WITHDRAWN}（{released} が出た）。残った変更に必要なら、新しい材料でもう一度質問する"


def _withdrawn_reasons(text: str, errors: Sequence[str]) -> list[str]:
    """要望の文 `text` が挙げたバージョンを、取り下げた質問への回答として断った理由。"""
    return [e for e in errors if _WITHDRAWN in e and any(v in text for v in e.partition(" ")[0].split("・"))]


def says(text: str, words: re.Pattern[str]) -> bool:
    """文 `text` に、マージの順の頼みでない所で語 `words` があるか。括弧の中（Issue の題や説明）は読まない。"""
    return any(words.search(c) and not _MERGE.search(c) for c in CLAUSE.split(_ASIDE.sub("", text)))


def _asks_merge_first(text: str) -> bool:
    """要望の文 `text` に、先にマージすると頼む句があるか。"""
    said = _ASIDE.sub("", text)
    return any(_MERGE.search(c) and _FIRST.search(c) and not NOT_RUN.search(c) for c in CLAUSE.split(said))


def unplaced(sentence: str, why: str) -> str:
    """頼んだ位置に置けなかった文と理由。判断の記録の `errors` に残す（#7696）。"""
    return f"「{sentence}{_UNPLACED}: {why}"


def _place_reasons(text: str, errors: Sequence[str]) -> list[str]:
    """要望の文 `text` のうち、頼んだ位置に置けなかった文の理由。"""
    return [e for e in errors if _UNPLACED in e and e.partition(_UNPLACED)[0].removeprefix("「") in text]


def _order_reasons(text: str, moves: Sequence[int], errors: Sequence[str]) -> list[str]:
    """マージの順を頼んだ要望で、列の順を変えていない理由。変えたか、順を頼んでいなければ空。`moves` は判断が先頭へ移すと回答した Issue。"""
    asked = [n for n in issue_numbers(text) if n in moves]
    if not asked and _asks_merge_first(text):
        return ["判断が、この計画の Issue をマージの列の先頭へ移すと回答しなかったので、マージの順は変えていない"]
    return [r for n in asked for r in _reasons_for(n, errors) if _UNMOVED in r]


def _reasons_for(number: int, errors: Sequence[str]) -> list[str]:
    """判断の実行の失敗の理由のうち、Issue `number` を `#番号` か `#R番号` で挙げたもの。"""
    mark = re.compile(rf"#R?{number}(?!\d)")
    return [e for e in errors if mark.search(e)]


def _run_reasons(entry: Mapping[str, Any], number: int, errors: Sequence[str]) -> list[str]:
    """流すと頼んだ Issue がキューにも流している中にも、人の要望で待たせている中にも無ければ、その理由。あれば空。"""
    if number in {*entry["queue"], *entry["running"], *holding(entry)}:
        return []
    found, name = _reasons_for(number, errors), issue_name(entry, number)
    if found:
        return found
    if number in entry["blocked"]:
        return [f"{name} は開いた blocked by が残るので、閉じるまでキューに入れない"]
    asked = next((a["question"] for a in entry[APPROVALS] if a["issue"] == number), None)
    if asked is not None:
        return [f"{name} は本番へのマージの承認を待っているので、キューに入れない（{asked}）"]
    return [f"{name} はキューに入らなかった（判断が問うか閉じると回答したか、流せない状態にある）"]


def outcomes(
    entry: Mapping[str, Any],
    wishes: Sequence[Mapping[str, Any]],
    errors: Sequence[str],
    queued: Sequence[int] = (),
    moves: Sequence[int] = (),
) -> list[dict[str, Any]]:
    """要望ごとの結果（`text`・`at`・`result`・`reasons`・`positions`）。流すと頼んだ Issue か、要望が挙げて判断がキューに置いた（`queued`）Issue が
    キューか流している中に無いか（#6792）、先にマージすると頼んだのにマージの順が変わっていなければ（`moves` は判断が先頭へ移すと回答した
    Issue。#6790）か、取り下げた版上げの質問への回答なら（#6874）`refused`、ほかは `reflected`。挙げた Issue への操作を判断の実行が断ったら、その操作の失敗だけを `reasons` に添え、
    要望ごと断りにはしない（#6730）。計画の `unblock` から外した記録は、「#45 はやらない」を反映した結果でもあるので理由に数えない。
    頼んだ位置に置けなければ `refused`（#7696）。`positions` は要望が挙げた Issue の、反映した後の待機中の位置（1 から）。
    `entry` は判断を写して並べ直した後の計画。"""
    rows = []
    for wish in wishes:
        text = str(wish["text"])
        runs = list(dict.fromkeys([*run_numbers(text), *(n for n in issue_numbers(text) if n in queued)]))
        missed = [r for n in runs for r in _run_reasons(entry, n, errors)] + _order_reasons(text, moves, errors)
        missed += [*_withdrawn_reasons(text, errors), *_place_reasons(text, errors)]
        failed = [r for n in issue_numbers(text) for r in _reasons_for(n, errors) if _REMOVED not in r]
        result = REFUSED if missed else REFLECTED
        named = [n for n in dict.fromkeys(issue_numbers(text)) if n in entry["queue"]]
        positions = [{"issue": n, "position": entry["queue"].index(n) + 1} for n in named]
        reasons = list(dict.fromkeys([*missed, *failed]))
        rows.append({"text": text, "at": wish.get("at"), "result": result, "reasons": reasons, POSITIONS: positions})
    return rows
