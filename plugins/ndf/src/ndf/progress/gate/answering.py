"""承認ゲートへの回答（`ndf answer`）の記録と、回答する対象の読み取り（`ndf.progress.gate` の部品）。

違う質問の id・今の対象と違う見た対象は断り、行は待ちのまま残る（3364-2）。待っていない承認ゲートの工程への回答
（`ndf progress question` の質問）も受け、終えた工程への承認でない回答は工程を開き直す（#4520）。同じ冪等のキーの
回答し直しは書かずに同じ結果を返す。設計承認ゲートの承認で外した課題は、同じトランザクションの中でレーンの順番表の次の行へ
入れる（#3097 の決定 99）。回答を読む前の確かめと、承認ゲートの待ちへの戻しは `rechecking`。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters.git import Git
from ndf.adapters.github import GitHub, client, same_repo
from ndf.contracts import result
from ndf.core import actors, approval_words, merge_approval
from ndf.progress import approval_decide, command, folding, invoke, lane, model, plan, reopening, run, stages, store
from ndf.progress.gate import requests
from ndf.progress.gate import design, lane_notice
from ndf.progress.gate.asking import (
    DESIGN_GATE,
    ORGANIZER_ANSWERS,
    REJECTING,
    RELEASE_GATE,
    TOOL,
    Answer,
    Question,
    Target,
    check_stage_pr,
    material_path,
    material_sha256,
    off_wait_question,
    pr_url,
    presented_id,
    read_presented,
    release_request_of,
    waiting,
    with_presented_pr,
)
from ndf.progress.gate.records import record_answer, rejections_path
from ndf.progress.gate.targets import TargetReader
from ndf.progress.run_view import (
    AFTER_RELEASE,
    APPROVAL_POSTING,
    DEPLOY_STAGE_ID,
    NO_RELEASE,
    NO_RELEASE_REASON,
    REJECTING_KEY,
    RELEASE_BUNDLE,
    RELEASE_PR,
    closes_only,
)

# 回答した者の形（人・conductor・サービス。サービスは `service:<主体>`。プランの承認待ちと共有する）
ACTORS = actors.ACTORS

# --- 回答 ---------------------------------------------------------------------------------------


class Observe(Protocol):
    """今の対象を読む口（質問を渡し、PR の head・本文と題の sha256 と承認資料の sha256 を返す）。`material` が偽なら資料を読まない。
    マージ先の設定（承認の対象と本番へ反映されるか）は、`material` か `config` が真のときに読む。"""

    def __call__(self, q: Question, *, material: bool = True, config: bool = False) -> Target: ...


def no_observe(q: Question, *, material: bool = True, config: bool = False) -> Target:
    """今の対象を読まない（比べない）。"""
    return Target()


class SharedHub:
    """リポジトリごとの GitHub を初めに使うときに 1 つだけ作り、以後は同じものを返す口。

    今の対象を読む口と証跡を書く口が同じ口を共有すると、設定の読み取り（`branch_file`）が同じ要求で読んだ token の利用者の
    login を証跡の書き込みが使い、login の読み取りを増やさない。`repo`（`<所有者>/<リポジトリ>`。大文字小文字は区別しない）を
    渡せば `cwd` のリモートを解決せずにそのリポジトリの GitHub を返し、省けば作業場所のリポジトリの GitHub を返す。
    `factory` があれば、作業場所の GitHub はそれで作り、接続も別のリポジトリと共有する。
    """

    def __init__(self, cwd: Path, factory: Optional[Callable[[], GitHub]] = None) -> None:
        self._cwd, self._factory = cwd, factory
        self._default: Optional[GitHub] = None
        self._made: list[GitHub] = []

    def __call__(self, repo: Optional[str] = None) -> GitHub:
        if repo is None:
            if self._default is None:
                self._default = self._factory() if self._factory is not None else self(Git(self._cwd).remote_repo())
            return self._default
        base = self() if self._factory is not None else None
        for held in self._made if base is None else [base, *self._made]:
            if same_repo(held.repo, repo):
                return held
        shared = base if base is not None else next(iter(self._made), None)
        self._made.append(GitHub(repo, shared.api if shared is not None else client()))
        return self._made[-1]


def shared_hub(cwd: Path, hub: Optional[Callable[[], GitHub]] = None) -> SharedHub:
    """`hub` が `SharedHub` ならそのまま返し、ほかは作業場所の GitHub を `hub`（無ければ `cwd` のリポジトリ）で作る口を返す。"""
    return hub if isinstance(hub, SharedHub) else SharedHub(cwd, hub)


def github_observe(cwd: Path, root: Path, hub: Optional[Callable[[], GitHub]] = None, reader: Optional[TargetReader] = None) -> Observe:
    """今の対象を読む: PR の head の SHA・本文と題の sha256（GitHub の同じ 1 回の取得。#4446）、その head の承認資料の
    sha256、承認の対象（ベースリポジトリ・番号・マージ先）と本番へ反映されるか（#4409）。読めなければ回答を受けない（`model.Refused`）。

    資料は今の head を入れた質問の `material_path` で探す（資料は head ごとに別のファイル。#3959）。

    読み取りの回数（#4495 で設計承認ゲートも PR を持ち、増えた分）: 提示（`present`）と回答（`answer`）は PR 1 回とマージ先の
    設定 1 回、回答を読む前の確かめ（`recheck`）は PR 1 回だけで、1 つの呼び出しの中で同じものを読み直さない。どれも承認を
    設計 PR の head とマージ先に結び付け、本番へ反映されるかを決めるのに要る（無ければ対象の無い承認で設計 PR をマージする）。
    退けた代わりの案: (1) 提示で読んだ値を回答で使う — 提示の後に head かマージ先の設定が変わったことを回答で断れなくなる
    （`_check_presented`）。(2) `ndf progress next` の確かめで読んだ PR を同じコマンドの提示で使う — 間に流れるステップが PR へ
    push すると古い head を提示し、回答が必ず断られる。"""
    held = reader

    def observe(q: Question, *, material: bool = True, config: bool = False) -> Target:
        # 渡された読み手が無ければ、毎回読み直す
        reading = (held if held is not None else TargetReader(shared_hub(cwd, hub))).read(q, config=material or config)
        got = replace(reading.target, merged=reading.merged, head_ref=reading.head_ref, cross_repository=reading.cross_repository)
        if not material:
            return got
        path = material_path(root, replace(q, target=Target(got.head)))
        return replace(got, material=material_sha256(path) if path.exists() else None)

    return observe


class Post(Protocol):
    """マージの承認の証跡を書く口（行を渡し、書いたら真、重なる証跡が既にあれば偽）。`resend` は DB に記録済みの回答の送り直し。"""

    def __call__(self, row: merge_approval.MergeRow, *, resend: bool = False) -> bool: ...


def no_post(row: merge_approval.MergeRow, *, resend: bool = False) -> bool:
    """証跡を書かない口（PR を読まないテストと、承認の対象を持たない質問）。"""
    return False


def github_post(cwd: Path, hub: Optional[Callable[[], GitHub]] = None) -> Post:
    """`merge_approval.write_merge_row` を token の利用者（アカウント ID）で呼ぶ口。GitHub は 1 つだけ作る。

    `observe` と同じ GitHub を渡せば、設定の読み取りで読んだ利用者を使い、利用者の読み取りを増やさない。
    書けない（利用者のアカウント ID を読めない・値が不正）なら `model.Refused`（回答は記録しない）。"""
    get_hub = shared_hub(cwd, hub)

    def post(row: merge_approval.MergeRow, *, resend: bool = False) -> bool:
        made = get_hub(row.target.repo)
        try:
            return merge_approval.write_merge_row(made, row, made.viewer(), latest_only=not resend)
        except merge_approval.TrailError as exc:
            raise model.Refused(f"マージの承認の証跡を書けないので、回答を記録しない: {exc}") from None

    return post


def _answered_with_key(v: run.View, key: str) -> Optional[model.Event]:
    for ev in v.events:
        p = run.event_payload(ev)
        if ev.draft.kind == run.ANSWERED and p.get("key") == key and ev.draft.rev == v.rev:
            return ev
    return None


def _matching_question(v: run.View, gate_id: str, root: Optional[Path]) -> Optional[Question]:
    """質問の id が指す質問。待ちの質問、無ければ承認ゲートの工程ごとの待っていない質問から探す。対象の PR は提示した
    対象から引く。無ければ None。"""
    now = waiting(v)
    if now is not None and now.id == gate_id:
        return now if root is None else with_presented_pr(root, now)
    if model.is_terminal(v.whole):
        return None
    rows = v.rows
    for s in v.snap.stages:
        state = rows[s.name].state if s.name in rows else None
        if not s.gates or (model.is_terminal(state) and state != run.FINISHED):
            continue
        made = off_wait_question(v, s.name, pr=None)
        if made.id != gate_id:
            continue
        shown = read_presented(root, made) if root is not None else Target()
        number = shown.pr if shown.pr is not None else approval_decide.target_pr(v, s, made.gate)
        # 提示していない対象への回答は、対象に結び付かない承認になるので受けない
        if number is not None and shown.binding() is None:
            return None
        return replace(made, pr=number, pr_url=pr_url(shown.repo, number))
    return None


def _find_question(v: run.View, gate_id: str, root: Optional[Path]) -> Question:
    """`_matching_question`。無ければ、代わりの操作を添えて `model.Refused`。"""
    found = _matching_question(v, gate_id, root)
    if found is not None:
        return found
    how = f"待っていない承認ゲートの工程へは ndf progress question {v.machine_id} <工程> で質問を作って回答する"
    if model.is_terminal(v.whole):
        raise model.Refused(
            f"ステートマシン {v.machine_id} は{model.label(v.whole)}で、回答を待っていない。状態は ndf progress show {v.machine_id}"
        )
    now = waiting(v)
    if now is None:
        raise model.Refused(f"ステートマシン {v.machine_id} は回答を待っていない（実行の前か、済んだ回答）。{how}")
    raise model.Refused(
        f"質問 {gate_id} は今の質問 {now.id}（工程 {now.stage}）と違う。ndf progress next {v.machine_id} が返すコマンドで回答するか、{how}"
    )


@dataclass(frozen=True)
class _Effects:
    """回答の種類と工程の状態で決まる扱い。`late` は待ちへの回答でない、`reopen` は工程と後ろを開き直す、`fail` は
    開き直した指定の工程を失敗にする。"""

    late: bool = False
    reopen: bool = False
    fail: bool = False


def _answer_effects(v: run.View, q: Question, value: str) -> _Effects:
    """手で終えた回答待ちの承認は次の `next` が読み、自動の流れの回答待ちは今のまま扱う。終えた工程と手で終えた回答待ちへの
    承認でない回答は開き直す（#4520 の決定 4）。"""
    held = run.step_progress(v, q.stage).held_finish is not None
    now = waiting(v)
    if (held and value == run.APPROVED) or (not held and now is not None and now.id == q.id):
        return _Effects()
    row = v.rows.get(q.stage)
    reopen = value in REJECTING and (held or (row is not None and row.state == run.FINISHED))
    return _Effects(True, reopen, reopen and value == run.REJECTED)


