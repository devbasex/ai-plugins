"""`ndf supervisor` の判断の回答を実行し、計画へ写す: 閉じる・まとめる・追記する・並べ替える・バージョンを出す・NDF の不具合の起票。

どれか 1 件の失敗は判断の記録の `errors` に残し、残りを続ける。

キューは回答の `queue` の順に並べ、前のキューにあって回答が外す理由（`drop`）を書かなかった Issue をその後ろに残す（#6255）。
人が `ndf supervisor --order` で並べた Issue どうしの前後は、回答の順に当てはめ直して保つ。この判断に届いた要望が `#番号` で挙げた Issue は、
新しい方（要望）に従うので人の並び順から外す。通常の Issue と確かめの Issue の並びが目安（3 : 2）からかたよれば、人が並べていない
Issue を並べ直す（`queue_order`。#6624）。計画が起票した確かめの Issue は、判断の AI が回答しても閉じない。

`ndf run` が本番へのマージの承認を待つ（`waiting`）Issue は、止まりとして数えず、承認の材料を添えて計画の `approvals` に置き、
人に問う（`--status` の asking）。PR の先頭が進んだものは、周が回答なしで流し直して材料を作り直す（`answers`。#6590）。
人が `--ask` の要望で `#番号` を挙げて回答し、判断の AI が承認か却下かを読み取ったときだけ、回答（`answers`）にして `ndf run <番号> --approve`（却下なら `--reject <理由>`）で流し直す。要望の無い判断では回答を書かない（#5918）。

`partial`（マージしたが満たしていない受け入れ条件が残った）で終わった Issue は、閉じず、流し直さず、キューの外の
確かめ待ち（`verifying`）に置く。判断の AI が閉じる・キューへ入れると回答しても、スクリプトが行わない。Issue の本文の `## 進行` に
人か AI が確かめの結果を書くと、材料で分かり、確かめ待ちを外れる（#5906）。残りにコードの作業があるか、マージの後に受け入れ条件が書き換えられた Issue は、
材料が確かめ待ちに載せないので流し直せる（`leftover.waits`。#6059）。マージ済みの設計に「変更要求」の回答がある Issue も、設計を直すので載せない（#7192）。

流してよい範囲の外の Issue は、判断の AI が回答しても閉じず、まとめず、キューへ入れない。流している Issue はまとめず、
承認・回答を待つ Issue は閉じない（#6235）。まとめ用の Issue は範囲へ入れる（#5958）。
本人のほかの人が書いた内容の確かめか承認を待つ Issue も範囲の外に入る（`admission`。#7597）。
人の要望が `#番号` で名指しした Issue は範囲に入れ、判断が流すと決めれば、計画が持つ間（着手の条件を待つ間も。#7613）は範囲の外でも流す（`named`。#6134）。
要望が流すと頼んだ Issue は、判断がキューへ入れなくてもキューへ足す（`wish_runs`。#6486）。
要望が先にマージすると頼んだ Issue（回答の `merge_first`）は、マージの列の先頭へ移す。移せなければ理由を `errors` に残す（#6790）。

人の要望が承認の前にマージしないと求めた Issue（回答の `require_approval`）には、その指定のラベル `ndf: approve-before-merge` を付ける。
`ndf run` は PR を下書きで出し、マージの前に承認を待つ（#6300）。承認を版上げの PR で取る設定ではこのラベルが効かないので、付けずに
受け入れ条件へ要求の承認の行を足し、追記からも承認の前にマージしないと求める文を除く（#6587）。

本文の `## 着手の条件` が揃うのを待つ Issue（`waits`）は、判断の AI が回答してもキューへ入れない（#6154）。
人に問う（`ask`）と回答しても、閉じる前に問う質問になっても問わず、人の作業待ち・条件待ちのまま出す（#6423）。

前の判断が人に出した質問は、判断の AI が返し直さなくても、回答を受けるまで残す（`_left_asks`。#8041）。

人の要望が `#番号` で挙げて人の作業を待つと回答した Issue（回答の `wait_human`）は、本文の `## 着手の条件` に人の作業を書いて条件待ちにし、
その判断から問わず流さない。条件待ちは本文とラベルが持つので、周の境とバージョンの更新の後も残る。本文の `## 進行` に結果が書かれたら、
流さずに判断し直す（`people`。#6330）。

同じ失敗の繰り返しで流すのをやめた Issue は、人の要望が `#番号` で挙げ、判断が流すと決めたときだけ、その種類を外してキューへ戻す。
閉じた Issue は戻さない（`failures.release_named_repeated`。#6364）。

人の要望が `#番号` で挙げて、ある Issue が始まる（か閉じる）まで待たせると回答した Issue（回答の `hold`）は、計画の `holds` に残し、
条件が揃うまで、後の判断がキューへ入れると回答してもキューへ入れない。人が流すと頼み直したら待たせるのをやめる（`holds`。#6628）。

子の Issue を持つ Issue は、`ndf run` では終えられないので、判断の AI が回答してもキューへ入れない（#6127）。

バージョンを出す扱いは `settle_release` にある。止まった Issue・条件待ちの `decide:` と `human:` の行の捌きは `referee` にある（#6488）。

運用中のフェーズでは、判断の AI が閉じると回答した Issue を、人の要望が `#番号` で挙げていなければ閉じず、根拠を添えて人に問う（#6013）。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ndf.core import approval_route, branch_strategy
from ndf.domains.queue import (
    admission,
    ask_target,
    asked_places,
    authors,
    filed,
    holds,
    instructions,
    open_pulls,
    queue_order,
    referee,
    release_fixes,
    split_places,
    verify_cycle,
    wish_runs,
)
from ndf.domains.queue.answers import HELD
from ndf.domains.queue.failures import release_named_repeated
from ndf.domains.queue.scope import NAMED
from ndf.domains.queue.settle_release import collect_failure as _collect_failure
from ndf.domains.queue.settle_release import named_issues as _named
from ndf.domains.queue.settle_release import settle_release_answer
from ndf.domains.queue.start_waits import people_row
from ndf.domains.queue.shape import (
    person_held,
    ANSWERS,
    APPROVALS,
    FACTS,
    ORDER,
    ORDER_HEAD,
    PARENTS,
    PEOPLE,
    UNAPPROVED,
    UNBLOCK,
    URGENT,
    VERIFYING,
    WAITS,
    chosen_checks,
    debt_issues,
    drop_row,
    drop_rows,
    handed_issues,
    handing_over,
    held_here,
    issue_name,
    named_in_plan,
    outside_scope,
    put_fix_first,
    replace_row,
    repeated_issues,
    urgent_issues,
    verify_filed,
    verify_issues,
    unapproved_issues,
    verifying_issues,
    waiting_issues,
)
from ndf.domains.run import approval_text, halt, on_github

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def _settle_approvals(entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]) -> None:
    """承認待ちへの回答を計画へ写す。回答とみなすのは、この判断に届いた人の要望が `#番号` で挙げた、承認を待つ Issue だけ。
    要望の無い判断で AI が回答しても、承認を書かない（AI が回答を作らない）。"""
    # GitHub の上で待つもの・遊んで確かめる回答を待つもの・まだ問わないもの（#6399）は回答で進まない
    waiting = {a["issue"] for a in entry[APPROVALS] if on_github.awaited_elsewhere(a["approval"]) is None and not a.get(HELD)}
    named = _named(wishes)
    for item in answer[APPROVALS]:
        number = item["issue"]
        if number not in waiting or number not in named:
            errors.append(
                f"{issue_name(entry, number)} への承認の回答は、承認を待っていないか人の要望が {issue_name(entry, number)} を挙げていないので記録しない"
            )
            continue
        replace_row(entry, ANSWERS, {"issue": number, "approved": bool(item["approved"]), "reason": item["reason"]})
        drop_row(entry, APPROVALS, number)


def _settle_verifying(entry: dict[str, Any], judged: Mapping[str, Any], errors: list[str]) -> set[int]:
    """確かめ待ちを材料で直し、閉じない・流さない Issue の番号を返す。`## 進行` が書かれた Issue は確かめ待ちを外れる。
    判断が閉じる・流すと選んだものは、行わない理由を `errors` へ足す（着手の条件も待つ Issue の流さない理由は、そちらで足す。#7192）。"""
    if VERIFYING in judged:
        entry[VERIFYING] = [{"issue": v["issue"], "reason": v["reason"]} for v in judged[VERIFYING] if not v.get("progress")]
    verifying, answer = {v["issue"] for v in entry[VERIFYING]}, judged["answer"]
    _add_refusals(entry, errors, [c["issue"] for c in answer["close"]], verifying, "は partial で確かめ待ちなので閉じない")
    why = "は partial で確かめ待ちなので、残りの条件が満たされるまで流さない"
    _add_refusals(entry, errors, answer["queue"], verifying - waiting_issues(entry), why)
    return verifying


