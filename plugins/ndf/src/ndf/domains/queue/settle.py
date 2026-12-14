"""`ndf queue` の判断の回答を実行し、計画へ写す: 閉じる・まとめる・追記する・並べ替える・バージョンを出す・NDF の不具合の起票。

どれか 1 件の失敗は判断の記録の `errors` に残し、残りを続ける。

`ndf run` が本番へのマージの承認を待つ（`waiting`）Issue は、止まりとして数えず、承認の材料を添えて計画の `approvals` に置き、
人に問う（`--status` の asking）。人が `--ask` の要望で `#番号` を挙げて回答し、判断の AI が承認か却下かを読み取ったときだけ、
回答（`answers`）にして `ndf run <番号> --approve`（却下なら `--reject <理由>`）で流し直す。要望の無い判断では回答を書かない（#5918）。

`partial`（マージしたが満たしていない受け入れ条件が残った）で終わった Issue は、閉じず、流し直さず、待ち行列の外の
確かめ待ち（`verifying`）に置く。判断の AI が閉じる・待ち行列へ入れると回答しても、スクリプトが行わない。Issue の本文の `## 進行` に
人か AI が確かめの結果を書くと、材料で分かり、確かめ待ちを外れる（#5906）。残りにコードの作業があるか、マージの後に受け入れ条件が書き換えられた Issue は、
材料が確かめ待ちに載せないので流し直せる（`leftover.waits`。#6059）。

流してよい範囲の外の Issue は、判断の AI が回答しても閉じず、まとめず、待ち行列へ入れない。まとめ用の Issue は範囲へ入れる（#5958）。
書き込み権限の無い人が作成した、流してよいラベルの無い Issue も範囲の外に入る（`authors`。#6000）。

運用中のフェーズでは、判断の AI が閉じると回答した Issue を、人の要望が `#番号` で挙げていなければ閉じず、根拠を添えて人に問う（#6013）。
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue.scope import INSIDE, SCOPE
from ndf.domains.queue.shape import (
    ANSWERS,
    APPROVALS,
    RELEASE_ASK,
    RELEASE_HELD,
    RELEASE_STOP,
    UNBLOCK,
    VERIFYING,
    VERSIONED,
    drop_row,
    outside_scope,
    put_fix_first,
    replace_row,
    repeated_issues,
)
from ndf.domains.run import destination, halt

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 要望の中の Issue の番号
_ISSUE = re.compile(r"#(\d+)")
# 判断の AI が選べば自動で出すバージョン種別。ほかの種別と、承認が必要なリポジトリでは人に問う（#5904・#5920）
AUTO_LEVEL = "patch"
# 自動の PATCH を決めた直後の、待たせる理由の初めの値。`observe.read_release_hold` が測って書き換えるか外す（#6076）
UNMEASURED = "前のバージョンからの間隔をまだ測れていない（動いている版上げがあれば、終わってから測る）"


@contextmanager
def _collect_failure(errors: list[str], failure: str) -> Iterator[None]:
    """外の操作 1 件の失敗を `failure` と理由にして `errors` へ残し、残りの判断を続ける。"""
    try:
        yield
    except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
        errors.append(f"{failure}: {exc}")


def _named(wishes: Sequence[Mapping[str, Any]]) -> set[int]:
    """人の要望が `#番号` で挙げた Issue。"""
    return {int(n) for w in wishes for n in _ISSUE.findall(str(w["text"]))}


def _settle_approvals(entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]) -> None:
    """承認待ちへの回答を計画へ写す。回答とみなすのは、この判断に届いた人の要望が `#番号` で挙げた、承認を待つ Issue だけ。
    要望の無い判断で AI が回答しても、承認を書かない（AI が回答を作らない）。"""
    waiting = {a["issue"] for a in entry[APPROVALS]}
    named = _named(wishes)
    for item in answer[APPROVALS]:
        number = item["issue"]
        if number not in waiting or number not in named:
            errors.append(f"#{number} への承認の回答は、承認を待っていないか人の要望が #{number} を挙げていないので記録しない")
            continue
        replace_row(entry, ANSWERS, {"issue": number, "approved": bool(item["approved"]), "reason": item["reason"]})
        drop_row(entry, APPROVALS, number)


def _settle_verifying(entry: dict[str, Any], judged: Mapping[str, Any]) -> set[int]:
    """確かめ待ちを材料で直し、閉じない・流さない Issue の番号を返す。`## 進行` が書かれた Issue は確かめ待ちを外れる。"""
    if VERIFYING in judged:
        entry[VERIFYING] = [{"issue": v["issue"], "reason": v["reason"]} for v in judged[VERIFYING] if not v.get("progress")]
    return {v["issue"] for v in entry[VERIFYING]}


def _umbrella_body(merge: Mapping[str, Any]) -> str:
    members = "\n".join(f"- #{n}" for n in merge["issues"])
    return f"{merge['body']}\n\n## まとめた Issue\n\n{members}\n\n## まとめた根拠（ndf queue）\n\n{merge['evidence']}\n"


def _bug_text(bug: Mapping[str, Any]) -> str:
    return f"{bug['body']}\n\n## NDF の不具合と判断した根拠（ndf queue）\n\n{bug['evidence']}"


def _report_bugs(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], errors: list[str]) -> set[int]:
    """判断の AI が NDF の不具合と回答し、原因が NDF のコードにあると記録から確かめられた止まりだけを、NDF のリポジトリへ起票する
    （同じ題か同じ原因の Issue があれば追記。#6075）。起票できた止まりの Issue を計画の `blocked` に入れて番号を返し、
    次の周に GitHub の blocked by を読み直すまで流さない。"""
    reported: set[int] = set()
    for bug in answer["ndf_bugs"]:
        with _collect_failure(errors, f"#{bug['issue']} の止まりを NDF の不具合として起票できない"):
            fault = world.ndf_fault(main, bug["issue"])
            if fault is None:
                errors.append(f"#{bug['issue']} の止まりの原因が NDF のコードにあると記録から確かめられないので、起票しない")
                continue
            world.report_ndf(main, bug["issue"], fault, bug["title"], _bug_text(bug))
            reported.add(bug["issue"])
    entry["blocked"] = sorted({*entry["blocked"], *reported})
    return reported


def _settle_marks(entry: dict[str, Any], judged: Mapping[str, Any]) -> None:
    """材料のリポジトリの名前・起票元のラベルのある Issue を計画へ写す。"""
    if "repo" in judged:
        entry["name"] = judged["repo"]
    if "foreign" in judged:
        entry["foreign"] = list(judged["foreign"])


def _close_questions(judged: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], kept: set[int]) -> list[dict[str, Any]]:
    """運用中のフェーズで、閉じる前に人に問う質問（`asks` の形）。人の要望が `#番号` で挙げた Issue と `kept` は問わない。
    初期開発では空。フェーズの無いリポジトリは、開発方法論のとおり運用中として扱い、問う（#6013）。"""
    if "rules" not in judged or not destination.guarded(judged["rules"]["phase"]):
        return []
    skipped = kept | _named(wishes)
    return [
        {
            "issue": c["issue"],
            "question": f"運用中のフェーズなので問う。閉じてよいか（理由: {c['why']}。根拠: {c['evidence']}）。"
            f"例「#{c['issue']} を閉じる」「#{c['issue']} は閉じない」",
            "why": "approval",
        }
        for c in judged["answer"]["close"]
        if c["issue"] not in skipped
    ]