class _Outdated(Exception):
    """待っている質問の承認の記録が今の PR に当てられない（回答を書かず、工程の先頭へ戻す）。"""

    def __init__(self, q: Question, why: str) -> None:
        super().__init__(why)
        self.q, self.why = q, why


def _refusal(v: run.View, a: Answer, observe: Observe, root: Optional[Path] = None) -> tuple[Question, Target]:
    """回答を受けられるかを確かめ、回答する質問と、照らした対象を返す。断るなら `model.Refused`（行はそのまま残る）。

    提示した承認の対象（`read_presented`）があれば、照らした対象はその対象そのもので、今の承認の対象か回答した者の見た
    HEAD と違えば断る（質問の後に HEAD かマージ先が変わった。#4409）。回答が見た提示の識別子と、本番へ反映されるかが
    提示と違うときも断る（`_check_presented`）。無ければ（旧版の質問）回答した者の見た head を返す。"""
    q = _find_question(v, a.gate_id, root)
    if a.value not in q.choices:
        raise model.Refused(f"工程 {q.stage} の回答は {', '.join(q.choices)} のどれか（渡された値 {a.value}）")
    if a.drop and not (a.value == run.APPROVED and q.gate == DESIGN_GATE):
        raise model.Refused("課題を外せるのは設計承認ゲートの承認だけ")
    if a.drop:
        _kept(v, a.drop)
    now = observe(q)
    why = design.outdated(v, q, now)
    if why is not None:
        raise _Outdated(q, why)
    changed = now.differs(a.seen)
    if changed:
        raise model.Refused(
            f"回答した後に対象が変わった。待ちへ戻すので、今の対象を見て回答し直す: {' / '.join(changed)}"
            f"（待っていない工程は ndf progress question {v.machine_id} {q.stage} で質問を作り直す）"
        )
    # 対象の PR の記録が無い待ちの質問の PR は `--pr` で指定したものなので、待っていない質問と同じく成果物かを確かめる
    if _answer_effects(v, q, a.value).late or approval_decide.target_pr(v, v.snap.stage(q.stage), q.gate) is None:
        check_stage_pr(v, v.snap.stage(q.stage), q.gate, q.pr, now)
    shown = read_presented(root, q) if root is not None else Target()
    if shown.binding() is None:
        return q, shown.presented(a.seen if a.seen.head is not None else now)
    _check_presented(shown, now, a.seen)
    material = now.material if now.material is not None else a.seen.material
    return q, replace(shown, material=material, body=a.seen.body, title=a.seen.title)