def _umbrella_body(entry: Mapping[str, Any], merge: Mapping[str, Any]) -> str:
    members = "\n".join(f"- {issue_name(entry, n)}" for n in merge["issues"])
    return f"{merge['body']}\n\n## まとめた Issue\n\n{members}\n\n## まとめた根拠（ndf supervisor）\n\n{merge['evidence']}\n"


def _bug_text(bug: Mapping[str, Any]) -> str:
    return f"{bug['body']}\n\n## NDF の不具合と判断した根拠（ndf supervisor）\n\n{bug['evidence']}"


def _report_bugs(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], errors: list[str]) -> set[int]:
    """判断の AI が NDF の不具合と回答し、原因が NDF のコードにあると記録から確かめられた止まりだけを、NDF のリポジトリへ起票する
    （同じ題か同じ原因の Issue があれば追記。#6075）。起票できた止まりの Issue を計画の `blocked` に入れて番号を返し、
    次の周に GitHub の blocked by を読み直すまで流さない。"""
    reported: set[int] = set()
    for bug in answer["ndf_bugs"]:
        with _collect_failure(errors, f"{issue_name(entry, bug['issue'])} の止まりを NDF の不具合として起票できない"):
            fault = world.ndf_fault(main, bug["issue"])
            if fault is None:
                errors.append(
                    f"{issue_name(entry, bug['issue'])} の止まりの原因が NDF のコードにあると記録から確かめられないので、起票しない"
                )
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