def _close_all(world: World, main: str, answer: Mapping[str, Any], kept: set[int], errors: list[str]) -> set[int]:
    """閉じると決めた Issue を閉じ、閉じた番号を返す。`kept`（流している・確かめ待ち・流してよい範囲の外・閉じる前に人に問う Issue）には触れない。"""
    closed: set[int] = set()
    for item in (c for c in answer["close"] if c["issue"] not in kept):
        with _collect_failure(errors, f"#{item['issue']} を閉じられない"):
            world.close(main, item["issue"], item["why"], item["evidence"])
            closed.add(item["issue"])
    return closed


def _merge_all(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], queue: list[int], errors: list[str]) -> list[int]:
    """まとめ用の Issue を起票し、待ち行列の中の組をそれに置き換えた待ち行列を返す。流してよい範囲の外の Issue を含む組はまとめない。"""
    for merge in (m for m in answer["merge"] if not outside_scope(entry, m["issues"])):
        with _collect_failure(errors, f"{', '.join(f'#{n}' for n in merge['issues'])} をまとめられない"):
            number = world.umbrella(main, merge["title"], _umbrella_body(merge))
            if entry.get(SCOPE) is not None:
                world.put_in_scope(main, number, entry[SCOPE])
            entry[INSIDE] = sorted({*entry[INSIDE], number})
            spots = [queue.index(n) for n in merge["issues"] if n in queue]
            queue = [n for n in queue if n not in merge["issues"]]
            queue.insert(min(spots) if spots else len(queue), number)
    return queue