def _check_presented(shown: Target, now: Target, seen: Target) -> None:
    """提示した承認の対象 `shown` を、今の対象 `now` と回答した者の見た対象 `seen` に照らす。違えば `model.Refused`。

    照らすのは提示した時点の承認の対象そのもの（回答の経路の HEAD で上書きしない。古い資料への回答を新しい HEAD の承認にしない）。
    """
    held, current = shown.binding(), now.binding()
    if held is None:
        return
    if (current is not None and not held.same(current)) or (seen.head is not None and seen.head != held.head):
        raise model.Refused(f"質問の後に承認の対象が変わった（今は {now.base} 宛て、HEAD {now.head}）。今の対象で質問し直す")
    # 回答は見た資料の提示に結び付ける。承認の対象が A → B → A と戻って同じ内容の資料を出し直しても、最初の提示への回答を受けない
    if shown.presentation and seen.presentation != shown.presentation:
        raise model.Refused(
            f"回答が今の提示（{shown.presentation}）への回答でない（見た提示 {seen.presentation or '無し'}）。"
            "資料を出し直したので、今の資料で回答し直す"
        )
    # PR・HEAD・マージ先が同じでも、マージ先の設定が変わって本番へ反映されるかが変われば、古い資料への回答を受けない
    if current is not None and now.production is not None and shown.production != now.production:
        reach = "反映される" if now.production else "反映されない"
        raise model.Refused(
            f"質問の後にマージ先の設定が変わり、このマージは本番へ{reach}ようになった。資料を出し直すので、今の資料で回答し直す"
        )


def _kept(v: run.View, drop: Sequence[int]) -> list[int]:
    """外した後に今のスプリントに残る課題（文脈の `issues` の順）。スプリントに無い課題と、すべてを外す回答は断る。"""
    current = [int(n) for n in v.context()["issues"]]
    unknown = sorted(set(drop) - set(current))
    if unknown:
        raise model.Refused(f"外す課題 {', '.join(map(str, unknown))} はこのスプリントの課題（{', '.join(map(str, current))}）に無い")
    kept = [n for n in current if n not in set(drop)]
    if not kept:
        raise model.Refused("課題をすべて外す回答は受けない（スプリントを止めるなら却下 rejected で回答する）")
    return kept


def _dropped(v: run.View, q: Question, drop: Sequence[int]) -> list[model.EventDraft]:
    """外した課題を今のスプリントの文脈の `issues` から除く事象。後の工程は残った課題だけを読む（`View.context`）。

    回答した工程の設定の outputs に `issues` は無いが、課題を外すのは設計承認ゲートの回答だけが持つ決まり（決定 99）で、
    回答と同じトランザクションで conductor が書く。"""
    if not drop:
        return []
    payload = {"outputs": {"issues": _kept(v, drop)}}
    return [model.EventDraft(stages.OUTPUTS_EVENT, run.CONDUCTOR, q.stage, payload=payload, rev=v.rev)]


def _carry(conn: Any, machine_id: str, issues: Sequence[int], reason: str) -> Optional[str]:
    """外した課題を、スプリントを持つレーンの順番表の次の行へ入れる。レーンの外のスプリントなら断る。"""
    if not issues:
        return None
    found = lane.sprint_row(conn, machine_id)
    if found is None:
        raise model.Refused(f"ステートマシン {machine_id} を持つレーンの行が無く、外した課題を入れる先が無い")
    plan_id, name, row = found
    return lane.carry_issues(conn, plan_id, name, row.key, list(issues), reason)


# 証跡を書く回答 → 証跡の回答（変更要求は承認しない回答なので、先の承認を取り消す却下として書く）
_TRAIL_ANSWERS = {
    run.APPROVED: approval_words.APPROVED,
    run.REJECTED: approval_words.REJECTED,
    run.REQUEST_CHANGES: approval_words.REJECTED,
}
# MVV 判定が通した回答（証跡は、承認を確定する `next` が `mvv_trail` で書くので、ここでは書かない）
MVV_BY = model.MVV_SERVICE