def _close_questions(
    entry: Mapping[str, Any], judged: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], kept: set[int]
) -> list[dict[str, Any]]:
    """運用中のフェーズで、閉じる前に人に問う質問（`asks` の形）。人の要望が `#番号` で挙げた Issue と `kept` は問わない。
    初期開発では空。フェーズの無いリポジトリは、開発方法論のとおり運用中として扱い、問う（#6013）。"""
    if "rules" not in judged or not approval_route.guarded(judged["rules"]["phase"]):
        return []
    skipped = kept | _named(wishes)
    return [
        {
            "issue": c["issue"],
            "question": f"運用中のフェーズなので問う。閉じてよいか（理由: {c['why']}。根拠: {c['evidence']}）。"
            f"例「{issue_name(entry, c['issue'])} を閉じる」「{issue_name(entry, c['issue'])} は閉じない」",
            "why": "approval",
        }
        for c in judged["answer"]["close"]
        if c["issue"] not in skipped
    ]


def _close_all(world: World, main: str, entry: Mapping[str, Any], answer: Mapping[str, Any], kept: set[int], errors: list[str]) -> set[int]:
    """閉じると決めた Issue を閉じ、閉じた番号を返す。`kept`（流している・確かめ待ち・承認か回答を待つ・流してよい範囲の外・
    閉じる前に人に問う Issue）には触れない。"""
    closed: set[int] = set()
    for item in (c for c in answer["close"] if c["issue"] not in kept):
        with _collect_failure(errors, f"{issue_name(entry, item['issue'])} を閉じられない"):
            world.close(main, item["issue"], item["why"], item["evidence"])
            closed.add(item["issue"])
    return closed


def _merge_all(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], queue: list[int], errors: list[str]) -> list[int]:
    """まとめ用の Issue を起票し、キューの中の組をそれに置き換えたキューを返す。流してよい範囲の外の Issue を含む組はまとめない。
    流している Issue を含む組もまとめない（元の Issue が流れ続け、同じ中身を 2 本流すことになる。#6235）。"""
    running = {*entry["running"], *handed_issues(entry)}
    for merge in answer["merge"]:
        flowing = sorted(running.intersection(merge["issues"]))
        if flowing:
            errors.append(f"{', '.join(issue_name(entry, n) for n in flowing)} は流しているのでまとめない")
            continue
        if outside_scope(entry, merge["issues"]):
            continue
        with _collect_failure(errors, f"{', '.join(issue_name(entry, n) for n in merge['issues'])} をまとめられない"):
            number = world.umbrella(main, merge["title"], _umbrella_body(entry, merge))
            if world.is_sub_repository(main):  # まとめた Issue の必要な理由を写す（#7104）
                world.give_reason(main, number, merge["issues"])
            filed.put_number(world, main, entry, number)
            release_fixes.move_fixes(entry, merge["issues"], [number])
            spots = [queue.index(n) for n in merge["issues"] if n in queue]
            queue = [n for n in queue if n not in merge["issues"]]
            queue.insert(min(spots) if spots else len(queue), number)
    return queue


def _add_blocked_by(world: World, main: str, entry: dict[str, Any], found: Sequence[Mapping[str, Any]], errors: list[str]) -> None:
    """判断の AI が見つけた順序（`issue` は `by` の結果を前提にする）を GitHub の blocked by へ足し、その Issue を流さない。"""
    for item in found:
        with _collect_failure(errors, f"{issue_name(entry, item['issue'])} の blocked by に {issue_name(entry, item['by'])} を足せない"):
            world.block(main, item["issue"], item["by"])
            entry["blocked"] = sorted({*entry["blocked"], item["issue"]})


def _remove_blocked_by(
    world: World, main: str, entry: dict[str, Any], found: Sequence[Mapping[str, Any]], outside: set[int], errors: list[str]
) -> None:
    """判断の AI が外すと決めた blocked by を GitHub から外し、理由を本文に残す（#6117）。相手は回答のリポジトリ（`repo`。計画の
    リポジトリなら null）と番号で見分ける。外した後に読み直し、まだ残れば理由を残さずに誤りにする。開いた blocked by が残らなければ
    計画の `blocked` から外し、同じ判断でキューへ入れられるようにする（#6769）。流してよい範囲の外（`outside`）の Issue には触れない。"""
    for item in (i for i in found if i["issue"] not in outside):
        issue, by = item["issue"], item["by"]
        repo = item["repo"] if "repo" in item else None  # 前のバージョンの判断の回答は持たない
        name = issue_name(entry, by) if repo is None else f"{repo}#{by}"
        with _collect_failure(errors, f"{issue_name(entry, issue)} の blocked by から {name} を外せないか、理由を本文に残せない"):
            target = world.unblock(main, issue, by, repo).lower()
            left = next((f["blocked_by"] for f in world.issue_facts(main, [issue])), [])
            if any(b["repo"].lower() == target and b["number"] == by for b in left):
                raise RuntimeError(f"外した後も blocked by に {name} が残る")
            heading = f"## ndf supervisor が blocked by から {name} を外した理由"
            world.rewrite(main, issue, heading, f"{heading}\n\n{item['evidence']}\n")
            if not left:
                entry["blocked"] = [n for n in entry["blocked"] if n != issue]


def _recheck_queued(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], errors: list[str]) -> list[int]:
    """判断がキューに置いたのに計画で blocked の Issue は、blocked by を読み直し、開いた blocked by が残らなければ `blocked` から外して、
    計画の `blocked` を返す。人が blocked by を外しても `updated_at` が変わらず、写しの古い集計で流せる Issue を待たせないため（#6792）。"""
    stale = [n for n in dict.fromkeys(answer["queue"]) if n in entry["blocked"]]
    if not stale:
        return entry["blocked"]
    with _collect_failure(errors, f"{' '.join(issue_name(entry, n) for n in stale)} の blocked by を読み直せない"):
        still = set(world.blocked(main, stale))
        entry["blocked"] = [n for n in entry["blocked"] if n not in stale or n in still]
    return entry["blocked"]


