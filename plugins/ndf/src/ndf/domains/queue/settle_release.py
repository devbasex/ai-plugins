"""`ndf supervisor` の判断の回答のうち、バージョンを出す扱いを計画へ写す（`settle` から分けた。#6121）。

PATCH は出し、MINOR・MAJOR は質問（`RELEASE_ASK`）にする。人に使われるものでは、人が挙げていない MINOR・MAJOR を PATCH にする（`_keep_to_patch`。#8168）。ただし版上げが承認を待つなら、どの種別も問わずに起動する（#7138）。人の「まだ出さない」は止め（`RELEASE_STOP`）に残す（#6110）。

バージョンを出す回答も、人の要望が質問のバージョン（版上げの PR の承認待ちでは PR かバージョン）を挙げたときだけ受け取る。判断の AI が
回答と読んでも、挙げていなければ出さない（#6010）。本番へ入れる前に承認が必要なリポジトリでは、版上げの PR が `ndf run --release` で
承認を待つので、起動の前にはどのバージョン種別も問わず、その承認だけを問う（`shape.RELEASE_RUN`。#6011・#7138）。その PR が GitHub の上の
レビューかマージを待つなら、会話の承認では進めない。

判断の回答のほかの扱いと共通の、外の操作の失敗の集め方（`collect_failure`）と要望が挙げた Issue（`named_issues`）もここに置く。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from ndf import contracts
from ndf.domains.ask import brief
from ndf.domains.ask.files import ASKED_AT
from ndf.domains.queue import release_fixes, wish_runs
from ndf.domains.queue.answers import HELD, approve_release
from ndf.domains.queue.judge_materials import release_disabled
from ndf.domains.queue.judge_needs import RELEASE_QUIET, STOP_MET
from ndf.domains.queue.shape import (
    APPROVED,
    APPROVED_HEAD,
    BUSY,
    FAILED,
    RELEASE_ANSWER,
    RELEASE_ASK,
    RELEASE_HELD,
    RELEASE_MISMATCH,
    RELEASE_RUN,
    RELEASE_STOP,
    RELEASE_TOLD,
    RELEASE_WITHDRAWN,
    RUNNING,
    VERSIONED,
    WAITING,
    issue_name,
    release_changes,
    release_state,
)
from ndf.domains.run import gate_brief, material, on_github, record, release_change

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 要望の中のバージョン
_VERSION = re.compile(r"(?<![\d.])\d+\.\d+\.\d+(?!\.?\d)")
# 判断の AI が選べば自動で出すバージョン種別。ほかの種別は人に問う（#5904）
AUTO_LEVEL = "patch"
# 判断の AI が MINOR・MAJOR を選べる決まり（回答の `release_basis`）: ライブラリーと、リポジトリの自分の決まり。人に使われるもの（`product`）と、
# 決まりを返さなかった回答では、人が挙げたときだけ上げる（#8168）
PRODUCT = "product"
FREE_BASES = frozenset(contracts.schema_enum("workflow/queue/judge.schema.json", "/properties/release_basis")) - {PRODUCT, None}
# バージョンを出す質問が持つ、バージョン種別ごとの次のバージョン（回答の照らし合わせに使う）
NEXT_VERSIONS = "next_versions"
# 自動の PATCH を決めた直後の、待たせる理由の初めの値。`observe.read_release_hold` が測って書き換えるか外す（#6076）
UNMEASURED = "前のバージョンからの間隔をまだ測れていない（動いている版上げがあれば、終わってから測る）"
# バージョンを出す質問への直近の回答を受け取らなかった理由と、受け取れる文の例（`--status` の版上げの項目に出す。#6880）。
# 質問を出した時刻は `ASKED_AT` に持ち、これより後に届いた回答だけ、バージョン種別だけで受け取る
REFUSED = "refused_answer"


@contextmanager
def collect_failure(errors: list[str], failure: str) -> Iterator[None]:
    """外の操作 1 件の失敗を `failure` と理由にして `errors` へ残し、残りの判断を続ける。"""
    try:
        yield
    except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
        errors.append(f"{failure}: {exc}")


def named_issues(wishes: Sequence[Mapping[str, Any]]) -> set[int]:
    """人の要望が `#番号` で挙げた Issue（ほかのリポジトリの `owner/repo#番号` は入らない）。"""
    return {n for w in wishes for n in wish_runs.issue_numbers(str(w["text"]))}


def release_unversioned(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まりで、版数を持たない（リリースの形の `versioned` が偽）か。決まりが無ければ偽（#5919）。"""
    form = judged["rules"].get("release") if "rules" in judged else None
    return form is not None and form[VERSIONED] is False


