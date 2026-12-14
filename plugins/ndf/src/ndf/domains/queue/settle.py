"""`ndf queue` の判断の回答を実行し、計画へ写す: 閉じる・まとめる・追記する・並べ替える・バージョンを出す・NDF の不具合の起票。

どれか 1 件の失敗は判断の記録の `errors` に残し、残りを続ける。

`ndf run` が本番へのマージの承認を待つ（`waiting`）Issue は、止まりとして数えず、承認の材料を添えて計画の `approvals` に置き、
人に問う（`--status` の asking）。人が `--ask` の要望で `#番号` を挙げて回答し、判断の AI が承認か却下かを読み取ったときだけ、
回答（`answers`）にして `ndf run <番号> --approve`（却下なら `--reject <理由>`）で流し直す。要望の無い判断では回答を書かない（#5918）。

`partial`（マージしたが満たしていない受け入れ条件が残った）で終わった Issue は、閉じず、流し直さず、待ち行列の外の
確かめ待ち（`verifying`）に置く。判断の AI が閉じる・待ち行列へ入れると回答しても、スクリプトが行わない。Issue の本文の `## 進行` に
人か AI が確かめの結果を書くと、材料で分かり、確かめ待ちを外れる（#5906）。

流してよい範囲の外の Issue は、判断の AI が回答しても閉じず、まとめず、待ち行列へ入れない。まとめ用の Issue は範囲へ入れる（#5958）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from ndf.domains.queue.port import World
from ndf.domains.queue.scope import INSIDE, SCOPE
from ndf.domains.queue.shape import ANSWERS, APPROVALS, RELEASE_ASK, VERIFYING, outside_scope, put_fix_first, repeated_issues

# 要望の中の Issue の番号
_ISSUE = re.compile(r"#(\d+)")
# 判断の AI が選べば自動で出すバージョン種別。ほかの種別と、承認が必要なフェーズでは人に問う（#5904・#5920）
AUTO_LEVEL = "patch"


def _settle_approvals(entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]) -> None:
    """承認待ちへの回答を計画へ写す。回答とみなすのは、この判断に届いた人の要望が `#番号` で挙げた、承認を待つ Issue だけ。
    要望の無い判断で AI が回答しても、承認を書かない（AI が回答を作らない）。"""
    waiting = {a["issue"] for a in entry[APPROVALS]}
    named = {int(n) for w in wishes for n in _ISSUE.findall(str(w["text"]))}
    for item in answer[APPROVALS]:
        number = item["issue"]
        if number not in waiting or number not in named:
            errors.append(f"#{number} への承認の回答は、承認を待っていないか人の要望が #{number} を挙げていないので記録しない")
            continue
        given = {"issue": number, "approved": bool(item["approved"]), "reason": item["reason"]}
        entry[ANSWERS] = [a for a in entry[ANSWERS] if a["issue"] != number] + [given]
        entry[APPROVALS] = [a for a in entry[APPROVALS] if a["issue"] != number]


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
    """NDF の不具合と判断した止まりを NDF のリポジトリへ起票し（同じ題なら追記）、起票できた止まりの Issue を計画の `blocked` に入れて
    番号を返す。次の周に GitHub の blocked by を読み直すまで流さない。"""
    reported: set[int] = set()
    for bug in answer["ndf_bugs"]:
        try:
            world.report_ndf(main, bug["issue"], bug["title"], _bug_text(bug))
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
            errors.append(f"#{bug['issue']} の止まりを NDF の不具合として起票できない: {exc}")
            continue
        entry["blocked"] = sorted({*entry["blocked"], bug["issue"]})
        reported.add(bug["issue"])
    return reported


def _settle_marks(entry: dict[str, Any], judged: Mapping[str, Any]) -> None:
    """材料のリポジトリの名前・起票元のラベルのある Issue を計画へ写す。"""
    if "repo" in judged:
        entry["name"] = judged["repo"]
    if "foreign" in judged:
        entry["foreign"] = list(judged["foreign"])


def _close_all(world: World, main: str, answer: Mapping[str, Any], kept: set[int], errors: list[str]) -> set[int]:
    """閉じると決めた Issue を閉じ、閉じた番号を返す。`kept`（流している・確かめ待ち・流してよい範囲の外の Issue）には触れない。"""
    closed: set[int] = set()
    for item in (c for c in answer["close"] if c["issue"] not in kept):
        try:
            world.close(main, item["issue"], item["why"], item["evidence"])
            closed.add(item["issue"])
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
            errors.append(f"#{item['issue']} を閉じられない: {exc}")
    return closed


def _merge_all(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], queue: list[int], errors: list[str]) -> list[int]:
    """まとめ用の Issue を起票し、待ち行列の中の組をそれに置き換えた待ち行列を返す。流してよい範囲の外の Issue を含む組はまとめない。"""
    for merge in (m for m in answer["merge"] if not outside_scope(entry, m["issues"])):
        try:
            number = world.umbrella(main, merge["title"], _umbrella_body(merge))
            if entry.get(SCOPE) is not None:
                world.put_in_scope(main, number, entry[SCOPE])
                entry[INSIDE] = sorted({*entry[INSIDE], number})
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
            errors.append(f"{', '.join(f'#{n}' for n in merge['issues'])} をまとめられない: {exc}")
            continue
        spots = [queue.index(n) for n in merge["issues"] if n in queue]
        queue = [n for n in queue if n not in merge["issues"]]
        queue.insert(min(spots) if spots else len(queue), number)
    return queue


def _add_blocked_by(world: World, main: str, entry: dict[str, Any], found: Sequence[Mapping[str, Any]], errors: list[str]) -> None:
    """判断の AI が見つけた順序（`issue` は `by` の結果を前提にする）を GitHub の blocked by へ足し、その Issue を流さない。"""
    for item in found:
        try:
            world.block(main, item["issue"], item["by"])
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
            errors.append(f"#{item['issue']} の blocked by に #{item['by']} を足せない: {exc}")
            continue
        entry["blocked"] = sorted({*entry["blocked"], item["issue"]})


def release_needs_approval(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まり（`rules`）で、本番へ入れる前に人の承認が必要か。決まりが無ければ偽（#5920）。"""
    if "rules" not in judged:
        return False
    return bool(judged["rules"]["approval"]["production"])