def _approved_at_release(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まりで、承認を版上げの PR で取るか。決まりか設定が無ければ偽（`destination.approved_at_release` と同じ）。"""
    if "rules" not in judged or "approval" not in judged["rules"]:
        return False
    target = judged["rules"]["approval"].get("target")
    return target is not None and target != branch_strategy.PRODUCTION_PR


def _require_approvals(
    world: World, main: str, entry: Mapping[str, Any], answer: Mapping[str, Any], at_release: bool, errors: list[str]
) -> None:
    """人の要望が承認の前にマージしないと求めた Issue に、その指定のラベルを付ける（#6300）。承認を版上げの PR で取る設定（`at_release`）では
    ラベルが効かないので、要求の承認を求める行を受け入れ条件に足す（#6587・#7077）。流してよい範囲の外の Issue には触れない。"""
    wanted = answer["require_approval"] if "require_approval" in answer else []  # 前のバージョンの判断の回答は持たない
    outside = outside_scope(entry, wanted)
    errors += [f"{issue_name(entry, n)} は流してよい範囲の外なので、承認の前にマージしない指定を付けない" for n in sorted(outside)]
    for number in (n for n in wanted if n not in outside):
        with _collect_failure(errors, f"{issue_name(entry, number)} に承認の前にマージしない指定を付けられない"):
            if at_release:
                world.require_requirement(main, number)
            else:
                world.require_approval(main, number)


def _append_all(world: World, main: str, entry: Mapping[str, Any], answer: Mapping[str, Any], at_release: bool, errors: list[str]) -> None:
    """判断の AI が返した補足を Issue の本文へ追記する。止まった Issue へは、止まった工程を添えて前の補足を置き換えさせる（#6245）。
    承認を版上げの PR で取る設定（`at_release`）では、効かない約束になる、承認の前にマージしないと求める文を除く（#6587）。
    確かめの Issue へは追記しない。`ndf verify` が読むのは「確かめる行」のセクションだけで、セクションの外に足した行は確かめられずに残る（#7188）。"""
    checks = verify_issues(entry)
    steps = {s["issue"]: s.get("step") for s in entry["stuck"]}
    for item in answer["append"]:
        text = approval_text.without_asks(item["text"], item["issue"]) if at_release else item["text"]
        if not text or item["issue"] in open_pulls.planned(entry):  # 作者が書いた PR の本文には書き足さない（#7119）
            continue
        if item["issue"] in checks:
            errors.append(
                f"{issue_name(entry, item['issue'])} は確かめの Issue なので追記しない。元の Issue に残る check: の行は、ndf supervisor が集め直す"
            )
            continue
        with _collect_failure(errors, f"{issue_name(entry, item['issue'])} の本文に追記できない"):
            world.append(main, item["issue"], text, steps.get(item["issue"]))


def _move_first(
    world: World,
    main: str,
    entry: Mapping[str, Any],
    answer: Mapping[str, Any],
    wishes: Sequence[Mapping[str, Any]],
    errors: list[str],
) -> None:
    """人の要望が挙げた急ぎの Issue（回答の `merge_first`）を、挙げた順のままマージの列の先頭へ移す。列の順が変わらなければ理由を残す（#6790）。"""
    named = _named(wishes)
    for number in reversed(wish_runs.merge_first(answer)):  # 後に移したものほど先に並ぶ
        name = issue_name(entry, number)
        with _collect_failure(errors, wish_runs.unmoved(name)):
            why = world.move_first(main, number) if number in named else f"人の要望が {name} を挙げていない"
            if why is not None:
                errors.append(f"{wish_runs.unmoved(name)}: {why}")


def _drop_whys(answer: Mapping[str, Any]) -> dict[int, str]:
    """判断が外すと回答した（`drop`）Issue → 理由。`queue` にもある Issue は流すと決めたとみなし、入れない。"""
    rows = answer["drop"] if "drop" in answer else []  # 前のバージョンの判断の回答は持たない
    return {d["issue"]: d["why"] for d in rows if d["issue"] not in answer["queue"]}


def _merge_members(answer: Mapping[str, Any]) -> set[int]:
    """判断がまとめると回答した Issue。"""
    return {n for m in answer["merge"] for n in m["issues"]}


def _put_aside(answer: Mapping[str, Any]) -> set[int]:
    """判断がその Issue のままでは流さないと決めたもの（外す・まとめる）。"""
    return {*_drop_whys(answer), *_merge_members(answer)}


def _unblock_candidates(entry: Mapping[str, Any], answer: Mapping[str, Any]) -> list[int]:
    """blocked by が閉じたら流し直してよい Issue: 判断が流すと決めたもの・前から待つもの・止まったもの。

    人が止めた Issue と、判断が外すと回答した Issue は入れない。人の要望が番号に触れただけでは外さない（#6639）。
    まとめた Issue は、まとめ用の Issue が流れる。"""
    stuck = [s["issue"] for s in entry["stuck"] if s.get("state") != halt.USER_STOP]
    gone = _put_aside(answer)
    return [n for n in dict.fromkeys([*answer["queue"], *entry[UNBLOCK], *entry["queue"], *stuck]) if n not in gone]


# 流さない Issue を `unblock` から外した理由。並びは `_never_whys` へ渡す組と同じで、2 つ以上に当たる Issue は先の理由を採る
_NEVER_WHYS = (
    "閉じた",
    "人に問う",
    "本文の着手の条件が揃うのを待つ",
    "人の要望で待たせている",
    "流している",
    "確かめ待ち",
    "同じ失敗の繰り返しで流すのをやめた",
    "承認か回答を待つ",
    "流してよい範囲の外",
    "子の Issue を持つ",
    "起きたことの検知だけを行う",
)


def _never_whys(*kinds: set[int]) -> dict[int, str]:
    """流さない Issue → 理由。`kinds` は `_NEVER_WHYS` の順に並べた Issue の組。"""
    return {n: why for numbers, why in reversed(list(zip(kinds, _NEVER_WHYS, strict=True))) for n in numbers}


def _settle_unblock(
    entry: dict[str, Any], candidates: Sequence[int], answer: Mapping[str, Any], never: Mapping[int, str], errors: list[str]
) -> None:
    """blocked by が閉じたら流し直す Issue を計画の `unblock` に置く。前からあって、blocked by が残るのに外した Issue は、
    番号と理由を `errors` へ足す（#6639）。`never` は流さない Issue → 理由。"""
    whys = {**never, **dict.fromkeys(_merge_members(answer), "判断がまとめると回答した")}
    whys.update({n: f"判断が外すと回答した: {why}" for n, why in _drop_whys(answer).items()})
    before = entry[UNBLOCK]
    entry[UNBLOCK] = [n for n in candidates if n in entry["blocked"] and n not in never]
    errors += [wish_runs.removed_note(issue_name(entry, n), whys[n]) for n in before if n in entry["blocked"] and n not in entry[UNBLOCK]]


def _admit_chosen(
    world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """キューへ選ばれた Issue を、確かめと承認へ回した後の回答（`admission`。#7597）。待たせるものは、済むと計画が自分でキューへ入れる。"""
    by_person = _named([w for w in wishes if w.get(instructions.SAID_BY) == instructions.PERSON])
    queue = admission.admit_chosen(world, main, entry, answer["queue"], _named(wishes), by_person)
    admission.forget_chosen(entry, _put_aside(answer))
    return {**answer, "queue": queue}


def _outside_chosen(
    entry: Mapping[str, Any], answer: Mapping[str, Any], removals: Sequence[Mapping[str, Any]], errors: list[str]
) -> set[int]:
    """判断が流す・閉じる・まとめる・blocked by を外す（`removals`）と決めた Issue のうち、流してよい範囲の外のもの。
    受け取らない理由を `errors` へ足す。"""
    chosen = [*answer["queue"], *(i["issue"] for i in (*answer["close"], *removals)), *(n for m in answer["merge"] for n in m["issues"])]
    outside = outside_scope(entry, chosen)
    where = authors.outside_texts(entry, sorted(outside))
    errors += [f"{issue_name(entry, n)} は{why}なので、流さない・閉じない・まとめない・blocked by を外さない" for n, why in where.items()]
    return outside


def _queued_before(
    entry: Mapping[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]
) -> list[int]:
    """前のキューにあり、回答の `queue` にも外す理由（`drop`）にも無い Issue。判断の AI が書き漏らしても黙って消さず残す（#6255）。
    計画が起票したリファクタリングの Issue は、人の要望が挙げていなければ、外す理由があっても残す（#7254）。"""
    kept = debt_issues(entry) - _named(wishes)
    _add_refusals(
        entry,
        errors,
        [n for n in entry["queue"] if n in _drop_whys(answer)],
        kept,
        "はリファクタリングの Issue なので、判断だけではキューから外さない",
    )
    dropped = _drop_whys(answer).keys() - kept
    return [n for n in entry["queue"] if n not in {*answer["queue"], *dropped}]


def named_with(entry: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> list[int]:
    """この判断の間に、名指しとして範囲に入れる Issue: 計画に残るものと、届いた要望が `#番号` で挙げたもの。"""
    return sorted(named_in_plan(entry) | _named(wishes))


def _keep_named(
    entry: dict[str, Any],
    before: set[int],
    answer: Mapping[str, Any],
    wishes: Sequence[Mapping[str, Any]],
    closed: set[int],
    unmoved: Collection[int],
) -> None:
    """名指しした Issue のうち、流すと決めたものと前から残るもの（`before`）を、計画が持つ間だけ残す（#6134）。

    要望は 1 回の判断で消えるので、スロットを待つ間・止まって流し直すとき・着手の条件（人の承認か回答など）を待つ間（#7613）のために残す。
    流さないと決めた名指しと、この判断で閉じた Issue（`closed`）は残さない。流し続けるものとキューに残るものは、外すと回答されても残す。
    急ぎの指定も残す（`_keep_urgent`）。`unmoved` は、要望が挙げても順を変えない Issue（`asked_places`）。"""
    held = {*held_here(entry), *entry[UNBLOCK], *verifying_issues(entry), *waiting_issues(entry), *chosen_checks(entry)}
    gone = closed | (_put_aside(answer) - {*entry["running"], *entry["queue"]})
    entry[NAMED] = sorted((before | (_named(wishes) & set(answer["queue"]))) & held - gone)
    _keep_urgent(entry, wishes, unmoved)
    instructions.keep_asked(entry, wishes, unmoved)
    instructions.keep_placed(entry, wishes)


def _give_named_reasons(world: World, main: str, entry: Mapping[str, Any], before: set[int], errors: list[str]) -> None:
    """サブリポジトリで、人の要望がこの判断で名指しして流すと決めた Issue の本文に、必要な理由を残す（#7104）。
    名指しは計画が持つ間しか残らないので、一度外れても流せて、分かれた Issue にも理由を写せるようにする。書けなくても流す。"""
    named = sorted(named_in_plan(entry) - before - set(open_pulls.planned(entry)))
    with _collect_failure(errors, f"{' '.join(issue_name(entry, n) for n in named)} の本文に必要な理由を書けない"):
        if named and world.is_sub_repository(main):
            for number in named:
                world.give_reason(main, number, [])


def _wait_for_people(
    world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]
) -> None:
    """人の作業を待つ回答（`wait_human`）の Issue を条件待ちにし、計画の `people` に足す。回答とみなすのは、この判断に届いた
    人の要望が `#番号` で挙げた Issue だけ（AI が回答を作らない）。"""
    named = _named(wishes)
    waited: set[int] = set()
    for item in answer["wait_human"] if "wait_human" in answer else []:  # 前のバージョンの判断の回答は持たない
        number = item["issue"]
        if number not in named:
            errors.append(
                f"{issue_name(entry, number)} を人の作業待ちにする回答は、人の要望が {issue_name(entry, number)} を挙げていないので記録しない"
            )
            continue
        with _collect_failure(errors, f"{issue_name(entry, number)} を人の作業待ちにできない"):
            before = world.wait_for_people(main, number, item["work"])
            entry[WAITS] = [*(w for w in entry[WAITS] if w["issue"] != number), people_row(number, item["work"], before)]
            waited.add(number)
    entry[PEOPLE] = sorted({*entry[PEOPLE], *waited})


def _settle_holds(entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]) -> set[int]:
    """人の要望で待たせる回答（`hold`）を計画へ写し、待たせている Issue を返す。判断が流すと選んでも、前から待たせている Issue は
    理由を `errors` へ足す。人が保留した Issue も同じに返す。この判断で待たせた Issue は要望のとおりなので断りにしない（#6628）。受け取る回答は、要望が `#番号` か
    `#` を付けない番号で挙げた Issue のもの（#6830）。"""
    held = holds.settle_holds(entry, answer, wish_runs.mentioned_numbers(wishes), wish_runs.run_requested(wishes), entry["name"], errors)
    now = {h["issue"] for h in (answer["hold"] if "hold" in answer else [])}  # 前のバージョンの判断の回答は持たない
    why = "は人の要望で待たせているので、待つ相手の条件が揃うか、人が流すと頼み直すまで流さない"
    _add_refusals(entry, errors, answer["queue"], held - now, why)
    kept = person_held(entry)  # 判断でも要望でも外れない（#6986）
    _add_refusals(entry, errors, answer["queue"], kept, "は人が保留しているので、ndf supervisor --unhold で外すまで流さない")
    return held | kept


def _add_refusals(entry: Mapping[str, Any], errors: list[str], chosen: Sequence[int], held: set[int], why: str) -> None:
    """判断が選んだ Issue（`chosen`）のうち `held` に入るものを、選んだ順に理由 `why` を添えて `errors` へ足す。"""
    errors += [f"{issue_name(entry, n)} {why}" for n in chosen if n in held]


def _refuse_closing(entry: Mapping[str, Any], closing: Sequence[int], approving: set[int], errors: list[str]) -> set[int]:
    """承認か回答を待つ Issue（`approving`）と計画で流す PR（#7119）を返す。判断が閉じると選んだもの（`closing`）は、閉じない理由を `errors` へ足す。"""
    pulls = set(open_pulls.planned(entry))
    _add_refusals(entry, errors, closing, approving, "は承認か回答を待つので閉じない")
    _add_refusals(entry, errors, closing, pulls - approving, "は計画で流す PR なので閉じない")
    return approving | pulls


def _refuse_unrunnable(entry: dict[str, Any], chosen: Sequence[int], waiting: set[int], errors: list[str]) -> tuple[set[int], set[int]]:
    """`ndf run` で終えられない Issue（子の Issue を持つもの・検証困難から切り出したもの。#6890）を返す。判断が流すと選んだもの（`chosen`）は、
    着手の条件を待つ Issue（`waiting`）と一緒に、流さない理由を `errors` へ足す。"""
    parents = set(entry.setdefault(PARENTS, []))  # 前の形の計画の途中の周には項目が無い
    _add_refusals(entry, errors, chosen, parents, "は子の Issue を持ち、ndf run では終えられないので流さない")
    watched = verify_cycle.watched_issues(entry)
    _add_refusals(entry, errors, chosen, watched, "は検証困難から切り出した Issue で、起きたことの検知だけを行うので流さない")
    _add_refusals(entry, errors, chosen, waiting, "は本文の着手の条件が揃うのを待つので流さない")
    return parents, watched


def _settle_repeated(
    entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], closed: set[int], errors: list[str]
) -> set[int]:
    """同じ失敗の繰り返しで流すのをやめた Issue を返す。人の要望が `#番号` で挙げ、判断が流すと決めた種類は数え直す（#6364）。
    判断が選んでもやめた Issue は、理由を `errors` へ足す。`closed` はこの判断で閉じた Issue。"""
    shut = closed | {f["issue"] for f in entry[FACTS] if f.get("closed")}
    release_named_repeated(entry, _named(wishes) & set(answer["queue"]), shut)
    repeated = repeated_issues(entry)
    why = "は同じ失敗の繰り返しで流すのをやめたので、NDF のバージョンが変わるか、人の要望が番号を挙げて流し直すと頼むまで流さない"
    _add_refusals(entry, errors, answer["queue"], repeated, why)
    return repeated