def _release_question(level: str, version: str, scope: Mapping[str, Any]) -> str:
    """バージョンを出すかの質問の文。"""
    pulls = "".join(f" #{p['number']}" for p in scope["pulls"])
    return (
        f"{level} でバージョン {version} を出すか（前のバージョン {scope['since']} から {scope['lines']} 行・PR {len(scope['pulls'])} 本{pulls}）。"
        f"ndf supervisor --ask でバージョンを挙げて回答する（例「{version} で出す」「{version} はまだ出さない」）"
    )


def release_brief(ask: Mapping[str, Any], version: Optional[str]) -> list[dict[str, str]]:
    """バージョンを出すかの質問 `ask`（計画の `release_ask`）の先頭に見せる、依頼の 6 見出しの中身。`version` は出すバージョン（読めなければ None）。"""
    if ask["since"] is None:
        pulls, changed = "含む PR を読めなかった", "前のバージョンからの変更を読めなかった"
    else:
        pulls = "含む PR: " + ("・".join(f"#{p['number']}『{p['title']}』" for p in ask["pulls"]) or "無し")
        changed = f"前のバージョン {ask['since']} から {ask['lines']} 行・PR {len(ask['pulls'])} 件が変わった"
    title = f"バージョン {version or '（読めなかった）'}（{ask['level']}）"
    impact = gate_brief.impact_text(material.release_items(ask)["user_impact"])
    start = "版上げの PR を作り始める"
    texts = brief.OwnTexts(
        premise=f"{changed}。この変更を利用者へ出す話",
        problem="出すまで、含む変更が利用者へ届かない",
        to_decide=f"{title}を出すか。出すと回答すると、{start}",
        effects=f"出す: {start}\nまだ出さない: 版上げを始めず、含む変更は利用者へ届かないまま残る",
        facts=f"{pulls}\n{impact}",
    )
    return brief.own_rows("choice", {"title": title, "place": pulls}, texts)


def _met(world: World, main: str, entry: Mapping[str, Any], until: Optional[int], errors: list[str]) -> bool:
    """「まだ出さない」に添えた条件の Issue が閉じたか。条件が無いか、閉じたかを読めなければ偽（#6110）。"""
    met = False
    if until is not None:
        with collect_failure(errors, f"「まだ出さない」に添えた条件の {issue_name(entry, until)} が閉じたかを読めない"):
            met = world.issue_closed(main, until)
    return met


def stop_marks(world: World, main: str, entry: Mapping[str, Any], lines: int) -> dict[str, bool]:
    """人の「まだ出さない」に添えた条件について、判断の材料に足す項目（#7501）。条件が満ちていれば `STOP_MET`、まだ満ちず、前の判断の後の変更
    `lines` 行も判断を回す起点の量に届かなければ `RELEASE_QUIET`。条件付きの止めが無ければ空。"""
    stop = entry.get(RELEASE_STOP)  # 前の形の計画の途中の周には項目が無い
    if stop is None or stop["until"] is None:
        return {}
    if _met(world, main, entry, stop["until"], []):  # 読めない理由は、判断を計画へ写すときに残る
        return {STOP_MET: True}
    return {RELEASE_QUIET: True} if lines < world.limits(main)["changed_lines"] else {}