def _add_blocked_by(world: World, main: str, entry: dict[str, Any], found: Sequence[Mapping[str, Any]], errors: list[str]) -> None:
    """判断の AI が見つけた順序（`issue` は `by` の結果を前提にする）を GitHub の blocked by へ足し、その Issue を流さない。"""
    for item in found:
        with _collect_failure(errors, f"#{item['issue']} の blocked by に #{item['by']} を足せない"):
            world.block(main, item["issue"], item["by"])
            entry["blocked"] = sorted({*entry["blocked"], item["issue"]})


def release_needs_approval(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まり（`rules`）で、本番へ入れる前に人の承認が必要か。決まりが無ければ偽（#5920）。"""
    if "rules" not in judged:
        return False
    return bool(judged["rules"]["approval"]["production"])


def release_unversioned(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まりで、版数を持たない（リリースの形の `versioned` が偽）か。決まりが無ければ偽（#5919）。"""
    form = judged["rules"].get("release") if "rules" in judged else None
    return form is not None and form[VERSIONED] is False


def _release_question(level: str, scope: Mapping[str, Any], approval: bool, unversioned: bool) -> str:
    """バージョンを出すかの質問の文。版数を持たないリポジトリでは幅を添えず、本番へ出すかだけを問う（#5919）。"""
    pulls = "".join(f" #{p['number']}" for p in scope["pulls"])
    why = "本番へ入れる前に承認が必要なリポジトリなので問う。" if approval else ""
    if unversioned:
        return (
            f"{why}本番へ出すか（{scope['since']} から {scope['lines']} 行・PR {len(scope['pulls'])} 本{pulls}）。"
            "ndf queue --ask で回答する（例「本番へ出す」「まだ出さない」）"
        )
    return (
        f"{why}{level} でバージョンを出すか（前のバージョン {scope['since']} から {scope['lines']} 行・PR {len(scope['pulls'])} 本{pulls}）。"
        f"ndf queue --ask で回答する（例「{level} で出す」「PATCH で出す」「まだ出さない」）"
    )


def _met(world: World, main: str, until: Optional[int], errors: list[str]) -> bool:
    """「まだ出さない」に添えた条件の Issue が閉じたか。条件が無いか、閉じたかを読めなければ偽（#6110）。"""
    met = False
    if until is not None:
        with _collect_failure(errors, f"「まだ出さない」に添えた条件の #{until} が閉じたかを読めない"):
            met = world.issue_closed(main, until)
    return met


def _stop(world: World, main: str, answer: Mapping[str, Any], errors: list[str]) -> dict[str, Any]:
    """人の「まだ出さない」の止め（`RELEASE_STOP`）。もう閉じている Issue を条件に添えたら、条件の無い止めにする
    （次の判断ですぐもう一度問わないため）。"""
    until = answer.get("release_until")
    return {"until": None if _met(world, main, until, errors) else until, "evidence": answer["evidence"]}


def _settle_release(world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], answered: bool, errors: list[str]) -> None:
    """バージョンを出す判断を計画へ写す。PATCH は出す。MINOR・MAJOR は質問（`release_ask`）にし、人の回答を受けたらそのバージョン種別で出す。
    リポジトリの決まりで本番へ入れる前に承認が必要（`release_needs_approval`）なら、PATCH も質問にする（#5920）。
    版数を持たないリポジトリ（`release_unversioned`）は幅を選ばず、出すかだけを決める。出すときは承認が必要なら質問にし、必要でなければ出す。
    `ndf run --release` は幅を求めるので PATCH で起動する（#5919）。

    自動の PATCH は、前のバージョンから最短の間隔が過ぎるまで待たせる（`RELEASE_HELD`）。人が出すと回答したものと、版数を持たないリポジトリは
    待たせない。待つ間に MINOR・MAJOR と決まったら、待たせた PATCH は質問に置き換える（#6076）。

    人の回答は `--ask` の要望で届き、判断の AI が `release_answered` で示す。要望が無い判断の `release_answered` は回答とみなさない。
    質問が出る前に届いた、バージョン種別まで決めた回答も回答として扱い、問わずに出す。「まだ出さない」は添えた条件（`release_until`）と一緒に
    `RELEASE_STOP` へ残し、人が出すと回答するか条件の Issue が閉じるまで、もう一度問わず出さない（#6110）。"""
    entry.setdefault(RELEASE_ASK, None)
    entry.setdefault(RELEASE_STOP, None)
    answer = judged["answer"]
    level, approval, unversioned = answer["release"], release_needs_approval(judged), release_unversioned(judged)
    if unversioned and level is not None:
        level = AUTO_LEVEL
    if answered and answer.get("release_answered"):
        stop = None if level is not None else _stop(world, main, answer, errors)
        entry[RELEASE_ASK], entry["release"], entry[RELEASE_HELD], entry[RELEASE_STOP] = None, level, None, stop
        return
    if entry[RELEASE_STOP] is not None:
        if not _met(world, main, entry[RELEASE_STOP]["until"], errors):
            entry[RELEASE_ASK], entry["release"], entry[RELEASE_HELD] = None, None, None
            return
        entry[RELEASE_STOP] = None  # 条件が満ちたので、この判断で 1 回だけもう一度問う
    if level is None or (level == AUTO_LEVEL and not approval):
        if level is not None:
            entry["release"], entry[RELEASE_HELD] = level, None if unversioned else UNMEASURED
        return
    scope: dict[str, Any] = {"since": None, "lines": None, "pulls": []}  # 量が測れなくても質問は出す
    with _collect_failure(errors, "前のバージョンからの変更の量を測れない"):
        scope = world.release_scope(main)
    question = _release_question(level, scope, approval, unversioned)
    told = {"evidence": answer["evidence"], "release_material": answer.get("release_material")}
    entry["release"] = None
    entry[RELEASE_ASK] = {"level": level, "question": question, **told, **scope}


def _append_all(world: World, main: str, answer: Mapping[str, Any], errors: list[str]) -> None:
    """判断の AI が返した補足を Issue の本文へ追記する。"""
    for item in answer["append"]:
        with _collect_failure(errors, f"#{item['issue']} の本文に追記できない"):
            world.append(main, item["issue"], item["text"])


def _unblock_candidates(entry: Mapping[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> list[int]:
    """blocked by が閉じたら流し直してよい Issue: 判断が流すと決めたもの・前から待つもの・止まったもの。

    人が止めた Issue と、人の要望が挙げたのに判断が待ち行列へ入れなかった Issue は入れない。まとめた Issue は、まとめ用の Issue が流れる。"""
    stuck = [s["issue"] for s in entry["stuck"] if s.get("state") != halt.USER_STOP]
    before = [n for n in (*entry[UNBLOCK], *entry["queue"], *stuck) if n not in _named(wishes)]
    merged = {n for m in answer["merge"] for n in m["issues"]}
    return [n for n in dict.fromkeys([*answer["queue"], *before]) if n not in merged]


def settle_answer(
    world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]
) -> list[str]:
    """判断の回答を実行して計画へ写し、失敗の理由を返す。`wishes` はこの判断に届いた、このリポジトリへの人の要望。"""
    answer = judged["answer"]
    errors: list[str] = []
    running = set(entry["running"])
    entry.setdefault(UNBLOCK, [])
    candidates = _unblock_candidates(entry, answer, wishes)
    verifying = _settle_verifying(entry, judged)
    errors += [f"#{c['issue']} は partial で確かめ待ちなので閉じない" for c in answer["close"] if c["issue"] in verifying]
    chosen = [*answer["queue"], *(c["issue"] for c in answer["close"]), *(n for m in answer["merge"] for n in m["issues"])]
    outside = outside_scope(entry, chosen)
    errors += [f"#{n} は流してよい範囲の外なので、流さない・閉じない・まとめない" for n in sorted(outside)]
    untouched = running | verifying | outside
    questions = _close_questions(judged, wishes, untouched)
    unclosed = {q["issue"] for q in questions}
    asks = [*(a for a in answer["ask"] if a["issue"] not in unclosed), *questions]
    closed = _close_all(world, main, answer, untouched | unclosed, errors)
    asked = {a["issue"] for a in asks}
    _settle_marks(entry, judged)
    _settle_approvals(entry, answer, wishes, errors)
    approving = {a["issue"] for a in entry[APPROVALS]} | {a["issue"] for a in entry[ANSWERS]}
    blocked = set(entry["blocked"]) | _report_bugs(world, main, entry, answer, errors)
    never = running | closed | asked | verifying | repeated_issues(entry) | approving | outside
    kept = never | blocked
    queue = _merge_all(world, main, entry, answer, [n for n in dict.fromkeys(answer["queue"]) if n not in kept], errors)
    _append_all(world, main, answer, errors)
    entry["queue"], entry["asks"] = queue, asks
    entry["stuck"] = [s for s in entry["stuck"] if s["issue"] not in set(queue) | closed | blocked]
    put_fix_first(entry)  # 判断の待ち行列でも、デフォルトブランチを直す Issue を先頭に保つ
    _settle_release(world, main, entry, judged, answered=bool(wishes), errors=errors)
    _add_blocked_by(world, main, entry, answer["blocked_by"], errors)
    entry[UNBLOCK] = [n for n in candidates if n in entry["blocked"] and n not in never]
    return errors