def _keep_order(entry: dict[str, Any], queue: list[int], wishes: Sequence[Mapping[str, Any]], errors: list[str]) -> asked_places.Placed:
    """判断のキュー `queue` に、人が並べた Issue どうしの前後を当てはめ直し、通常の Issue と確かめの Issue のかたよりを直したキュー（#6624）。
    この判断に届いた人の要望が挙げた Issue は、並び順から外す（後から頼んだ方に従う）。要望が前後を頼んだ Issue は、並べた後の順で入れ直す（#7241）。
    オーガナイザーの要望は、頼んだ位置へ動かすか断るかのどちらかで、ほかの Issue の並び順を変えない（`asked_places`。#7696）。"""
    told = [w for w in wishes if w.get(instructions.SAID_BY) == instructions.PERSON]
    named = _named(told)
    ordered = [n for n in entry.setdefault(ORDER, []) if n not in named and n in queue]  # 前の形の計画の途中の周には項目が無い
    moving = asked_places.ordered_numbers(w for w in wishes if w not in told)
    pinned = [n for n in ordered if n not in moving]
    queue = queue_order.balance(queue_order.apply_order(queue, pinned), verify_filed(entry), set(pinned))
    related = {*ordered, *instructions.ordered_in(told)}  # 要望が頼んだ前後を、テーマの並び（`theme_order`）で崩さない
    placed = asked_places.place_asked(entry, queue, wishes, related, errors)
    entry[ORDER] = [n for n in placed.queue if n in related | placed.pinned]
    entry[ORDER_HEAD] = [n for n in entry.setdefault(ORDER_HEAD, []) if n not in named | placed.moved]
    split_places.follow_wishes(entry, named, asked_places.ordered_numbers(told))
    split_places.follow_order({**entry, "queue": placed.queue}, placed.moved | placed.pinned)
    return placed