def _stop(world: World, main: str, entry: Mapping[str, Any], answer: Mapping[str, Any], errors: list[str]) -> dict[str, Any]:
    """人の「まだ出さない」の止め（`RELEASE_STOP`）。もう閉じている Issue を条件に添えたら、条件の無い止めにする
    （次の判断ですぐもう一度問わないため）。"""
    until = answer.get("release_until")
    return {"until": None if _met(world, main, entry, until, errors) else until, "evidence": answer["evidence"]}


def _answers_release(wishes: Sequence[Mapping[str, Any]], versions: set[str], pull: str = "") -> bool:
    """人の要望が、版上げの回答として `versions` のどれかか版上げの PR（URL `pull`）を挙げているか。"""
    said = " ".join(str(w["text"]) for w in wishes)
    if versions & set(_VERSION.findall(said)):
        return True
    return bool(pull) and (int(pull.rsplit("/", 1)[1]) in named_issues(wishes) or re.search(rf"{re.escape(pull)}(?!\d)", said) is not None)


def _told_changes(
    entry: Mapping[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]
) -> list[dict[str, Any]]:
    """判断の AI が回答から読んだ、一部の Issue だけの変更要求（`release_changes`）。人の要望が番号を挙げていない Issue の分は受け取らない（#7280）。"""
    told = answer["release_changes"] if "release_changes" in answer else []  # 前のバージョンの判断の回答は持たない
    named = named_issues(wishes)
    for number in sorted({c["issue"] for c in told} - named):
        errors.append(f"リリースの変更要求は、人の要望が {issue_name(entry, number)} を挙げていないので受け取らない")
    return release_change.merge_changes([c for c in told if c["issue"] in named])


def _settle_release_approval(
    world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]
) -> None:
    """承認を待つ版上げの PR への回答を計画へ写す。承認なら `ndf run --release <幅> --approve` で続け、まだ出さないなら待つのをやめ、
    止め（`RELEASE_STOP`）を残す（PR は開いたまま残り、止めが解けて出すと決めたときにもう一度承認を求める。#6110）。
    一部の Issue だけの変更要求なら、直しの Issue が閉じるまでの止めにする（`release_fixes`。#7280）。"""
    if not answer.get("release_answered"):
        return
    run = entry[RELEASE_RUN]
    pull, version = run["approval"]["pr"], run["approval"].get("version")  # 本番ブランチを戻す PR はバージョンを持たない
    if not _answers_release(wishes, {version} - {None}, pull):
        where, named = ("版上げの PR", f" {pull} かバージョン") if pull else ("リリースの承認", "バージョン")  # PR を作らない形は PR が空
        errors.append(f"{where}への回答は、人の要望が{named} {version} を挙げていないので受け取らない")
    elif answer["release"] is None and (changes := _told_changes(entry, answer, wishes, errors)):
        release_fixes.hold_for_fixes(entry, changes, answer["evidence"])
    elif answer["release"] is None:
        entry[RELEASE_RUN], entry[RELEASE_ANSWER], entry[RELEASE_STOP] = None, None, _stop(world, main, entry, answer, errors)
    else:
        _approve_waiting(entry, pull, errors)


def _approve_waiting(entry: dict[str, Any], pull: str, errors: list[str]) -> None:
    """承認を待つ版上げを承認にする。会話の承認で進めない版上げと、まだ問うていない版上げは、理由を残して承認にしない。"""
    run = entry[RELEASE_RUN]
    if on_github.KEY in run["approval"]:
        errors.append(f"版上げの {pull} は GitHub の上の承認かマージを待つので、会話の承認では進めない")
    elif run.get(HELD):
        errors.append(f"版上げの {pull} はまだ承認を問うていない（{run[HELD]}）ので、承認にしない")
    else:
        approve_release(entry)