def _trail_by(conn: Any, q: Question, a: Answer, seen: Target) -> Optional[str]:
    """回答した者から証跡の担い手を決める。書かないなら None、断るなら `model.Refused`（#4409 の決定 7）。

    承認の対象がそろった（`seen.binding()`）PR を持つ承認ゲートで書く。承認は、マージが本番へ反映され得るときだけ書く
    （反映されないマージの承認は読む側が無い）。却下は反映されないときも書く（同じ対象への先の承認を、設定が自動反映へ
    戻った後も取り消す）。利用者（`human`）と、利用者の回答を中継したと確かめられた `organizer` は `user`。`service:mvv` は
    書かない。ほかの回答した者（`conductor`・ほかの `service:<主体>`）は、本番へ反映され得るなら断り（AI の判断で担い手
    `user` の証跡を作らない）、反映されないなら書かない。
    """
    if seen.binding() is None or q.gate not in (DESIGN_GATE, RELEASE_GATE) or a.by == MVV_BY:
        return None
    if not seen.production and _TRAIL_ANSWERS.get(a.value) != approval_words.REJECTED:
        return None
    role = a.by.split(":", 1)[0]
    if role == actors.HUMAN or (role == "organizer" and _relayed_by_organizer(conn, q, a)):
        return merge_approval.USER_BY
    if seen.production:
        raise model.Refused(
            f"回答した者 {a.by} の承認は、本番へ反映されるマージの証跡にならない（利用者が --by human で回答する。"
            "オーガナイザーはリクエストに記録された利用者の回答だけを中継する）"
        )
    return None


def _relayed_by_organizer(conn: Any, q: Question, a: Answer) -> bool:
    """`organizer` の回答が、質問のリリースのリクエストに記録された利用者の同じ回答の中継か。"""
    found = release_request_of(conn, q) if q.gate == RELEASE_GATE else None
    held = found[2] if found is not None else None
    reply = held.release if held is not None and held.release is not None else None
    if not isinstance(reply, dict):
        return False
    return ORGANIZER_ANSWERS.get(str(reply.get("result"))) == a.value


def _post_trail(q: Question, a: Answer, seen: Target, by: str, post: Post, *, resend: bool = False) -> None:
    """照らした承認の対象と提示ごとの識別子（`presented_id`）で証跡の行を作り、`post` で書く。

    同じ提示への送り直しだけが重なりとして書かれない。資料を出し直した後の回答は、出し直す前の提示の証跡があっても書く。"""
    target = seen.binding()
    if target is None or a.value not in _TRAIL_ANSWERS:
        return
    record = presented_id(replace(q, target=seen))
    row = merge_approval.MergeRow(_TRAIL_ANSWERS[a.value], by, target, seen.production is True, record, note=a.note)
    if resend:
        post(row, resend=True)
    else:
        post(row)


def _note_posting(conn: Any, v: run.View, q: Question, a: Answer, seen: Target) -> Optional[int]:
    """証跡を投稿する回答は、投稿する前に事象へ記録する。本番へ反映される承認は取り消す対象
    （`approval_decide.stage_revocations`）を、却下と変更要求は先の承認を数えないこと（`approval_decide.counted_approval`）を
    残す。投稿の後の確定に失敗しても残る。追記した事象の番号を返し、ほかの回答は何も書かずに None。呼び手は証跡を投稿する
    前にトランザクションを確定する。"""
    target = seen.binding()
    if target is None or a.value not in _TRAIL_ANSWERS:
        return None
    record = presented_id(replace(q, target=seen))
    if _TRAIL_ANSWERS[a.value] == approval_words.REJECTED:
        payload: dict[str, Any] = {REJECTING_KEY: q.gate, "record": record}
    elif seen.production:
        payload = {"target": list(target), "record": record}
    else:
        return None
    draft = model.EventDraft(APPROVAL_POSTING, run.CONDUCTOR, q.stage, payload=payload, rev=v.rev)
    return store.append_events(conn, v.machine_id, [draft], v.events[-1].seq)[-1]


# デプロイの工程のリリースの実行の証拠があるかを読む口（ステートマシンと工程の名前）
Released = Callable[[run.View, str], bool]


def never_released(v: run.View, stage: str) -> bool:
    """リリースの実行の証拠を読まない口（PR を読まないテスト）。"""
    return False


def _purpose(v: run.View, q: Question, effects: _Effects, released: Released) -> dict[str, Any]:
    """デプロイの工程への回答の用途（事象の payload に持たせる）。事前の承認なら空（#4520）。

    手で終えた回答待ちは、リリースせずに閉じる確認（`no_release`）か、起きたリリースの追認（`after_release`）。待っていない
    回答は、リリースの実行の証拠があれば追認である。"""
    if q.gate != RELEASE_GATE or v.snap.stage(q.stage).id != DEPLOY_STAGE_ID:
        return {}
    held = run.step_progress(v, q.stage).held_finish
    if held is not None and held.get(NO_RELEASE) is True:
        return {NO_RELEASE: True, NO_RELEASE_REASON: held.get(NO_RELEASE_REASON)}
    done = held is not None or (effects.late and released(v, q.stage))
    return {AFTER_RELEASE: True} if done else {}