def _keep_urgent(entry: dict[str, Any], wishes: Sequence[Mapping[str, Any]], unmoved: Collection[int] = ()) -> None:
    """人の要望が急ぎと指定した Issue を、始まるまで（blocked by が閉じるのを待つ間も）残す。後の要望が急ぎと書かずに挙げたら外す（#6820）。
    順を変えないと決めた `unmoved` は足さない（#7696）。"""
    asked = {n for w in wishes for n in wish_runs.urgent_numbers(str(w["text"]))} - set(unmoved)
    entry[URGENT] = sorted(((urgent_issues(entry) - _named(wishes)) | asked) & {*entry["queue"], *entry[UNBLOCK], *chosen_checks(entry)})


def _awaiting_approval(entry: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> set[int]:
    """判断が流さず閉じない、承認か回答を待つ Issue（#6235）。Issue の承認を待つもの（#7680）は、人が要望で挙げたときだけ、承認を待たずに
    `ndf run` に照らし直させるので入れない。"""
    return {a["issue"] for a in (*entry[APPROVALS], *entry[ANSWERS])} | (unapproved_issues(entry) - _named(wishes))


def _left_asks(
    entry: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], asks: Sequence[Mapping[str, Any]], gone: set[int], waiting: set[int]
) -> list[dict[str, Any]]:
    """前の判断が人に出し、まだ回答を受けていない質問（#8041）。この判断の質問 `asks` が置き換えたものと、閉じた・流している・人が保留した
    Issue `gone` のものは残さない。人の要望が `#番号` で挙げたものと、条件待ちの Issue `waiting` のものも残さないが、`ndf ask` の質問へ
    引き継ぐ途中のものは、引き継いだ質問が人へ出るまで残す（#7639）。"""
    replaced = gone | {a["issue"] for a in asks}
    settled = waiting | _named([w for w in wishes if instructions.by_person(w)])
    handing = handing_over(entry)
    return [a for a in entry["asks"] if a["issue"] not in replaced and (a["issue"] not in settled or a in handing)]


