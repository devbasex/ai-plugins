"""held_commits で止まった工程を、利用者の回答で続ける（`ndf progress recover`。#4987）。

回答の記録・操作の進み（`recovery_answered`・`recovery_reasked`・`recovery_applying`・`recovery_pushed`・`recovery_applied`）を
工程の事象に残し、中断の後は記録から続きを打つ。確かめる順は「記録を読む → push 先 → 済んだか → 先頭 → コミット」で、
どれかで断れば操作せず、未記録の回答は記録もしない。質問の本文は `run_failed.held_questions` だけが組む。
"""

from __future__ import annotations

import argparse
import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.adapters import git
from ndf.contracts import internal, result
from ndf.core.canonical_digest import question_key
from ndf.core.ruleset_permission import CHAT
from ndf.progress import run_failed, store
from ndf.progress.recover import held_git
from ndf.progress.run_failed import HOLD, INCLUDE, KEEP_PRIVATE, HeldState
from ndf.progress.run_view import RECOVERY_ANSWERED, RECOVERY_APPLIED, RECOVERY_APPLYING, RECOVERY_PUSHED, RECOVERY_REASKED

TOOL = run_failed.TOOL
# 公開を取り消された停止の `recovery_applied` の理由
REVOKED = "公開を取り消された"


@dataclass(frozen=True)
class Held:
    """止まった工程 1 つへの `recover` の材料。`values` は停止の値に公開先と退避先を足したもの、`at` は止まった時刻。"""

    st: store.Store
    args: argparse.Namespace
    cwd: Path
    folder: Path
    values: Mapping[str, Any]
    at: str
    sources: Sources
    # 照会・取得・push を含む git の操作全体の締め切り（`time.monotonic()` の値。上限の設定 `progress.recover-git`）
    deadline: Optional[float] = None


class Sources(NamedTuple):
    """承認の確かめが読む、上の層（`progress.gate`）が持つもの。"""

    # `ndf records reading add` の記録のファイル
    reading_log: Path
    # ステートマシンの ID → 並列開発のレーンのスプリントなら、そのレーンのリクエスト（ID → リクエスト）。レーンの外は None
    lane_requests: Callable[[str], Optional[Mapping[str, Any]]]
    # レーンの質問のリクエストの種類（`body.kind`）
    question_kind: str


class Ports(NamedTuple):
    """呼び手（`ndf.progress.recover`）が持つ記録の読み書きと、工程を再実行する操作。"""

    state: Callable[[], HeldState]
    append: Callable[[str, dict[str, Any]], None]
    # 停止が工程の今の停止でなければ断る
    current: Callable[[], None]
    # この回答の再実行が済んでいるか、済んでいれば成功の結果（`finish` は未了なら再実行する）
    moved: Callable[[Mapping[str, Any]], bool]
    finish: Callable[[Mapping[str, Any]], dict[str, Any]]