def _check_presented_purpose(v: run.View, q: Question, effects: _Effects, purpose: dict[str, Any]) -> None:
    """待っていないデプロイの質問への回答の用途（追認か事前の承認か）が、提示した資料と違えば `model.Refused`（#4520）。

    提示の後にリリース記録が変わると用途が変わる。追認だけを認めた回答を、事前の承認の証跡にしない。手で終えた回答待ちの
    用途は記録の事象で決まり、事象が増えると質問の id が変わるので照らさない。

    提示した用途は、提示の識別子を照らしたのと同じ読み取り（`q.target`）から引く。資料を読み直すと、同時に出し直された
    別の提示の用途と照らしうる。"""
    if not (effects.late and q.gate == RELEASE_GATE and v.snap.stage(q.stage).id == DEPLOY_STAGE_ID):
        return
    if run.step_progress(v, q.stage).held_finish is not None:
        return
    shown = q.target.after_release
    if shown is not None and shown != (AFTER_RELEASE in purpose):
        now = "追認" if AFTER_RELEASE in purpose else "事前の承認"
        raise model.Refused(
            f"質問の後にリリース記録が変わり、この回答は{now}になって、提示した用途と違う。"
            f"ndf progress question {v.machine_id} {q.stage} で資料を出し直し、今の資料で回答し直す"
        )


@dataclass(frozen=True)
class _Checked:
    """確かめを通った回答。`purpose` はデプロイの工程への回答の用途（`_purpose`）。`planned` は回答に伴う開き直し。"""

    q: Question
    a: Answer
    seen: Target
    text: Optional[str]
    purpose: dict[str, Any]
    effects: _Effects
    planned: Optional[reopening.Reopen]
    # 承認の記録を持つ工程の回答に添える値（`design.answer_extra`）
    record: dict[str, Any] = field(default_factory=dict)


def _check_answer(conn: Any, v: run.View, a: Answer, ports: _Ports, root: Path, text: Optional[str]) -> tuple[_Checked, Optional[str]]:
    """回答を受けられるかを確かめ、確かめを通った回答と証跡の担い手（証跡を書かないなら None）を返す。"""
    q, seen = _refusal(v, a, ports.observe, root)
    # 以後の質問は照らした対象（提示した承認の対象）を持つ。リリースのリクエストと証跡の識別子を提示ごとに分ける
    q = replace(q, target=seen)
    # 課題を外せない形の回答は、証跡を書く前に断る
    record = design.answer_extra(v, q, a.value, a.drop)
    by = _trail_by(conn, q, a, seen)
    effects = _answer_effects(v, q, a.value)
    purpose = _purpose(v, q, effects, ports.released)
    _check_presented_purpose(v, q, effects, purpose)
    # 追認とリリースせずに閉じる承認は、マージの事前の承認ではないので証跡を書かない（却下の証跡は書く）
    if purpose and a.value == run.APPROVED:
        by = None
    if ports.carried is not None:
        record = {**record, "carried": dict(ports.carried)}
    return _Checked(q, a, seen, text, purpose, effects, _plan_reopen(v, q, a, text, effects), record), by


def _plan_reopen(v: run.View, q: Question, a: Answer, text: Optional[str], effects: _Effects) -> Optional[reopening.Reopen]:
    """回答に伴う開き直し（開き直さなければ None）。証跡を書く前に、理由の無い回答を断る。"""
    if not effects.reopen:
        return None
    if not a.reason.strip():
        raise model.Refused("工程を開き直す回答には理由が要る（--reason <理由>）")
    trigger = {"by": "answer", "stage": q.stage, "key": a.key}
    return reopening.plan_reopen(v, q.stage, later=reopening.REOPEN, reason=a.reason, trigger=trigger, notes=text)


def _drafts(v: run.View, got: _Checked, extra: dict[str, Any]) -> list[model.EventDraft]:
    """開き直し、回答、失敗、出力、外した課題の順の下書き。開き直しより後に置く回答は、新しい世代の回答になる。"""
    q, a, planned = got.q, got.a, got.planned
    stage = v.snap.stage(q.stage)
    step = next(s for s in stage.steps if s.id == q.step)
    now = waiting(v)
    if now is not None and now.id == q.id and not got.effects.late:
        answered = run.answer_draft(v, q.stage, a.value, a.reason, got.text, extra)
    else:
        answered = run.answered_event(v, q.stage, step, a.reason, {"answer": a.value, "notes": got.text, **extra})
    drafts = [*(planned.drafts if planned is not None else []), answered]
    if got.effects.fail:
        detail = f"承認ゲート {q.gate} で承認されなかった（{a.reason}）"
        drafts.append(run._failed(stage, q.step, v.rev, "refused", detail))
    return [*drafts, *_outputs(v, q, a), *_dropped(v, q, a.drop), *_confirmed_pr(v, got)]


def _confirmed_pr(v: run.View, got: _Checked) -> list[model.EventDraft]:
    """文脈に `design_pr` の無い工程への承認（待ちへの回答も含む）は、回答者に提示した PR を文脈の `design_pr` にする。この世代の正式な対象が
    決まり、承認を読む側と `ndf answer head` が同じ PR を引く。"""
    q = got.q
    if not (got.a.value == run.APPROVED and q.gate == DESIGN_GATE and q.pr is not None):
        return []
    if approval_decide.target_pr(v, v.snap.stage(q.stage), q.gate) is not None:
        return []
    payload = {"outputs": {stages.DESIGN_PR: q.pr}}
    return [model.EventDraft(stages.OUTPUTS_EVENT, run.ACTOR, q.stage, payload=payload, rev=v.rev)]


def _commit_answer(conn: Any, v: run.View, got: _Checked, last_seq: int) -> tuple[list[int], Optional[str]]:
    """回答の事象と、それが運ぶ事象を追記し、番号と外した課題を入れた行を返す。`last_seq` の後に事象が増えていれば
    `store.Conflict`。"""
    q, a = got.q, got.a
    carried = _carry(conn, v.machine_id, a.drop, a.reason)
    rejected = _reject_release(conn, q, a)
    extra = {
        "gate_id": q.id,
        "gate": q.gate,
        "by": a.by,
        "key": a.key,
        "seen": got.seen.as_dict(),
        "dropped": list(a.drop),
        "carried_row": carried,
        "release_request": rejected,
        **got.purpose,
        **({"late": True} if got.effects.late else {}),
        **({"reopened": got.planned.stages, "warnings": got.planned.warnings} if got.planned is not None else {}),
        **got.record,
    }
    seqs = store.append_events(conn, v.machine_id, _drafts(v, got, extra), last_seq)
    if got.planned is not None:
        gates = got.planned.gates
        requests.close_plan_requests(conn, v, gates, requests.plan_requests(conn, v.machine_id, gates))
    return seqs, carried