def _asks_judged(
    world: World, main: str, entry: Mapping[str, Any], chosen: Sequence[Mapping[str, Any]], questions: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """この判断の質問: AI が選んだ `chosen`（対象をそろえる。#8059）と、閉じる前に人に問う `questions`。条件待ちの Issue のものは、
    呼び出し側が除く（人の作業待ちで出す。#6423）。"""
    return [*ask_target.with_subjects(world, main, chosen, entry["asks"]), *questions]


def _unflowable_asked(asks: Sequence[Mapping[str, Any]], left: Sequence[Mapping[str, Any]], flowing: Collection[int]) -> set[int]:
    """人に問うので流さない Issue: この判断の質問 `asks` と、前から回答の無い質問 `left` のもの。前からの質問は、今すぐ流すと決めた
    `flowing` だけを除く。blocked by を待つものは、閉じても回答を受けるまで流さない（#8041）。"""
    return {a["issue"] for a in asks} | ({a["issue"] for a in left} - set(flowing))


def _drop_stops(entry: dict[str, Any], moved: set[int], waiting: set[int]) -> None:
    """キューへ入れたか閉じた Issue `moved` を、止まりと Issue の承認待ちから外す。条件待ちと人の要望などで待たせた Issue `waiting` は、
    停止理由によらず止まりから外す（待ちが外れたら `observe` が記録から戻す。#6523・#6782・#6803）。"""
    drop_rows(entry, "stuck", moved | waiting)
    entry.setdefault(UNAPPROVED, [])  # 前の形の計画の途中の周には項目が無い
    drop_rows(entry, UNAPPROVED, moved)


def settle_answer(
    world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]
) -> list[str]:
    """判断の回答を実行して計画へ写し、失敗の理由を返す。`wishes` はこの判断に届いた、このリポジトリへの人の要望。

    要望が `#番号` で挙げて流すと頼んだ Issue は、判断がキューへ入れなくてもキューの先頭へ足す（#6486）。"""
    errors: list[str] = []
    # 止まった Issue はレフェリーが捌き、流す・閉じる・追記・依存を回答の項目にして同じ口で行う（#6488）
    answer = referee.settle_stuck(world, main, entry, wish_runs.with_requested(judged["answer"], wishes), wishes, errors)
    judged = {**judged, "answer": answer}
    running = {*entry["running"], *handed_issues(entry)}  # オーガナイザーへ渡している Issue も同じに扱う（#7175）
    entry.setdefault(UNBLOCK, [])
    named_before = named_in_plan(entry)
    entry[NAMED] = named_with(entry, wishes)  # この判断の間は、名指しした Issue をすべて範囲に入れる
    candidates = _unblock_candidates(entry, answer)
    verifying = _settle_verifying(entry, judged, errors)
    closing = [c["issue"] for c in answer["close"]]
    removals = answer["remove_blocked_by"] if "remove_blocked_by" in answer else []  # 前のバージョンの判断の回答は持たない
    judged = {**judged, "answer": (answer := _admit_chosen(world, main, entry, answer, wishes))}
    outside = _outside_chosen(entry, answer, removals, errors)
    approving = _awaiting_approval(entry, wishes)
    unclosable = _refuse_closing(entry, closing, approving, errors)
    _wait_for_people(world, main, entry, answer, wishes, errors)
    people = set(entry[PEOPLE])
    waiting = waiting_issues(entry) | people  # 条件待ちの Issue はもう一度問わず流さない（#6330）
    # 人の作業を待つ Issue は、人が挙げたときだけ閉じる。計画が起票した確かめの Issue は閉じない（#6624）
    untouched = running | verifying | outside | unclosable | (people - _named(wishes)) | verify_filed(entry)
    questions = _close_questions(entry, judged, wishes, untouched)
    unclosed = {q["issue"] for q in questions}
    asking = _asks_judged(world, main, entry, [a for a in answer["ask"] if a["issue"] not in unclosed], questions)
    _add_refusals(entry, errors, list(dict.fromkeys(a["issue"] for a in asking)), waiting, "は本文の着手の条件が揃うのを待つので問わない")
    asks = [a for a in asking if a["issue"] not in waiting | person_held(entry)]
    closed = _close_all(world, main, entry, answer, untouched | unclosed, errors)
    _settle_marks(entry, judged)
    held = _settle_holds(entry, answer, wishes, errors)
    _settle_approvals(entry, answer, wishes, errors)
    _remove_blocked_by(world, main, entry, removals, outside, errors)  # 外せた Issue を同じ判断でキューへ入れる（#6769）
    blocked = set(_recheck_queued(world, main, entry, answer, errors)) | _report_bugs(world, main, entry, answer, errors)
    parents, watched = _refuse_unrunnable(entry, answer["queue"], waiting, errors)
    repeated = _settle_repeated(entry, answer, wishes, closed, errors)
    ordered = dict.fromkeys([*answer["queue"], *_queued_before(entry, answer, wishes, errors)])
    left = _left_asks(entry, wishes, asks, closed | running | person_held(entry), waiting)
    asked = _unflowable_asked(asks, left, ordered.keys() - blocked)
    never = _never_whys(closed, asked, waiting, held, running, verifying, repeated, approving, outside, parents, watched)
    kept = never.keys() | blocked
    placed = _keep_order(entry, _merge_all(world, main, entry, answer, [n for n in ordered if n not in kept], errors), wishes, errors)
    at_release = _approved_at_release(judged)
    _require_approvals(world, main, entry, answer, at_release, errors)  # 流し始める前に付ける
    _append_all(world, main, entry, answer, at_release, errors)
    _move_first(world, main, entry, answer, wishes, errors)
    entry["queue"], entry["asks"] = placed.queue, [*(a for a in left if a["issue"] not in placed.queue), *asks]
    _drop_stops(entry, set(placed.queue) | closed, blocked | waiting | held)
    put_fix_first(entry)  # 判断のキューでも、デフォルトブランチを直す Issue を先頭に保つ
    settle_release_answer(world, main, entry, judged, wishes, errors)
    _add_blocked_by(world, main, entry, answer["blocked_by"], errors)
    _settle_unblock(entry, candidates, answer, never, errors)
    _keep_named(entry, named_before, answer, wishes, closed, placed.unmoved)
    _give_named_reasons(world, main, entry, named_before, errors)
    referee.settle_lines(world, main, entry, answer, errors)
    return errors