class Refused(Exception):
    """何も操作せずに断る（停止理由の種類と文）。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind, self.detail = kind, detail


def run(h: Held, ports: Ports) -> dict[str, Any]:
    a = h.args
    try:
        state = ports.state()
        if a.reask is not None:
            return _ask_again(h, ports, state)
        if state.operation is not None:
            return _continue(h, ports, state, state.operation)
        return _answer(h, ports, state)
    except Refused as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except held_git.HeldGitError as exc:
        again = run_failed.cmd("retry", a.machine_id, a.stage, ask=("reason",)) if exc.retry else None
        extra: dict[str, Any] = {"next": again} if again else {}
        return result.stopped(TOOL, "precondition", exc.detail, **extra)
    except (git.GitError, OSError) as exc:  # 外部コマンド: 原因を除いた後、同じ recover を再実行すれば記録から続く
        return result.stopped(TOOL, "precondition", f"git の操作に失敗した（原因を除いて再実行する）: {exc}")


def _noted(h: Held, state: HeldState) -> dict[str, Any]:
    """回答を記録しただけ（か出し直しただけ）の結果。次に回答を待つ質問を `metrics.recovery` に載せる。"""
    a = h.args
    rec = run_failed.held_recovery(a.machine_id, a.stage, a.stop, h.values, state)
    if rec["questions"]:
        said = "次の質問を metrics.recovery に載せた"
    elif state.answer == KEEP_PRIVATE:
        left = " ".join(h.values["published"])
        retry = run_failed.shell(run_failed.cmd("retry", a.machine_id, a.stage, "--reason", "手元のコミットを外した"))
        said = (
            f"公開しないコミット（{left}）は手元だけにあり、リモートのスプリントブランチに外すものが無いので、次の質問は無い。"
            f"利用者が手元の HEAD から外した後に {retry} で工程を再実行する"
        )
    else:
        said = "この工程は止まったままにする"
    metrics = {"machine_id": a.machine_id, "stage": a.stage, "recovery": rec}
    return result.result(TOOL, result.OK, f"工程 {a.stage} の停止 {a.stop}: {said}", metrics=metrics)


def _ask_again(h: Held, ports: Ports, state: HeldState) -> dict[str, Any]:
    """`--reask`: `hold` の後に、選んだ操作の質問を新しい回として出し直す。操作も回答の記録もしない。"""
    a = h.args
    ports.current()
    if a.choice is not None:
        raise Refused("invalid", "--reask は --choice と一緒に渡さない")
    if state.operation is not None:
        raise Refused("precondition", "操作が承認済みなので、質問は出し直さない")
    want = run_failed.REASK_QUESTION[a.reask]
    if a.reask == run_failed.EXCLUDE and not h.values["commits"]:
        raise Refused("precondition", "リモートのスプリントブランチに外すコミットが無いので、履歴の書き換えは質問しない")
    waiting = run_failed.held_question_number(h.values, state.first, state.answer)
    if waiting is not None:
        if state.round == 0:
            raise Refused("precondition", "最初の質問が回答を待っているので、出し直さない")
        if waiting == want:
            return _noted(h, state)
    ports.append(RECOVERY_REASKED, {"stop": a.stop, "round": state.round + 1, "first": want})
    return _noted(h, ports.state())


def _answer(h: Held, ports: Ports, state: HeldState) -> dict[str, Any]:
    a = h.args
    ports.current()
    if a.choice is not None and a.choice == state.answer:
        return _noted(h, state)  # 記録済みの「載せない」「書き換えない」の再実行
    accepts = run_failed.held_accepts(h.values, state.first, state.answer)
    if a.choice not in accepts:
        hint = (
            "（回答を変えるには --reask include か --reask exclude で質問を出し直す）"
            if state.answer in (HOLD, KEEP_PRIVATE) and not accepts
            else ""
        )
        raise Refused("invalid", f"停止 {a.stop} が今受け付ける選択肢は {'・'.join(accepts) or '無し'} で、{a.choice} は受けない{hint}")
    if a.answer is None or a.by is None or a.via is None:
        raise Refused("invalid", "--answer・--by・--via が必要")
    questions = run_failed.held_questions(h.values, a.stop, state.round, state.first, state.answer)
    assert questions is not None
    answered: dict[str, Any] = {
        "stop": a.stop,
        "choice": a.choice,
        "value": None,
        "to": None,
        "answer": a.answer if h.st.private else None,
        "by": a.by,
        "via": a.via,
        "answer_id": a.answer_id,
        "question_key": question_key(questions),
        "round": state.round,
        "question": run_failed.held_question_number(h.values, state.first, state.answer),
    }
    operates = a.choice in run_failed.HELD_OPERATIONS
    if operates or state.round:
        _check_asked(h, answered["question_key"], a.choice, accepts[a.choice])
    if not operates:
        ports.append(RECOVERY_ANSWERED, answered)
        return _noted(h, ports.state())
    if a.choice == INCLUDE:
        answered["published"] = list(h.values["published"])
    return _operate(h, ports, state, answered, lambda: ports.append(RECOVERY_ANSWERED, answered))


def _continue(h: Held, ports: Ports, state: HeldState, answered: Mapping[str, Any]) -> dict[str, Any]:
    """記録済みの `include`・`exclude` の続き。"""
    a = h.args
    if a.choice != answered["choice"]:
        raise Refused("precondition", f"停止 {a.stop} には {answered['choice']} の回答が記録済み。違う回答は受けない")
    if ports.moved(answered):
        return ports.finish(answered)
    ports.current()
    return _operate(h, ports, state, answered, None)


def _operate(h: Held, ports: Ports, state: HeldState, answered: Mapping[str, Any], record: Optional[Callable[[], None]]) -> dict[str, Any]:
    if state.applied is None:
        done = _include(h, ports, state, record) if answered["choice"] == INCLUDE else _exclude(h, ports, state, record)
        ports.append(RECOVERY_APPLIED, {"stop": h.args.stop, **done})
    # 記録の後に中断した再開は、リモートを見ずに、残った隔離したリポジトリを消して再実行する
    if h.folder.exists():
        shutil.rmtree(h.folder)
    return ports.finish(answered)


# --- 承認の確かめ -----------------------------------------------------------------------------------


def asked(path: Path, cwd: Path, key: str) -> bool:
    """この質問が、出す前に `ndf records reading add` で記録されたか（記録 `path` の行の `repo` と `question_key`）。"""
    user = git.Git(cwd)
    try:
        repo = user.remote_repo(user.remote())
        lines = path.read_text(encoding="utf-8").split("\n") if path.is_file() else []
    except (git.GitError, OSError) as exc:  # ファイル: 記録を確かめられなければ、出していない質問と同じに扱わずに理由を返す
        raise Refused("precondition", f"質問の記録を確かめられない: {exc}") from None
    return any(_row_matches(line, repo, key) for line in lines if line.strip())


def _row_matches(line: str, repo: str, key: str) -> bool:
    try:
        row = internal.read_record("reading-check", internal.parse_line(line))
    except internal.InternalError:  # noqa: NDF401 ファイル: 壊れた行・新しいバージョンの行は、質問の記録に数えない
        return False
    return row.get("repo") == repo and row.get("question_key") == key


def _check_asked(h: Held, key: str, choice: str, label: str) -> None:
    """回答を記録する前の確かめ: 質問の記録があり、経路（実行の状況から決める）の回答がこの質問と選択肢に合うか。"""
    a = h.args
    if not asked(h.sources.reading_log, h.cwd, key):
        raise Refused("precondition", "この質問を出した記録が無い。metrics.recovery の今の質問を asking.md の手順で出してから打つ")
    requests = h.sources.lane_requests(a.machine_id)
    if requests is None:
        if a.via != CHAT:
            raise Refused("invalid", "レーンの外では会話の回答（--via chat）だけを受け付ける")
        return
    if a.via == CHAT or a.answer_id is None:
        raise Refused("invalid", "レーンでは会話の回答を受け付けない。オーガナイザーの回答の --answer-id を付けて --via lane で打つ")
    request = requests.get(a.answer_id)
    if request is None or request.answer is None or request.body.get("kind") != h.sources.question_kind:
        raise Refused("precondition", f"リクエスト {a.answer_id} は回答の記録があるレーンの質問でない")
    if question_key(request.body.get("questions")) != key or request.answer.get("result") not in (choice, label):
        raise Refused("precondition", f"リクエスト {a.answer_id} の回答が、今の質問か選択肢 {choice} と食い違う")


# --- 操作 --------------------------------------------------------------------------------------------


def _open_isolated(h: Held) -> held_git.Isolated:
    return held_git.open_isolated(h.cwd, h.folder, str(h.values["remote"]), str(h.values["url"]), h.deadline)


def _check_tips(iso: held_git.Isolated, v: Mapping[str, Any], tips: Sequence[Optional[str]], *, include: bool) -> None:
    """照会した先頭 `tips` が承認した先頭のままで、操作に使うコミットがそろうか。`exclude` は設計 PR の先頭を確かめない（戻し先は固定）。"""
    if list(tips) != [v["before"], *([v["after"]] if include else [])]:
        raise held_git.HeldGitError("push 先の git ref の先頭が停止の時と違うので、承認は今の状態に使えない", retry=True)
    iso.fetch(v["branch_ref"], v["design_ref"])
    for sha in (v["before"], v["after"], *([v["worktree"]["head"]] if include else [])):
        if not iso.has(sha):
            raise held_git.HeldGitError(f"コミット {sha} が手元に無い")


def _held_ref(h: Held) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", h.args.machine_id).strip("-")
    return f"refs/{identity.FIXED_WORDS['workflow_namespace']}/held/{safe}/{h.args.stop}"


def _include(h: Held, ports: Ports, state: HeldState, record: Optional[Callable[[], None]]) -> dict[str, Any]:
    """2 つの先頭を 1 回でマージしたコミット M を 2 つの git ref へ送り、手元を進める。`recovery_applied` の中身を返す。"""
    v, iso = h.values, _open_isolated(h)
    if state.pushed is not None:
        merge = str(state.pushed["merge"])
        (head,) = iso.heads(v["design_ref"])
        if head is None or not iso.contains(head, merge, v["design_ref"]):
            return {"merge": merge, "reason": REVOKED, "published": list(v["published"])}
        return _advance_local(h, iso, merge)
    refs = (v["branch_ref"], v["design_ref"])
    merge = str(state.applying["merge"]) if state.applying is not None else ""
    tips = iso.heads(*refs)
    if state.applying is not None:
        if not iso.has(merge):
            raise held_git.HeldGitError(f"記録したマージのコミット {merge} が隔離したリポジトリに無い", retry=True)
        if tips == [merge, merge]:
            ports.append(RECOVERY_PUSHED, {"stop": h.args.stop, "merge": merge})
            return _advance_local(h, iso, merge)
    _check_tips(iso, v, tips, include=True)
    if record is not None:
        record()
    if state.applying is None:
        merge = iso.merge(v["worktree"]["head"], [v["before"], v["after"]])
    _check_merge(iso, v, merge)
    if state.applying is None:
        iso.keep(merge, _held_ref(h))
        ports.append(RECOVERY_APPLYING, {"stop": h.args.stop, "merge": merge})
    leases = [(v["branch_ref"], v["before"]), (v["design_ref"], v["after"])]
    refused = iso.push(leases, [f"{merge}:{v['branch_ref']}", f"{merge}:{v['design_ref']}"])
    if refused is not None:
        iso.verify()
        _check_tips(iso, v, iso.heads(*refs), include=True)
        raise held_git.HeldGitError(f"push が拒まれた（原因を除いて同じ recover を再実行する）: {refused}")
    ports.append(RECOVERY_PUSHED, {"stop": h.args.stop, "merge": merge})
    return _advance_local(h, iso, merge)


def _check_merge(iso: held_git.Isolated, v: Mapping[str, Any], merge: str) -> None:
    """M が 2 つの先頭を含み、設計 PR へ新たに届くコミットが、承認した「公開されるコミット」と一致するか。"""
    created = merge not in (v["worktree"]["head"], v["before"], v["after"])
    added = iso.added(merge, v["after"]) - ({merge} if created else set())
    if not (iso.git.is_ancestor(v["before"], merge) and iso.git.is_ancestor(v["after"], merge)) or added != set(v["published"]):
        raise held_git.HeldGitError("送るコミットが、承認した公開されるコミットと一致しないので何も送らない", retry=True)


def _advance_local(h: Held, iso: held_git.Isolated, merge: str) -> dict[str, Any]:
    v, tree = h.values, h.values["worktree"]
    held_git.update_local(iso, Path(tree["path"]), v["branch_ref"], tree["head"], merge, _held_ref(h))
    return {"merge": merge, "published": list(v["published"])}


def _exclude(h: Held, ports: Ports, state: HeldState, record: Optional[Callable[[], None]]) -> dict[str, Any]:
    """退避先へ退避用のコミットを送り、スプリントブランチを戻し先へ戻す（1 回の atomic push）。"""
    v, iso = h.values, _open_isolated(h)
    branch, backup = v["branch_ref"], v["backup_ref"]
    tip, kept = iso.heads(branch, backup)
    if state.applying is not None and [tip, kept] == [v["after"], state.applying["commit"]]:
        return {"commit": kept}
    if kept is not None:
        raise held_git.HeldGitError(f"退避先 {backup} が push 先にすでにあるので push しない", retry=True)
    _check_tips(iso, v, [tip], include=False)
    if record is not None:
        record()
    message = f"NDF の退避: {h.args.machine_id} {h.args.stage} 停止 {h.args.stop}"
    commit = iso.backup_commit(v["before"], message, h.at)
    if state.applying is None:
        ports.append(RECOVERY_APPLYING, {"stop": h.args.stop, "commit": commit, "backup": backup})
    refused = iso.push([(backup, ""), (branch, v["before"])], [f"{commit}:{backup}", f"{v['after']}:{branch}"])
    if refused is not None:
        iso.verify()
        tip, kept = iso.heads(branch, backup)
        if kept is not None:
            raise held_git.HeldGitError(f"退避先 {backup} が push 先にすでにあるので push しない", retry=True)
        _check_tips(iso, v, [tip], include=False)
        raise held_git.HeldGitError(f"push が拒まれた（原因を除いて同じ recover を再実行する）: {refused}")
    return {"commit": commit}