def _begin_answer(
    conn: Any, v: run.View, a: Answer, ports: _Ports, root: Path, text: Optional[str]
) -> tuple[_Checked, Optional[str], int, Optional[tuple[list[int], Optional[str]]]]:
    """回答の 1 つ目のトランザクション。確かめを通った回答、証跡の担い手、回答を書くときに期待する事象の番号、書いた結果を返す。

    PR へ書くもの（証跡の投稿と承認の取り消し）も、取り下げるリリースのリクエストも無い回答はここで書く。ある回答は書かず（結果は
    None）、投稿前の記録だけを追記する（`_note_posting`）。"""
    got, by = _check_answer(conn, v, a, ports, root, text)
    last = v.events[-1].seq if v.events else 0
    if by is None and (got.planned is None or not (got.planned.revoke or _releases(got.planned))):
        return got, by, last, _commit_answer(conn, v, got, last)
    noted = _note_posting(conn, v, got.q, a, got.seen) if by is not None else None
    return got, by, last if noted is None else noted, None


def _releases(planned: reopening.Reopen) -> bool:
    """開き直しがリリース承認ゲートの工程を含むか（含めば、出したリクエストを取り下げる）。"""
    return any(gate == RELEASE_GATE for _, gate in planned.gates)


def _withdraw(st: store.Store, v: run.View, planned: reopening.Reopen, env: Mapping[str, str]) -> None:
    """開き直す工程のリクエストを取り下げ（DB の追記より前）、残したものを開き直しの警告に足す。"""
    with store.transaction(st) as conn:
        _, held = requests.plan_requests(conn, v.machine_id, planned.gates)
    known = [str(r.body.get("id")) for r in held]
    planned.warnings.extend(requests.withdraw_files(requests.issued(v, [stage for stage, _ in planned.gates])))
    planned.warnings.extend(requests.unrecorded_requests(v, planned.gates, st.root, env, known))


def _no_revoke(revocations: list[merge_approval.Revocation]) -> None:
    """承認の取り消しを書かない口（PR を読まないテスト）。"""


class Outward(NamedTuple):
    """回答が外に触れる口のうち、対象と証跡のほか。`revoke` は開き直しで承認を取り消し、`released` はリリースの実行の
    証拠を読み、`env` は外のオーガナイザーの保存先を持つ環境変数。"""

    revoke: reopening.Revoke = _no_revoke
    released: Released = never_released
    env: Mapping[str, str] = os.environ
    # 会話で受けた回答から引き継いだ記録（`carrying.Carry.record`。回答の事象の `carried` に置く。#4795）
    carried: Optional[Mapping[str, Any]] = None


def _needs_stopped_work(v: run.View, a: Answer, root: Path) -> bool:
    """初めてのキーの回答 `a` が、待ちへの回答でない承認でない回答か。工程を流す作業が止まっているときだけ記録する。"""
    if a.value not in REJECTING:
        return False
    q = _matching_question(v, a.gate_id, root)
    return q is not None and _answer_effects(v, q, a.value).late


def answer(
    st: store.Store,
    machine_id: str,
    a: Answer,
    observe: Observe = no_observe,
    post: Post = no_post,
    outward: Outward = Outward(),
) -> dict[str, Any]:
    """回答を事象 `answered` に残す（外した課題の行と、今のスプリントの課題から外す事象も同じトランザクション）。
    同じ冪等のキーは書かずに同じ結果を返す。

    回答の確かめから DB の確定までは、開き直しと共有する排他（`store.approval_lock`）の中で行う。証跡の投稿は DB の
    トランザクションの外で行う（SQLite は書くトランザクションの間、保存先全体の書き込みを止める）。

    承認の対象を持つ質問への回答は、記録の前にマージの承認の証跡を PR へ書く（`_trail_by`・`_post_trail`。#4409 の
    決定 7）。承認は本番へ反映され得るときだけ、却下はいつも書く。証跡を書けなければ回答を記録せず、同じ回答を
    送り直すと続きから回復する。同じ冪等のキーの回答が既に
    記録されていても、証跡が無ければ書いてから戻る。

    工程を開き直す回答は、却下の証跡、開き直す工程の承認の取り消し（`outward.revoke`）、出したリリースのリクエストの取り下げの
    後に、開き直しと回答を 1 回で追記する。
    待ちへの回答でない承認でない回答は、工程を流す作業が動いていれば断る。"""
    if not ACTORS.match(a.by):
        raise model.Refused(actors.invalid_message(a.by))
    text = folding.notes_text(a.value, a.notes)
    ports = _Ports(observe, post, outward.revoke, outward.released, outward.env, outward.carried)
    out = _answer_locked(st, machine_id, a, text, ports, stopped=False)
    if out is None:
        # 作業の排他が要ると分かったら、何も書かずに排他を放し、取得の順を守って最初から読み直す
        out = _answer_locked(st, machine_id, a, text, ports, stopped=True)
    assert out is not None
    return out


class _Ports(NamedTuple):
    """`answer` が受けた、対象を読む口・証跡を書く口・承認を取り消す口・リリースの実行の証拠を読む口。"""

    observe: Observe
    post: Post
    revoke: reopening.Revoke
    released: Released
    env: Mapping[str, str]
    # 会話で受けた回答から引き継いだ記録（`carrying.Carry.record`。回答の事象の `carried` に置き、証跡へ公開用の行を足す）
    carried: Optional[Mapping[str, Any]] = None