def _names_level(level: str, wishes: Sequence[Mapping[str, Any]]) -> bool:
    """人の要望が、出すバージョン種別（例「minor で出す」「MINOR で出す」）を挙げているか。"""
    return any(re.search(rf"(?<![A-Za-z]){level}(?![A-Za-z])", str(w["text"]), re.IGNORECASE) for w in wishes)


def _says_level(world: World, main: str, level: str, wishes: Sequence[Mapping[str, Any]], errors: list[str]) -> bool:
    """質問の前に届いた人の要望が、出すバージョン種別（例「minor で出す」）か、その種別の次のバージョンを挙げているか（#6110）。"""
    said = _names_level(level, wishes)
    if not said:
        with collect_failure(errors, "次に出るバージョンを読めない"):
            said = _answers_release(wishes, {world.next_versions(main)[level]})
    return said


def _late_answer(entry: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """要望が、新しいバージョンが出て取り下げた質問（`RELEASE_WITHDRAWN`）への回答なら、受け取らない理由。違えば None（#6874）。

    次の質問は同じバージョンのことがあるので、もう一度質問した時刻（`reasked_at`）の後に送った回答は、次の質問への回答とみなす。"""
    gone = entry.get(RELEASE_WITHDRAWN)
    if gone is None:
        return None
    asked = gone["reasked_at"]
    fresh = [w for w in wishes if asked is not None and ("at" not in w or w["at"] >= asked)]
    late = [v for v in gone[NEXT_VERSIONS] if _answers_release([w for w in wishes if w not in fresh], {v})]
    if not late or _answers_release(fresh, set(gone[NEXT_VERSIONS])):
        return None
    return wish_runs.withdrawn_answer(late, gone["version"])


def _take_unasked_answer(entry: dict[str, Any], level: Optional[str], says: Callable[[], bool]) -> bool:
    """質問の無いときに届いた人の回答を計画へ写し、この判断での扱いが済んだかを返す。出すという回答は、自動の PATCH ならそのまま、
    MINOR・MAJOR なら要望がバージョン種別か次のバージョンを挙げたとき（`says`）だけ受け取り、問わずにその種別で出す（#6110）。
    挙げていなければ、この後の扱いで質問にする。前の回答が残っていれば、PATCH も挙げたときだけ受け取る（読み違えで回答を変えない。#6089）。"""
    if level is not None and (level != AUTO_LEVEL or entry[RELEASE_ANSWER] is not None) and not says():
        return False
    entry["release"], entry[RELEASE_HELD] = level, None  # 「まだ出さない」は、待たせている自動の PATCH を取りやめる
    return True


def _after_ask(ask: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """今の質問を出した時刻より後に届いた要望。前の形の計画の質問と、届いた時刻を持たない要望は入らない（#6880）。"""
    if ASKED_AT not in ask:
        return []
    asked = datetime.fromisoformat(ask[ASKED_AT])
    return [w for w in wishes if "at" in w and datetime.fromisoformat(str(w["at"])) > asked]


def _refused_text(why: str, ask: Mapping[str, Any]) -> str:
    """質問への回答を受け取らなかった理由に、受け取れる文の例を添える（#6880）。"""
    version = ask[NEXT_VERSIONS][ask["level"]] if ask["level"] in ask[NEXT_VERSIONS] else "（読めない）"
    return f"{why}。受け取れる文の例「{version} で出す」「{ask['level']} で出す」「{version} はまだ出さない」"


def _take_release_answer(
    entry: dict[str, Any], level: Optional[str], wishes: Sequence[Mapping[str, Any]], errors: list[str], says: Callable[[], bool]
) -> bool:
    """判断の AI が示した人の回答を計画へ写し、受け取ったかを返す。「まだ出さない」は `level` が None。受け取れば止めを外す
    （「まだ出さない」の止めは呼び手が残す。#6110）。"""
    ask = entry[RELEASE_ASK]
    if ask is None:
        taken = _take_unasked_answer(entry, level, says)
    else:
        versions = ask[NEXT_VERSIONS] if NEXT_VERSIONS in ask else {}  # 前の形の計画の質問は持たない。読めなかった質問は空
        asked = {v for kind, v in versions.items() if level in (None, kind)}  # 「まだ出さない」は、どの種別のバージョンを挙げてもよい
        # 質問の後に届いた回答は、質問と同じバージョン種別を挙げれば受け取る（#6880）
        taken = _answers_release(wishes, asked) or (level == ask["level"] and _names_level(level, _after_ask(ask, wishes)))
        if taken:
            entry[RELEASE_ASK], entry["release"], entry[RELEASE_HELD] = None, level, None
        else:
            names = "・".join(sorted(asked)) or "読めなかった"
            why = f"バージョンを出す質問への回答は、人の要望が質問のバージョン（{names}）を挙げていないので受け取らない"
            errors.append(why)
            if versions:
                ask[REFUSED] = _refused_text(why, ask)
                return True  # 質問をそのまま残す。バージョンを持たない質問は、この後の扱いで作り直す
    if taken:
        entry[RELEASE_STOP], entry[RELEASE_ANSWER], entry[RELEASE_MISMATCH] = None, level, None
        entry[RELEASE_WITHDRAWN] = None
    return taken


def _still_stopped(world: World, main: str, entry: dict[str, Any], errors: list[str]) -> bool:
    """人の「まだ出さない」の止めが残っているか。残っていれば出さず問わない。添えた条件が満ちたら止めを外し、この判断で 1 回だけもう一度問う（#6110）。"""
    if entry[RELEASE_STOP] is None:
        return False
    if _met(world, main, entry, entry[RELEASE_STOP]["until"], errors):
        entry[RELEASE_STOP] = None
        return False
    entry[RELEASE_ASK] = entry["release"] = entry[RELEASE_HELD] = None
    return True


def _drop_release(entry: dict[str, Any], level: Optional[str], errors: list[str]) -> None:
    """版上げの PR を作らないリポジトリで、AI が出すと回答しても出さない（#6010）。"""
    entry[RELEASE_ASK] = entry["release"] = entry[RELEASE_HELD] = entry[RELEASE_ANSWER] = None
    if level is not None:
        errors.append(f"このリポジトリの設定は版上げの PR を作らないので、{level} の版上げを起動しない")


def _retry_answered(entry: dict[str, Any], level: Optional[str]) -> None:
    """人の回答が残っている間の判断。起動した版上げが失敗していて判断が出すと決めたときだけ、回答の種別で起動し直す（#6089）。"""
    if level is not None and release_state(entry) == FAILED:
        entry["release"], entry[RELEASE_HELD] = entry[RELEASE_ANSWER], None


def _ask_release(world: World, main: str, entry: dict[str, Any], level: str, answer: Mapping[str, Any], errors: list[str]) -> None:
    """MINOR・MAJOR を出すかの質問（`RELEASE_ASK`）を計画へ置く。"""
    scope: dict[str, Any] = {"since": None, "lines": None, "pulls": []}  # 量が測れなくても質問は出す
    with collect_failure(errors, "前のバージョンからの変更の量を測れない"):
        scope = world.release_scope(main)
    versions = {}  # 読めなければ回答を受け取れないので、次の判断が質問を作り直す
    with collect_failure(errors, "次に出るバージョンを読めない"):
        versions = world.next_versions(main)
    question = _release_question(level, versions[level] if versions else "（読めない）", scope)
    told = {"evidence": answer["evidence"], "release_material": answer.get("release_material"), NEXT_VERSIONS: versions}
    before = entry[RELEASE_ASK]
    # 同じ種別・同じバージョンの質問を作り直すなら、出した時刻と断った理由を引き継ぐ。材料を取り直したら、前の回答を受け取らない（#6880）
    same = before is not None and before["level"] == level and before.get(NEXT_VERSIONS) == versions and ASKED_AT in before
    kept = {k: before[k] for k in (ASKED_AT, REFUSED) if k in before} if same else {ASKED_AT: record.now()}
    entry["release"] = entry[RELEASE_HELD] = None
    if entry.get(RELEASE_WITHDRAWN) is not None and entry[RELEASE_WITHDRAWN]["reasked_at"] is None:
        entry[RELEASE_WITHDRAWN]["reasked_at"] = record.now()
    entry[RELEASE_ASK] = {"level": level, "question": question, **told, **scope, **kept}


def _wants_approval(answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> bool:
    """人の要望が版上げの承認を求めているか（#7037）。前のバージョンの判断の回答は `release_approval` を持たない。"""
    return bool(wishes) and bool(answer.get("release_approval"))


def _approved_on_release(judged: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> bool:
    """起動した版上げが、本番へ入れる前に人の承認を待つか（設定が求めるか、人の要望が求めた）。決まりが無ければ偽（#7138）。"""
    guarded = "rules" in judged and bool(judged["rules"]["approval"]["production"])
    return guarded or _wants_approval(judged["answer"], wishes)


def _plan_approved(entry: dict[str, Any], level: str) -> None:
    """MINOR・MAJOR を、起動の前に問わずに次に出すバージョンにする。出すかは版上げの承認で決まる（#7138）。
    版上げが動いているか、ほかが進めていれば、同じ変更をもう一度出さないよう、終わった後の判断に任せる。"""
    if release_state(entry) in (RUNNING, BUSY):
        return
    entry["release"] = level
    entry[RELEASE_ASK] = entry[RELEASE_HELD] = entry[RELEASE_WITHDRAWN] = None


def _keep_told(entry: dict[str, Any], answer: Mapping[str, Any]) -> None:
    """次に出す MINOR・MAJOR の材料を、版上げの承認に載せるために残す（#7138）。"""
    level = answer["release"]
    if level not in (None, AUTO_LEVEL) and entry["release"] == level:
        entry[RELEASE_TOLD] = {"level": level, "release_material": answer.get("release_material")}


def _require_approval(world: World, main: str, entry: dict[str, Any], errors: list[str]) -> bool:
    """人の要望が版上げの承認を求めたので、設定によらず版上げを承認の前で止めさせる（#7037）。止められるなら真。

    求めを残せなければ、承認なしで出さないよう「まだ出さない」の止めを置き、理由を返す。"""
    try:
        world.require_release_approval(main)
    except Exception as exc:  # noqa: BLE001 ファイル: 残せない求めを受けたことにして、承認なしで出さない
        why = f"版上げの承認の求めを残せないので、版上げを起動しない: {exc}"
        errors.append(why)
        entry[RELEASE_ASK] = entry["release"] = entry[RELEASE_HELD] = entry[RELEASE_ANSWER] = None
        entry[RELEASE_STOP] = {"until": None, "evidence": why}
        return False
    if release_state(entry) in (RUNNING, BUSY):
        errors.append(
            "版上げがもう動いている。承認の確認を過ぎているか、ほかのマシンの版上げなら、このバージョンは承認の前で止められない（求めは次の版上げに効く）"
        )
    return True


def settle_release_answer(
    world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]
) -> None:
    """バージョンを出す判断を計画へ写す。PATCH は出す。MINOR・MAJOR は質問（`release_ask`）にし、人の回答を受けたらそのバージョン種別で出す。
    本番へ入れる前に承認が必要なリポジトリでは、版上げが承認を待つので、どの種別も質問にせず起動する（同じリリースに 2 回問わない。#6010・#6011・#7138）。
    人に使われるものと、決まり（`release_basis`）を返さなかった回答では、人が挙げていない MINOR・MAJOR を PATCH にし、問わない（#8168）。
    版数を持たないリポジトリ（`release_unversioned`）は幅を選ばず、出すかだけを決める。`ndf run --release` は幅を求めるので PATCH で起動する（#5919）。
    版上げの PR を作らないリポジトリ（`release_disabled`）では、AI が出すと回答しても出さない（#6010）。

    自動の PATCH は、前のバージョンから最短の間隔が過ぎるまで待たせる（`RELEASE_HELD`）。人が今すぐ出すと求めたものと、版数を持たないリポジトリは
    待たせない。待つ間に MINOR・MAJOR と決まったら、待たせた PATCH は質問に置き換える（#6076）。

    人が回答したバージョン種別は、そのバージョンが出るまで `RELEASE_ANSWER` に残し（`release_answer`）、その間の判断の種別では変えない（#6089）。
    起動した版上げが失敗していれば、判断が出すと決めたときに、もう一度問わず回答の種別で起動し直す。

    人の回答は `--ask` の要望で届き、判断の AI が `release_answered` で示し、要望が質問のバージョンを挙げていることをここで確かめる。
    質問の無い自動の PATCH は承認が必要ないので、今すぐ出す・まだ出さないという要望はバージョンを挙げなくても受け取る。
    質問が出る前に届いた MINOR・MAJOR の回答は、要望がバージョン種別か次のバージョンを挙げていれば受け取り、問わずに出す。
    質問を出した時刻（`ASKED_AT`）より後に届いた回答は、質問と同じバージョン種別を挙げても受け取る。断った理由と受け取れる文の例は
    質問の `REFUSED` に残し、`--status` の版上げの項目に出す（#6880）。
    「まだ出さない」は添えた条件（`release_until`）と一緒に `RELEASE_STOP` へ残し、人が出すと回答するか条件の Issue が閉じるまで、
    もう一度問わず出さない。質問が出ている間は、判断の種別が PATCH でも出さずに質問を残す。新しいバージョンが出て取り下げた質問への回答は
    受け取らず、理由を残す（#6874）。条件が満ちた判断で 1 回だけもう一度問う（#6110）。
    失敗した版上げは、人が `--ask` で対処済みと回答し、判断の AI が `release_resolved` で示したら計画から外す（#6384）。
    人の要望が版上げの承認を求めていれば（`release_approval`）、設定が承認を求めなくても承認の前で止める（`_require_approval`。#7037）。"""
    entry.setdefault(RELEASE_ASK, None)
    entry.setdefault(RELEASE_STOP, None)
    entry.setdefault(RELEASE_ANSWER, None)
    answer = judged["answer"]
    level = answer["release"]
    wants_approval = _wants_approval(answer, wishes)
    if release_changes(entry):  # 直しが閉じるまで、どの回答と判断でも出さない（#7280）
        if wishes and answer.get("release_answered"):
            errors.append(release_fixes.fixes_text(entry))
        return None
    if release_disabled(judged):
        if wants_approval:
            errors.append("このリポジトリの設定は版上げの PR を作らないので、版上げの承認の求めは受け取らない")
        return _drop_release(entry, level, errors)
    if wants_approval and release_state(entry) != APPROVED and not _require_approval(world, main, entry, errors):
        return None
    if release_state(entry) == FAILED and wishes and answer.get("release_resolved"):
        world.forget_stopped_release(main)
        entry[RELEASE_RUN] = None  # 人が対処済みと回答した失敗は消す。続く版上げは判断の種別のとおりに決める（#6384）
    if release_state(entry) == WAITING:
        return _settle_release_approval(world, main, entry, answer, wishes, errors)
    if release_state(entry) == APPROVED:
        return _settle_approved(world, main, entry, answer, wishes, errors)
    _settle_level(world, main, entry, judged, wishes, errors)
    _keep_told(entry, answer)


def _settle_approved(
    world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]
) -> None:
    """承認した版上げの続きを起動するまで、ほかの版上げに置き換えない。流し直しの間隔を待つ間の「まだ出さない」だけは受け取る（#7740）。"""
    if answer["release"] is None and _takes_reply(entry, answer, None, wishes, errors):
        entry[RELEASE_RUN] = entry["release"] = entry[RELEASE_ANSWER] = None
        entry[RELEASE_STOP] = _stop(world, main, entry, answer, errors)


def _takes_reply(
    entry: Mapping[str, Any], answer: Mapping[str, Any], level: Optional[str], wishes: Sequence[Mapping[str, Any]], errors: list[str]
) -> bool:
    """判断が、受け取ってよい人の回答を持つか。取り下げた質問への出すという回答は、理由を `errors` に足して受け取らない。"""
    if not wishes or not answer.get("release_answered"):
        return False
    late = _late_answer(entry, wishes) if level is not None else None
    if late is not None:
        errors.append(late)
    return late is None


def _settle_level(
    world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]
) -> None:
    """動いている版上げが無いときに、人の回答・「まだ出さない」の止め・判断の種別の順で、次に出すバージョンを決める（`settle_release_answer`）。"""
    answer = judged["answer"]
    level = answer["release"]
    unversioned = release_unversioned(judged)
    level = AUTO_LEVEL if level is not None and unversioned else level
    replied = _takes_reply(entry, answer, level, wishes, errors)

    def says() -> bool:  # 質問の前に届いた出すという回答のときだけ読む
        return level is not None and _says_level(world, main, level, wishes, errors)

    if replied and _take_release_answer(entry, level, wishes, errors, says):
        if level is None and entry[RELEASE_ASK] is None:
            entry[RELEASE_STOP] = _stop(world, main, entry, answer, errors)
            if entry[RELEASE_RUN] is not None:  # 動いている・ロックを待つ版上げの承認を、後の起動へ引き継がない（#7740）
                entry[RELEASE_RUN].pop(APPROVED_HEAD, None)
        return
    if _still_stopped(world, main, entry, errors):
        return
    if entry[RELEASE_ANSWER] is not None:
        return _retry_answered(entry, level)
    if level is not None and answer.get("release_basis") not in FREE_BASES:
        level = _keep_to_patch(entry, level, _wants_approval(answer, wishes) and says())
    if level not in (None, AUTO_LEVEL):
        if _approved_on_release(judged, wishes):
            return _plan_approved(entry, level)
        return _ask_release(world, main, entry, level, answer, errors)
    if level is not None:
        _plan_patch(world, main, entry, unversioned, replied, errors)


def _keep_to_patch(entry: dict[str, Any], level: str, named: bool) -> str:
    """人に使われるものの、人の回答でない判断の種別。人が挙げていなければ（`named` が偽）PATCH にし、問わない（#8168）。

    版上げの承認を求める要望が種別も挙げていれば、その種別を人の回答として残し、後の判断が PATCH に戻さないようにする。
    前のバージョンの NDF が出した「上げてよいか」の質問は、もう問わないので外す。"""
    entry[RELEASE_ASK] = None
    if not named:
        return AUTO_LEVEL
    entry[RELEASE_ANSWER] = level
    return level


def _plan_patch(world: World, main: str, entry: dict[str, Any], unversioned: bool, replied: bool, errors: list[str]) -> None:
    """自動の PATCH を次に出すバージョンにする。人が出すと求めたもの（`replied`）と版数を持たないリポジトリは、最短の間隔を待たせない。"""
    ask = entry[RELEASE_ASK]
    if ask is not None and not unversioned:  # 問うている変更を、回答の前に自動の PATCH で出さない（#6874）
        if not ask.get(NEXT_VERSIONS):  # バージョンを読めなかった質問は回答を受け取れないので、材料をそのままに作り直す
            _ask_release(world, main, entry, ask["level"], ask, errors)
        return
    entry[RELEASE_ASK] = None
    entry["release"], entry[RELEASE_HELD] = AUTO_LEVEL, None if unversioned or replied else UNMEASURED