def release_unversioned(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まりで、版数を持たない（リリースの形の `versioned` が偽）か。決まりが無ければ偽（#5919）。"""
    form = judged["rules"].get("release") if "rules" in judged else None
    return form is not None and form["versioned"] is False


def _release_question(level: str, scope: Mapping[str, Any], approval: bool, unversioned: bool) -> str:
    """バージョンを出すかの質問の文。版数を持たないリポジトリでは幅を添えず、本番へ出すかだけを問う（#5919）。"""
    pulls = "".join(f" #{p['number']}" for p in scope["pulls"])
    why = "本番へ入れる前に承認が必要なフェーズなので問う。" if approval else ""
    if unversioned:
        return (
            f"{why}本番へ出すか（{scope['since']} から {scope['lines']} 行・PR {len(scope['pulls'])} 本{pulls}）。"
            "ndf queue --ask で回答する（例「本番へ出す」「まだ出さない」）"
        )
    return (
        f"{why}{level} でバージョンを出すか（前のバージョン {scope['since']} から {scope['lines']} 行・PR {len(scope['pulls'])} 本{pulls}）。"
        f"ndf queue --ask で回答する（例「{level} で出す」「PATCH で出す」「まだ出さない」）"
    )


def _settle_release(world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], answered: bool, errors: list[str]) -> None:
    """バージョンを出す判断を計画へ写す。PATCH は出す。MINOR・MAJOR は質問（`release_ask`）にし、人の回答を受けたらそのバージョン種別で出す。
    リポジトリの決まりで本番へ入れる前に承認が必要（`release_needs_approval`。運用中のフェーズ）なら、PATCH も質問にする（#5920）。
    版数を持たないリポジトリ（`release_unversioned`）は幅を選ばず、出すかだけを決める。出すときは承認が必要なら質問にし、必要でなければ出す。
    `ndf run --release` は幅を求めるので PATCH で起動する（#5919）。

    人の回答は `--ask` の要望で届き、判断の AI が `release_answered` で示す。要望が無い判断の `release_answered` は回答とみなさない。"""
    entry.setdefault(RELEASE_ASK, None)
    answer = judged["answer"]
    level, approval, unversioned = answer["release"], release_needs_approval(judged), release_unversioned(judged)
    if unversioned and level is not None:
        level = AUTO_LEVEL
    if entry[RELEASE_ASK] is not None and answered and answer.get("release_answered"):
        entry[RELEASE_ASK], entry["release"] = None, level  # 「まだ出さない」は null
        return
    if level is None or (level == AUTO_LEVEL and not approval):
        entry["release"] = level or entry["release"]
        return
    try:
        scope = world.release_scope(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 量が測れなくても質問は出す
        errors.append(f"前のバージョンからの変更の量を測れない: {exc}")
        scope = {"since": None, "lines": None, "pulls": []}
    question = _release_question(level, scope, approval, unversioned)
    entry[RELEASE_ASK] = {"level": level, "question": question, "evidence": answer["evidence"], **scope}


def _append_all(world: World, main: str, answer: Mapping[str, Any], errors: list[str]) -> None:
    """判断の AI が返した補足を Issue の本文へ追記する。"""
    for item in answer["append"]:
        try:
            world.append(main, item["issue"], item["text"])
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
            errors.append(f"#{item['issue']} の本文に追記できない: {exc}")


def settle_answer(
    world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]
) -> list[str]:
    """判断の回答を実行して計画へ写し、失敗の理由を返す。`wishes` はこの判断に届いた、このリポジトリへの人の要望。"""
    answer = judged["answer"]
    errors: list[str] = []
    running = set(entry["running"])
    verifying = _settle_verifying(entry, judged)
    errors += [f"#{c['issue']} は partial で確かめ待ちなので閉じない" for c in answer["close"] if c["issue"] in verifying]
    chosen = [*answer["queue"], *(c["issue"] for c in answer["close"]), *(n for m in answer["merge"] for n in m["issues"])]
    outside = outside_scope(entry, chosen)
    errors += [f"#{n} は流してよい範囲の外なので、流さない・閉じない・まとめない" for n in sorted(outside)]
    closed = _close_all(world, main, answer, running | verifying | outside, errors)
    asked = {a["issue"] for a in answer["ask"]}
    _settle_marks(entry, judged)
    _settle_approvals(entry, answer, wishes, errors)
    approving = {a["issue"] for a in entry[APPROVALS]} | {a["issue"] for a in entry[ANSWERS]}
    blocked = set(entry["blocked"]) | _report_bugs(world, main, entry, answer, errors)
    kept = running | closed | asked | verifying | repeated_issues(entry) | approving | blocked | outside
    queue = _merge_all(world, main, entry, answer, [n for n in dict.fromkeys(answer["queue"]) if n not in kept], errors)
    _append_all(world, main, answer, errors)
    entry["queue"], entry["asks"] = queue, answer["ask"]
    entry["stuck"] = [s for s in entry["stuck"] if s["issue"] not in set(queue) | closed | blocked]
    put_fix_first(entry)  # 判断の待ち行列でも、デフォルトブランチを直す Issue を先頭に保つ
    _settle_release(world, main, entry, judged, answered=bool(wishes), errors=errors)
    _add_blocked_by(world, main, entry, answer["blocked_by"], errors)
    return errors