def _answer_locked(
    st: store.Store, machine_id: str, a: Answer, text: Optional[str], ports: _Ports, *, stopped: bool
) -> Optional[dict[str, Any]]:
    """`answer` の排他の中。作業の排他が要るかは、回答の扱いを決めるのと同じ記録で決める。要るのに `stopped` が偽なら、
    何も書かず None を返す。"""
    outdated: Optional[_Outdated] = None
    with ExitStack() as stack:
        # 作業の排他は、回答と開き直しの排他より先に取る
        if stopped:
            stack.enter_context(reopening.work_stopped(st, machine_id))
        # 回答の確かめから証跡の投稿と DB の確定まで、開き直しと同じ排他で守る
        stack.enter_context(store.approval_lock(st, machine_id))
        with store.transaction(st) as conn:
            v = run.view(conn, machine_id)
            held = _answered_with_key(v, a.key)
            if held is not None:
                replayed = _same(held, a, machine_id)
                send = _ensure_trail(conn, v, held, a, ports.post)
            elif not stopped and _needs_stopped_work(v, a, st.root):
                return None
            else:
                begun, outdated = _begin_or_reset(conn, v, a, ports, st.root, text)
        if outdated is not None:
            raise model.Refused(f"{outdated.why}。回答は書かず、{design.RESTARTED}")
        if held is not None:
            send()
            return replayed
        got, by, last, done = begun
        if done is None:
            done = _post_then_commit(st, v, got, by, last, ports)
    return _answer_result(v, got, done)


def _begin_or_reset(conn: Any, v: run.View, a: Answer, ports: _Ports, root: Path, text: Optional[str]) -> tuple[Any, Optional[_Outdated]]:
    """`_begin_answer` の結果と、承認の記録が今の PR に当てられないときの `_Outdated`（どちらかが None）。

    当てられなければ工程の先頭へ戻す事象を書く。呼び手はトランザクションを閉じてから断る（中で投げると書いた分が戻る）。"""
    try:
        return _begin_answer(conn, v, a, ports, root, text), None
    except _Outdated as exc:
        store.append_events(conn, v.machine_id, design.reset(v, exc.q, exc.why), v.events[-1].seq)
        return None, exc


def _post_then_commit(
    st: store.Store, v: run.View, got: _Checked, by: Optional[str], last: int, ports: _Ports
) -> tuple[list[int], Optional[str]]:
    """投稿前の記録を確定した回答の、証跡の投稿・承認の取り消し・リクエストの取り下げの後に回答を書く（投稿の後に止まっても、
    DB から取り消す承認を指せる）。"""
    if by is not None:
        _post_trail(got.q, got.a, got.seen, by, ports.post)
    if got.planned is not None:
        reopening.revoke_approvals(got.planned, ports.revoke)
        _withdraw(st, v, got.planned, ports.env)
    with store.transaction(st) as conn:
        return _commit_answer(conn, v, got, last)


def _answer_result(v: run.View, got: _Checked, done: tuple[list[int], Optional[str]]) -> dict[str, Any]:
    """書いた回答の結果 JSON。開き直した工程の一覧と取り消されない操作の警告を載せ、回答を `gate-rejections` へ写す。"""
    (seqs, carried), q, a = done, got.q, got.a
    reopened = got.planned.stages if got.planned is not None else []
    note = f"。工程を開き直した: {'・'.join(reopened)}" if reopened else ""
    summary = f"工程 {q.stage} へ回答 {a.value} を書いた（{a.by}）{note}。続きは ndf progress next で流す"
    metrics = {"machine_id": v.machine_id, "seqs": seqs, "gate_id": q.id, "carried_row": carried}
    following = result.command("progress", "next", v.machine_id)
    out = result.result(TOOL, result.OK, summary, items=reopened_items(reopened), metrics=metrics, next=following)
    warned = got.planned.warnings if got.planned is not None else []
    return command.with_warnings(out, after=[*warned, *record_answer(v, q, a, rejections_path)])


def reopened_items(names: Sequence[str]) -> list[dict[str, str]]:
    return [{"kind": "reopened", "stage": name} for name in names]


# 承認ゲートの回答だけが文脈へ書くキー（工程の定義の outputs には置かない）。まとめたリリースのリリース記録の PR は
# オーガナイザーの回答だけが運び、デプロイの作業は返さない。工程の outputs に置くと、工程の終わりの検証が
# 作業の出力にこのキーを求め、人が回答したデプロイが必ず止まる（#2783）
ANSWER_OUTPUTS = {RELEASE_GATE: (RELEASE_PR, RELEASE_BUNDLE)}


def _outputs(v: run.View, q: Question, a: Answer) -> list[model.EventDraft]:
    """回答が運ぶ値（`Answer.outputs`）を、承認ゲートの工程の出力として文脈へ書く事象。工程の定義の outputs と
    `ANSWER_OUTPUTS` に無いキーと、文脈のスキーマに合わない値は断る。"""
    if not a.outputs:
        return []
    extra = ANSWER_OUTPUTS[q.gate] if q.gate in ANSWER_OUTPUTS else ()
    allowed = (*v.snap.stage(q.stage).outputs, *extra)
    kept, dropped = stages.keep_declared(allowed, a.outputs)
    if dropped:
        raise model.Refused(f"工程 {q.stage} の定義の outputs に無いキーは回答から書けない: {'; '.join(dropped)}")
    errs = invoke.value_errors(kept)
    if errs:
        raise model.Refused(f"工程 {q.stage} への回答が運ぶ値が文脈の形に合わない: {'; '.join(errs)}")
    payload: dict[str, Any] = {"outputs": kept}
    if a.release_store is not None:
        payload["release_store"] = a.release_store
    return [model.EventDraft(stages.OUTPUTS_EVENT, run.ACTOR, q.stage, payload=payload, rev=v.rev)]


def _no_trail() -> None:
    """書く証跡が無い送り直し。"""


def _ensure_trail(conn: Any, v: run.View, held: model.Event, a: Answer, post: Post) -> Callable[[], None]:
    """記録済みの回答の証跡が無ければ書く関数を返す（証跡の後・記録の前でなく、記録の後に止まった送り直し）。呼び手は
    返した関数をトランザクションの外で打つ。

    担い手は記録した回答した者（事象の `by`）から決める。送り直しの `a.by` は `_same` が記録と同じことを確かめている。
    承認の境界（`approval_decide.approval_boundary`）より前の回答には書かない（取り消した承認を、送り直しで PR へ戻さない）。
    同じ承認ゲートへの却下か変更要求の投稿前の記録より古い承認にも書かない（別のアカウントの証跡として承認が戻らない）。
    工程を閉じるだけの承認（`closes_only`）にも書かない。"""
    p = run.event_payload(held)
    rows = v.stage_events(held.draft.row_key)
    if held.seq < approval_decide.approval_boundary(rows, str(p.get("step"))):
        return _no_trail
    # 同じ承認ゲートに後の回答があれば、前の回答の行を最新の行にしない
    if any(e.seq > held.seq and e.draft.kind == run.ANSWERED and run.event_payload(e).get("gate") == p.get("gate") for e in rows):
        return _no_trail
    if closes_only(p) and p.get("answer") == run.APPROVED:
        return _no_trail
    seen = Target.from_dict(p.get("seen"))
    gate = p.get("gate")
    if p.get("answer") == run.APPROVED and approval_decide.rejection_posted_after(rows, gate, held.seq):
        return _no_trail
    if seen.binding() is None or not isinstance(p.get("gate_id"), str):
        return _no_trail
    q = Question(
        str(p["gate_id"]),
        v.machine_id,
        str(held.draft.row_key),
        str(p.get("step")),
        gate if isinstance(gate, str) else None,
        (),
        target=seen,
    )
    by = _trail_by(conn, q, replace(a, by=str(p.get("by"))), seen)
    held = p.get("carried")
    note = held.get("public_note") if isinstance(held, dict) else None
    noted = replace(a, note=note) if isinstance(note, str) else a
    return _no_trail if by is None else partial(_post_trail, q, noted, seen, by, post, resend=True)


def _same(held: model.Event, a: Answer, machine_id: str) -> dict[str, Any]:
    """同じ冪等のキーの送り直しが記録と同じ回答かを確かめ、結果を返す（違えば `model.Refused`）。"""
    p = run.event_payload(held)
    if p.get("answer") != a.value or p.get("gate_id") != a.gate_id:
        raise model.Refused(f"冪等のキー {a.key} は別の回答（{p.get('answer')}・質問 {p.get('gate_id')}）に使った")
    # 送り直しで回答した者を変えない（記録は自動の処理の回答なのに、送り直しの申告で利用者の証跡を書かない）
    if p.get("by") != a.by:
        raise model.Refused(f"冪等のキー {a.key} の回答は {p.get('by')} が書いた。送り直しの回答した者 {a.by} と違う")
    summary = f"冪等のキー {a.key} の回答は書いてある（事象 {held.seq}）"
    metrics = {"machine_id": machine_id, "seqs": [held.seq], "gate_id": a.gate_id, "replayed": True}
    names, warnings = (p["reopened"] if "reopened" in p else []), (p["warnings"] if "warnings" in p else [])
    out = result.result(
        TOOL,
        result.OK,
        summary,
        items=reopened_items(names),
        metrics=metrics,
        next=result.command("progress", "next", machine_id),
    )
    return command.with_warnings(out, after=warnings)


def lane_env(env: run.Env, cwd: Optional[Path] = None, base: Optional[Callable[[], lane.BaseRef]] = None) -> run.Env:
    """スプリントの完了と同じトランザクションで、スプリントを持つレーンの行を終える `Env`（決定 17。レーンの外なら何もしない）。

    あわせて、スプリントが計画のレーンの行にあるかを読む口（読み手役のステップを済ませる判定。#4446）と、フェーズの境で
    入るか待つかをレーンへ書く口・今の待ちを読む口・変わったファイルの確認を書く口（#4050）を足す。実装の待ちの Git の
    部品（基のブランチの参照 `base` と `cwd` の `Git`）は、呼ばずに渡す（Git が要る行だけが呼ぶ）。`base` を省けば、
    `cwd` のリモート名とブランチ戦略のスプリントの PR のマージ先から組む。"""
    where = cwd if cwd is not None else Path.cwd()

    def git() -> Git:
        return Git(where)

    reader = lane.GitReader(base if base is not None else (lambda: base_ref_of(where)), git)
    return replace(
        env,
        ended=lambda conn, machine_id: lane.end_row(conn, machine_id, lane.COMPLETED, run.ACTOR),
        in_lane=in_lane,
        hold=lambda conn, machine_id, s, phase, paths: lane.enter_phase(conn, machine_id, s.name, phase, paths, reader),
        hold_all=lane.hold_phases,
        peek=lane.peek_hold,
        review_drift=lane.review_drift,
        lane_published=partial(lane_notice.write_lane_values, reader, os.environ),
    )


# 実装の待ちが読む基のブランチ（一覧の作り直しと同じ関数）
base_ref_of = lane.base_ref_of


def in_lane(st: store.Store, machine_id: str) -> bool:
    """スプリントが計画のレーンの行にあるか（`release_request_of` と同じ `lane.sprint_row` で決める）。"""
    with store.transaction(st) as conn:
        return lane.sprint_row(conn, machine_id) is not None


def _reject_release(conn: Any, q: Question, a: Answer) -> Optional[str]:
    """リリース承認ゲートの変更要求（承認しない回答）で、計画のステートマシンに開いているリクエストを変更要求の記録で閉じる。"""
    if q.gate != RELEASE_GATE or a.value not in REJECTING:
        return None
    found = release_request_of(conn, q)
    if found is None:
        return None
    plan_id, _name, held = found
    if held is None or held.closed is not None:
        return None
    plan.record_release(conn, plan_id, [held.key], plan.ReleaseAnswer(plan.REJECTED, a.reason))
    return held.key
