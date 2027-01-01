"""`ndf run` の工程の実装。定義（`contracts/workflow/run/`）の `run` の名前で `ACTIONS` から選ばれる。

作業場所と Git の操作はここが行い、AI・GitHub・検査のコマンドは `job.outside` を呼ぶ。
作業場所を作る前に、設定の `workflow.commit_tools` の道具が PATH にあるかと、ディスクの空きを確かめて足りなければ空きを作り（`room.ensure_room`）、作った後は `.venv` を uv のキャッシュと共有する（`uv_share`）。
作業場所で打つコマンド（依存の用意・検査）と AI には、リポジトリごとに違う `COMPOSE_PROJECT_NAME` を渡す（`compose`。#5862）。
受け入れ条件を写したテストは、実装より先に書かせてコミットする（`write_tests`。#6040）。設計は検査とレビューの後に `docs` の工程が書かせる。
本番へのマージの承認（`approve_merge`）と、承認した先頭でだけマージする確かめは `gate` が持つ（#5851）。
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from typing import Any, Optional

from ndf.adapters import git_index
from ndf.adapters.git import MERGE_HEAD, Git, GitError
from ndf.adapters.github_pulls import pull_url
from ndf.adapters.secret_lines import redact
from ndf.core import approval_route, json_pointer, places, pull_setting, uv_share
from ndf.domains.run import (
    after_merge,
    branches,
    children,
    ci_rerun,
    collide,
    compose,
    criteria_marks,
    criteria_review,
    debt,
    deploys,
    design_ahead,
    design_ci,
    design_judge,
    design_move,
    design_only,
    destination,
    doc_checks,
    doc_review,
    found_outside,
    gate,
    guide_review,
    guides,
    human_guide,
    human_rows,
    kids_game,
    leftover,
    material,
    merged_outside,
    need_review,
    order,
    play,
    pr_text,
    prior,
    pull_marks,
    record,
    redesign,
    refactoring,
    regenerate,
    release_hold,
    remeasure,
    requirement_gate,
    requirement_snapshot,
    reviews,
    room,
    split,
    start_conditions,
    step_settings,
    stops,
    terms,
)
from ndf.domains.run import switch as mode_switch
from ndf.domains.run import claims
from ndf.domains.run.claims import call_or_say
from ndf.domains.run.docs import changed_files, docs
from ndf.domains.run.flow import RERUN_REASON, Action, Edited, Job, Settled, definition_file, drop_kept
from ndf.domains.run.gate import approve_merge
from ndf.domains.run.outside import Ahead, Answer, Behind, Conflict, Failed
from ndf.domains.run.pr_text import Part
from ndf.domains.ask import beginner_stage
from ndf.domains.records import assembled
from ndf.domains.records import doc_parts_decide as dpd
from ndf.domains.worktree import deps
from ndf.testing import means
from ndf.testing.scoped import SCOPE_KEY

# 検査とテストの設定の位置
SUITES = "/test/suites"
# commit の hook に要る道具の設定の位置
COMMIT_TOOLS = "/workflow/commit_tools"
# コードを書く工程のコミットの決まり。リファクタリングの Issue は工程の定義の `commits` で、項目ごとのコミットに替える（#6102）
NO_COMMITS = "コミット・push・PR の作成・Issue への書き込みはしない。変えたファイルはそのまま残す"
# 同じリポジトリの取得と worktree の増減は 1 つずつ行う（宛て先を決める取得と同じロック）
_SHARED = destination.SHARED
# 記録の項目: PR の本文に載せた、ほかの人の文の扱い（`issue_pull_note`）
OTHERS_NOTE = "others_note"


def check_commands(project: Mapping[str, Any]) -> list[str]:
    """手元で流す検査。静的解析は必ず流し、テストの全体は、任せられる CI が無いときだけ流す（`means.decide`）。"""
    lint = [s["command"] for s in json_pointer.value_of(project, SUITES, []) if s.get("kind") == "lint"]
    return [*lint, *(command for _, command in means.decide(project).suites)]


def choose_mode(job: Job, step: Mapping[str, Any]) -> str:
    """工程の定義の名前。キッズモードの段があれば `game`（#7511）。利用者の段階の行（ビギナーモード）が工程を決めていればそれ（#6702）。初期開発のフェーズなら `step` の `initial`、ほかは Issue と変える見込みのファイルから AI が選ぶ。"""
    destination.follow_moved(job)
    beginner = job.feature(beginner_stage.FEATURE)  # キッズモードでも、引いた値を工程の記録に残す（#7526）
    if kids_game.stage(job) is not None:
        job.save(mode_reason="キッズモードの段がある（kids.stage）")
        return kids_game.game_table()["workflow"]
    row = beginner_stage.decided_row(step_settings.opened(job.main)) if beginner else None
    if row is not None and row["workflow"] is not None:
        job.save(mode_reason="利用者の段階が工程を決めている（beginner.stage）")
        return str(row["workflow"])
    if not approval_route.guarded(destination.base_phase(job)):
        job.save(mode_reason="フェーズが初期開発")
        return step["initial"]
    if _asks_requirement(job):
        job.save(mode_reason="作り始める前に人の承認を取る Issue なので、受け入れ条件の見直しの工程のあるモードにする")
        return requirement_snapshot.REVIEWING_MODE
    picked = job.outside.pick_mode(job.prompt(step), job.main, step, definition_file(step["schema"]))
    job.charge(picked.spent, picked.account, mode_reason=picked.reason, mode_files=picked.files)
    job.say(f"モード {picked.mode}: {picked.reason}")
    return picked.mode


def _asks_requirement(job: Job) -> bool:
    """本文に、まだ承認されていない要求の承認の行か、要求の承認に置き換える設計の承認があるか（#7077）。
    見直しの工程の無いモード（`light`・`hotfix`）で、承認を求めないまま作らないために見る。"""
    body = job.outside.issue(job.number)["body"]
    if start_conditions.section_text(body, design_ahead.HEADING) is not None:  # 設計の承認で決めたことを、条件へ直してから作る（#7278）
        return True
    if criteria_marks.has_requirement(body):
        return criteria_marks.requirement_pending(body)
    return design_move.is_waiting(body)


def missing_commit_tools(project: Mapping[str, Any]) -> list[str]:
    """設定の `workflow.commit_tools` のうち PATH に無いコマンド。"""
    return [name for name in json_pointer.value_of(project, COMMIT_TOOLS, []) if shutil.which(name) is None]


def prepare(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """作業場所を作り依存を用意する。commit の hook に要る道具が足りなければ、何も作らずに止まる（#5812）。"""
    refuse_missing_tools(job)
    design_judge.reread(job)  # 作業場所を作ると実装を始めたことになり、人の書き換えを読まなくなる（#7261）
    git = Git(job.main)
    destination.ref(job)
    branch = _branch_name(job, git, step)
    tree = places.resolve("worktrees", job.main) / branch
    remote, base = job.data["remote"], job.data["base"]
    with _SHARED:
        git.fetch_branch_or_raise(remote, base)
        created = not tree.exists()
        if created:
            for note in room.ensure_room(job, [tree.parent, job.folder]):
                job.say(note)
            git.run("worktree", "prune")  # 消された作業場所の登録が残っていると、同じ場所へ作れない（#6256）
            git.run("worktree", "add", "--no-track", "-B", branch, str(tree), prior.start_point(job, git, branch))
        else:
            prior.advance_kept(job, git, branch, tree)
    job.save(branch=branch, worktree=str(tree))
    claims.note_waits(job, job.outside)  # 流している間に足された着手の条件を、PR とマージの前に見分ける（#6544）
    ready_deps(job, created)


def _branch_name(job: Job, git: Git, step: Mapping[str, Any]) -> str:
    """作業ブランチの名前。新しく決めた名前は、別のマシンも続けられるようにチケットの本文へ残す（`branches`。#7045）。"""
    known = branches.known_name(job, git)
    if known is not None:
        return known
    name = branches.new_name(job, step)
    failure = "作業ブランチの名前をチケットに残せない（別のマシンからは続けられない）"
    call_or_say(job, failure, lambda: job.outside.note_in_issue(job.number, branches.HEADING, f"`{name}`"))
    return name


def refuse_missing_tools(job: Job) -> None:
    """commit の hook に要る道具が PATH に無ければ、何も作らずに止まる（#5812）。"""
    missing = missing_commit_tools(destination.config_in(job.main))
    if missing:
        raise Failed(f"commit の hook に要る道具が PATH に無い: {', '.join(missing)}。入れてからもう一度実行する")


def ready_deps(job: Job, created: bool) -> None:
    """記録の作業場所の依存を用意する。作ったばかりの作業場所なら、`.venv` を uv のキャッシュと共有する。"""
    tree = job.tree
    if created:
        shared = uv_share.sync_venv(tree)
        if shared.warning() is not None:
            job.say(str(shared.warning()))
    done = deps.prepare(tree, if_unprepared=True, env={**_compose_env(job), **children.scratch_env()})
    if done.failed:
        raise Failed(f"依存の用意に失敗した（{done.failed}）: {' / '.join(done.tail)}")


def _compose_env(job: Job) -> dict[str, str]:
    """作業場所で打つコマンドと AI へ重ねる環境（`compose.env`）。"""
    return compose.env(job.tree, job.outside.repo, job.number)


def _ask(job: Job, step: Mapping[str, Any], failure: Optional[str], **extra: str) -> Answer:
    """工程の指示を AI に渡して回答を得て、費用を足す。`extra` は工程の指示だけが使う値。"""
    tree = job.tree
    project = destination.config_in(tree)
    scoped = [s[SCOPE_KEY] for s in json_pointer.value_of(project, SUITES, []) if s.get("kind") != "lint" and SCOPE_KEY in s]
    commands = [*check_commands(project), *(f"{c}（{{paths}} は触った所のテスト）" for c in scoped)]
    step, paths = refactoring.step_for(step, job.outside.issue(job.number)["title"], tree)
    found = step_settings.opened(job.main)
    prompt = job.prompt(
        step,
        worktree=tree,
        checks="\n".join(f"- {c}" for c in commands) or "- 決められたものは無い",
        failure=failure,
        commits=step["commits"] if "commits" in step else NO_COMMITS,
        rules=kids_game.build_rules(job, step.get("rules")),  # テストと実装の工程だけが持ち、直す工程の指示は使わない
        glossary=terms.guide(tree),
        environments=", ".join(step_settings.environment_names(found)) or "設定に無い（verify.environments）",
        settle_rule=step_settings.settle_rule(found),
        human_form=human_guide.FORM,
        **paths,
        **extra,
    )
    if failure is None:  # 失敗を直す AI には、失敗の出力だけを渡す
        prompt += prior.prompt_note(job.data)
    with terms.render_after(tree):
        answer = job.outside.ask(prompt, tree, job.talk_step(step), env=_compose_env(job))
    job.charge(answer.spent, answer.account, answer.talk)
    found_outside.keep_found(job, answer.out_of_scope)
    return answer


def write_tests(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """受け入れ条件を写したテストを AI に書かせ、実装より前のコミットにする（テスト駆動の順序を git と記録で確かめられるように）。

    記録の `test_commit` にコミットと足したファイルを残す。テストを足さなかったか、commit の hook が断ったら、hook を迂回せずに理由を残して進み、
    テストは実装と同じコミットに入る（承認の材料で、順序を確かめられないことを見せる）。"""
    answer = _ask(job, step, failure)
    git = Git(job.tree)
    git.run("add", "-A")
    files = git.run("diff", "--name-only", "HEAD").splitlines()
    if not files:
        job.save(test_commit={"reason": f"先に書くテストが無かった: {answer.summary}"})
        return
    done = git.attempt("commit", "-m", _harmless(job, f"{answer.title}\n\nRefs {job.name}"))
    if done.returncode != 0:
        said = redact((done.stdout + done.stderr).strip())[-500:]
        job.save(test_commit={"reason": f"テストだけのコミットを commit の hook が断ったので、実装と同じコミットに入れた: {said}"})
        return
    job.save(test_commit={"commit": git.rev_parse("HEAD"), "files": files})


def ai(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """AI にコードを書かせるか、失敗（`failure`）を直させる。実装からやり直す回（承認の却下・`--reject`・本文の書き換え）は理由を渡し、
    PR の材料も書き直させる。コードを書く回は、読んだ本文の人が書いた所のハッシュ値を記録の `authored` に残す（#6252）。
    設計だけの回では、設計のファイルに関わらない CI の失敗を直させず、範囲外の直しは元に戻す（`design_ci`。#7667）。"""
    if failure is not None and design_ci.skip_repair(job, failure):
        return
    if failure is None:
        job.outside.confirm_issue(job.number)  # 新しい書き換えを、下で本文を読む前に取り入れる（#7681）
    rejected = job.data.get("feedback")
    written = "title" not in job.data or rejected
    body = job.outside.issue(job.number)["body"] if written or failure is None else ""
    conditions = leftover.conditions_hash(body) if written else None  # AI が読む時点の条件（#6059）
    if failure is None:
        job.save(**{leftover.AUTHORED: leftover.authored_hash(body)})
    before = design_ci.outside_now(job) if failure is not None else frozenset()
    answer = _ask(job, step, failure, feedback=_build_note(job, rejected))
    if failure is not None:
        rerun = _ci_rerun(job, answer, design_ci.put_back(job, before, answer.summary, failure))
    else:
        rerun = None
        if (gate := job.outside.gates.get(job.number)) is not None:
            gate.keep_built()
    job.save(commit=answer.title, ci_rerun=rerun)
    if written:
        answer = _save_written(job, answer, body, conditions)
    if answer.material is not None or rejected:  # 失敗を直す工程は書かないので、コードを書いた回答のものを残す
        job.save(approval_material=answer.material)


def _build_note(job: Job, rejected: Optional[str]) -> str:
    """コードを書く AI へ足して渡す文: 実装からやり直す理由と、分けた Issue なら最初の範囲だけを作る指示（#6981）。"""
    redo = f"前の実装をやり直す。この作業場所に残る変更を読み、理由と今の Issue の本文に合わせて直すか捨てるかを決める。理由: {rejected}"
    return "\n\n".join(n for n in (redo if rejected else "", split.build_note(job.data)) if n)


def _ci_rerun(job: Job, answer: Answer, undone: Optional[str]) -> Optional[str]:
    """失敗を直す回の後に、CI の再実行だけで進める理由。作業場所を変えていれば、再実行でなく直しとして進めるので None
    （push すれば CI は新しい先頭で始めから走る）。"""
    return None if Git(job.tree).run("status", "--porcelain") else undone or answer.ci_rerun


def _save_written(job: Job, answer: Answer, body: str, conditions: Optional[str]) -> Answer:
    """コードを書いた回の AI の回答から、PR の題・説明と満たせなかった条件の残りを記録に残し、設計だけの回なら置き換えた回答を返す。
    `body` は AI が読んだ本文、`conditions` はその時点の条件のハッシュ値（#6059）。"""
    # その Issue 自身を待つ `after:` の行は揃わないので、着手の条件に書かずに残りの作業にする（#6670）
    code = answer.unmet_code or start_conditions.waits_on_self(answer.unmet, job.outside.repo, job.number)
    unmet = remeasure.kept_unmet(body, answer.unmet)
    if job.data.get(design_ahead.DRAWING):
        unmet = _design_left(job, unmet)
    elif criteria_marks.redesign_of(body) is not None:  # 直した設計の承認を、AI の回答によらず新しく問う（#7192）
        unmet = start_conditions.asking_design(unmet)
    elif design_move.design_approved(body):  # 承認した設計で実装する PR は設計の PR でないので、AI が書いた承認の行は残さない
        unmet = start_conditions.without_own_design(unmet)
    answers = material.criteria_in(answer.material)
    after = design_only.sort_left(body, answers, unmet, code)  # 設計の承認の後に何が残るか（#7400）
    if after is not None:
        unmet, code = after.unmet, after.builds and (code or bool(job.data.get(design_ahead.DRAWING)))
        if after.builds and answer.material is not None and job.data.get(design_ahead.DRAWING):
            answer = answer._replace(material={**answer.material, "criteria": design_only.met_by_design(answers)})
    job.save(**{design_only.KEY: None if after is None else design_only.left_text(after)})
    left = {"unmet": unmet, leftover.CODE: code, leftover.CONDITIONS: conditions}
    told = {"change_kind": answer.change_kind, guides.CHANGED: answer.operation_changed}
    job.save(title=answer.title, summary=answer.summary, feedback=None, **told, **left)
    return answer


def _design_left(job: Job, unmet: Sequence[str]) -> list[str]:
    """設計だけの回の AI の残り `unmet` を、承認の後の残りにする（#7278）。

    残りにはこの PR の設計の承認の行を必ず入れる。AI が書いた、ほかの人が決めることは別の質問にせず、承認の材料の「決めること」へ移す。"""
    rows = [" ".join(u.split()) for u in start_conditions.asking_design(unmet)]
    asks = [u for u in rows[1:] if u.startswith(f"{start_conditions.DECIDE}:")]
    if asks:
        body = job.outside.issue(job.number)["body"]
        kept = start_conditions.section_text(body, design_ahead.HEADING)
        rows_kept = [] if kept is None else kept.splitlines()
        added = [requirement_gate.decision_row(u.partition(":")[2].strip()) for u in asks]
        text = "\n".join(dict.fromkeys([*rows_kept, *added]))
        job.outside.note_in_issue(job.number, design_ahead.HEADING, text)
    return [u for u in rows if u not in asks]


def check(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """残す `human:` の行に手順があるか（`human_rows`。#7055）と、設定の検査のコマンドと、リファクタリングで触った範囲の指標（`debt.worsened_logs`。#6153）を確かめる。"""
    human_rows.add_guides(job, step)
    tree = job.tree
    git = Git(tree)
    marks = [line for line in git.attempt("diff", "--check", "HEAD").stdout.splitlines() if line.endswith("leftover conflict marker")]
    if marks:
        raise Failed("衝突マーカーが残っている", "\n".join(marks))
    git.run("add", "-A")  # 新しいファイルも検査の対象にする
    if job.data.get(design_ahead.DRAWING) and (extra := design_ahead.outside_design(changed_files(git, job.changed_since()))):
        rows = "\n".join(f"- {path}" for path in extra)
        raise Failed(
            "設計だけを作る回なのに、設計の承認の前にほかのファイルを変えた", f"次の変更を取り消し、残りとして unmet に書く:\n{rows}"
        )
    logs = [*doc_checks.failure_logs(job, check_commands(destination.config_in(tree)), step["seconds"]), *debt.worsened_logs(job)]
    if logs:
        raise Failed(f"検査が {len(logs)} 件落ちた", "\n\n".join(logs))


def pr(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """PR を出す。出す前に Issue の本文を読み直し、流している間の書き換えと足された着手の条件を見る（`claims.recheck_body`。#6544）。
    マージの工程で衝突を解き終えたなら、push の前にマージ先が進んで衝突していないかを確かめる（`_settle_newer_base`。#6969）。"""
    claims.recheck_body(job, job.outside)
    human_rows.point_to_procedures(job)
    git, data = Git(job.tree), job.data
    commit_pending(job, git, lambda: f"{data['commit']}\n\nRefs {job.outside.tracker().ref(job.number)}")
    if git.run("rev-list", "--count", f"{data['remote']}/{data['base']}..HEAD").strip() == "0":
        _settle_unchanged(job)
    if order.resolving(job):
        _settle_newer_base(job, step, git)
    while not prior.push(job, git):  # リモートの続きをマージした。合わせた結果は PR の CI が確かめる
        pass
    open_pull = "pr" in data and job.outside.pull_open(data["pr"])
    if open_pull:
        _name_design(job, data["pr"])
    title, body = _pull_text(job)
    if "pr" in data:
        # 却下の後の作り直しと満たせなかった条件を、出した PR にも映す（`Closes` のまま閉じさせない。#6236）
        if open_pull:
            job.outside.update_pr(data["pr"], title, body)
            return
        job.say(f"PR #{data['pr']} はマージ済みか閉じているので書き換えず、新しい PR を出す")  # 続きの作業を別の PR にする（#6291）
    number = job.outside.create_pr(data["branch"], data["base"], title, body, pull_setting.assignees(lambda: destination.project(job)))
    _mark_pull(job, number)  # 記録より先に付ける（間で落ちても、流し直しが同じ PR に付け直す）
    job.save(pr=number)
    if _name_design(job, number):
        job.outside.update_pr(number, *_pull_text(job))
    if gate.held_before_merge(job):  # 承認の前にマージしない PR は下書きで出す。外すのは承認の工程（#6300）
        gate.hold_draft(job)
    job.say(f"PR #{data['pr']} を出した")


def _name_design(job: Job, number: int) -> bool:
    """残りの設計の承認の行の、これから出す PR を指す置き換え記号を、出した PR `number` の URL にする。変えたか（#7400）。
    記号のまま PR の本文に残すと、着手の条件の本物の URL の行と別の条件に見えて、承認しても済みにならない。"""
    unmet = job.data.get("unmet")
    if not unmet:
        return False
    named = start_conditions.with_design_pr(unmet, pull_url(job.outside.repo, number))
    if named == unmet:
        return False
    job.save(unmet=named)
    return True


def _mark_pull(job: Job, pr: int, verify: bool = False) -> None:
    """出した PR に、設定のラベルを付ける（`pull_marks`。#7045）。担当者は PR を作るときに付く（#7114）。"""
    pull_marks.put_on(job.outside.pull_reader, pr, lambda: destination.project(job), job.data.get("change_kind"), job.say, verify)


def _settle_unchanged(job: Job) -> None:
    """AI が何も変えなかった Issue を、受け入れ条件がマージ済みの PR と根拠で満たされていれば閉じて終える（`flow.Settled`。#6457）。

    満たされているとは、本文の `## 受け入れ条件` の章のチェックの無い行がすべて、AI が満たしたと根拠（テストの名前・ファイルの場所・
    Issue・PR の URL。#6491）を添えて回答した条件か、承認の記録のある `decide:` の行（#6524）で、根拠のファイルが既定のブランチにあり、AI が満たせないと回答した条件が無く、
    この Issue の作業ブランチからマージした PR があることである。満たせば行にチェックを付け、根拠（PR と、条件ごとの根拠とその種類）を
    本文の章に書いて閉じる。満たされない行が `check:` と `human:` だけなら確かめ待ちにして終え（`_settle_to_verify`。#6687）、
    ほかの満たされない行があれば、その行を理由に添えて今まで通り止まる。"""
    body = job.outside.issue(job.number)["body"]
    done = _files_on_default(job, criteria_marks.tested_criteria(material.answered_criteria(job.data)))
    # 人かレフェリーが承認した `decide:` の行は、承認の記録で満たす（#6524）
    done = {**criteria_marks.approved_decisions(body, (leftover.PROGRESS_SECTION, criteria_marks.NOTES_HEADING)), **done}
    left = criteria_marks.left_criteria(body, done, job.data["unmet"])
    if leftover.only_checks(left):
        _settle_to_verify(job, body, done, left)
    if left:
        raise Failed(f"{stops.NO_CHANGE}（満たされない受け入れ条件: {' / '.join(left)}）", note=stops.no_change_note())
    if not criteria_marks.open_criteria(body):  # 判定する行が無い
        raise Failed(stops.NO_CHANGE, note=stops.no_change_note())
    merged = branches.merged_pull(job.outside, job.main, job.number, job.data["branch"])
    if merged is None:
        raise Failed(f"{stops.NO_CHANGE}（受け入れ条件は満たされているが、マージした PR が見つからない）", note=stops.no_change_note())
    url = pull_url(job.outside.repo, merged.number)
    why = criteria_marks.grounds(body, done, url)
    job.outside.check_criteria(job.number, done)
    job.outside.append_to_issue(job.number, why)
    job.outside.close_issue(job.number, why)
    raise Settled(f"受け入れ条件がマージ済みの {url} と根拠で満たされているので、Issue を閉じた")


def _settle_to_verify(job: Job, body: str, done: Mapping[str, str], left: list[str]) -> None:
    """AI が何も変えず、満たされない条件 `left` が `check:` と `human:` の行だけの Issue を、止まりにせず確かめ待ちにして終える（#6687）。

    確かめた条件 `done` の行にチェックを付け、残りを本文の `## 着手の条件` に書いて条件待ちにし、記録の残りにして `partial` で終える。
    `ndf supervisor` は残りにコードの作業が無いので続きの build に戻さず、確かめ待ちに置いて `ndf verify` に回す。"""
    if done:
        job.outside.check_criteria(job.number, done)
    job.save(unmet=left, **{leftover.CODE: False, leftover.CONDITIONS: leftover.conditions_hash(body)})
    after_merge.wait_on(job, left)
    raise Settled(f"満たされない受け入れ条件が確かめだけなので、確かめ待ちにした: {' / '.join(left)}")


def _files_on_default(job: Job, done: Mapping[str, str]) -> dict[str, str]:
    """確かめた条件 `done` から、根拠のファイルがリモートの既定のブランチに無いものを除く（#6491）。既定のブランチが分からなければ、ファイルの根拠はどれも認めない。"""
    paths = set(criteria_marks.file_paths(done).values())
    if not paths:
        return dict(done)
    git, remote = Git(job.tree), job.data["remote"]
    branch = git.remote_default_branch(remote)
    if branch is None:
        return criteria_marks.without_files(done, paths)
    specs = {path: f"{remote}/{branch}:{path}" for path in paths}
    missing = git.missing_objects(list(specs.values()))
    return criteria_marks.without_files(done, {path for path, spec in specs.items() if spec in missing})


def commit_pending(job: Job, git: Git, message: Callable[[], str]) -> None:
    """作業場所の変更（とマージの途中の結果）があれば `message()` でコミットする。hook が断ったら、出力を直す工程へ渡す。

    文はコミットするときだけ組む（Issue の参照を引くのは、変更があるときだけにする）。"""
    git.run("add", "-A")
    if git.run("status", "--porcelain") or git.commit_or_none(MERGE_HEAD) is not None:
        done = git.attempt("commit", "-m", _harmless(job, message()))
        if done.returncode != 0:  # hook の出力を直す工程へ渡す。理由は毎回変わる出力を含めず、同じ失敗と数えられる形にする（#6245）
            raise Failed("commit の hook が断った", f"## git commit の hook\n{(done.stdout + done.stderr).strip()}")


def _pull_text(job: Job) -> tuple[str, str]:
    """今の記録から組む、PR の題と本文。"""
    data = job.data
    note = f"Docs: {pr_text.docs_line(data['docs'])}\n\n" if data.get("docs_asked") else ""
    mode = f"Mode: {data['mode']}（{data['mode_reason']}）\n\n" if "mode" in data else ""
    told = [
        Part(f"{reviews.redacted_lines(data['summary'])}\n\n"),
        Part(material.pr_note(data)),
        Part(_outside_texts_note(job)),
        Part(debt.metrics_note(job)),
    ]
    read = [Part(reviews.review_note(data)), Part(doc_review.docs_review_note(data)), Part(guide_review.guides_note(data))]
    shown = [Part(mode), *read, Part(ci_rerun.note(data)), Part(note)]
    body = pr_text.within_limit([Part(_issue_line(job), keep=True), *told, *shown, Part(f"{_close_line(job)}\n", keep=True)])
    return _harmless(job, data["title"]), _harmless(job, body)


def _outside_texts_note(job: Job) -> str:
    """PR の本文に載せる、ほかの人の文の扱い（`issue_gate.Gate.pull_note`）。載せた文は記録の `OTHERS_NOTE` に残す（#7683）。"""
    gate = job.outside.gates.get(job.number)
    note = gate.pull_note() if gate is not None else ""
    if note or job.data.get(OTHERS_NOTE):
        job.save(**{OTHERS_NOTE: note})
    return note


def _show_late_rewrites(job: Job) -> None:
    """PR の本文を書いた後、マージまでに進めたほかの人の書き換えも、マージした PR の本文に載せる（#7683）。書けなくても、済んだマージは失敗にしない。"""
    gate = job.outside.gates.get(job.number)
    if gate is None or prior.is_authors_pull(job.data):  # 作者が書いた題と本文は書き換えない（#7119）
        return

    def show() -> None:
        if gate.pull_note() != (job.data[OTHERS_NOTE] if OTHERS_NOTE in job.data else ""):
            job.outside.update_pr(job.data["pr"], *_pull_text(job))

    call_or_say(job, "マージの後に、ほかの人の書き換えを PR の本文へ載せられない", show)


def rerun_ci(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """CI の落ちたジョブを再実行して待ち、再実行した事実と理由を PR の本文へ映す（`ci_rerun`。#6362）。"""
    if "pr" not in job.data or failure is None:  # 直す工程の後にだけ入るので、失敗の記録は必ずある
        raise Failed(f"AI が CI の再実行で直ると返したが、PR がまだ無い: {job.data[RERUN_REASON]}")

    def show(done: Job) -> None:
        if not prior.is_authors_pull(done.data):  # 作者が書いた題と本文は書き換えない（#7119）
            done.outside.update_pr(done.data["pr"], *_pull_text(done))

    ci_rerun.rerun_fallen(job, step, failure, show)


def _harmless(job: Job, text: str) -> str:
    """PR の題・本文とコミットのメッセージから、この Issue のほかを閉じる closing keywords と、CI を飛ばすマーカーを外す（`pr_text.harmless`）。
    Issue の管理先が GitHub Issues でなければ、closing keywords はすべて外す（#6347）。"""
    own = job.number if job.outside.tracker().closes_on_merge else None
    return pr_text.harmless(text, job.outside.repo, own)


def _issue_line(job: Job) -> str:
    """PR の本文の先頭に置く、元の Issue へのリンク。`Closes`・`Refs` と違い、満たせなかった条件や宛て先のブランチによらず同じ形で載せる（#6034）。"""
    return f"{pr_text.ISSUE_LINE}{job.outside.tracker().link(job.number)}\n\n"


def _close_line(job: Job) -> str:
    """PR の本文の Issue への参照。満たせなかった受け入れ条件があれば、マージで閉じないように `Refs` にして残りとマーカーを並べる（`leftover`）。
    マージで閉じない管理先（Redmine。#6347）は `Refs` にし、片付けの工程が閉じる。"""
    issues = job.outside.tracker()
    ref = issues.ref(job.number)
    if not job.data.get("unmet"):
        if _deploy_rows(job):  # マージで閉じると、デプロイが落ちても Issue が完了に見える
            return f"本番へのデプロイが通った後に Issue を閉じる。\n\nRefs {ref}"
        return f"Closes {ref}" if issues.closes_on_merge else f"マージの後に ndf run が閉じる。\n\nRefs {ref}"
    return f"{leftover.pull_note(job.data)}\n\nRefs {ref}"


def verify(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """ブランチ戦略の設定の検証ブランチ（`branches.verify`）ごとに、作業ブランチのコミットを cherry-pick した PR を出してマージし、デプロイを待つ。

    検証ブランチごとに、ベースブランチをマージするか（`include_base`）・マージする主体（`merge_actor`）・デプロイの結果の読み方（`deploy`）を変えられる（#7046）。
    進みは記録の `verify`（検証ブランチ → `pr`・`merged`・`deploy`）に残し、もう一度実行すると終わった所を飛ばす。設定が無ければ何もしない。
    工程の途中で落ちた実行の回復では、落ちる前に書いた進みから続ける（マージ済みの PR を作り直さない。#6293）。"""
    strategy = destination.base_strategy(job)
    if strategy is None or not strategy.verify_branches:
        job.skip()
        return
    before = record.interrupted()
    if before is not None and "verify" in before:
        job.data["verify"] = before["verify"]
    done: dict[str, dict[str, Any]] = job.data.setdefault("verify", {})
    for target in strategy.verify_branches:
        name = target["branch"]
        row = done.setdefault(name, {})
        if "pr" not in row:
            row.update(_pick_onto(job, name, bool(target.get("include_base"))))
            row["pr"] = job.outside.create_pr(
                row["branch"],
                name,
                _harmless(job, f"{job.data['title']}（{name}）"),
                _verify_body(job, name),
                pull_setting.assignees(lambda: destination.project(job), verify=True),
            )
            _mark_pull(job, row["pr"], verify=True)
            job.save(verify=done)
            job.say(f"{name} へ PR #{row['pr']} を出した")
        if not row.get("merged"):
            _land_verified(job, step, target, row)
            row["merged"] = True
            job.save(verify=done)
            with _SHARED:
                Git(job.main).attempt("push", job.data["remote"], "--delete", row["branch"])  # GitHub がマージの後に消していれば失敗する
        if "deploy" not in row:
            row["deploy"] = _await_verified(job, step, name, row["pr"], target.get("deploy"))
            job.save(verify=done)
            job.say(f"{name} のデプロイ: {row['deploy'] or 'workflow の設定が無いので待たない'}")


def _land_verified(job: Job, step: Mapping[str, Any], target: Mapping[str, Any], row: dict[str, Any]) -> None:
    """検証ブランチ `target` への PR をマージする。ベースブランチをマージする設定で、必須のチェックに落ちたか衝突したら、記録 `row` から
    PR を外して、次の実行で最新のベースブランチをマージし直させる（同じ短命ブランチへ push するので、PR は同じものを使う。#7046）。"""
    name, pr = target["branch"], row["pr"]
    try:
        gate.land(job, step, pr, row["head"], job.outside.required_checks(name), into=name)
    except (Behind, Failed) as failed:
        behind = isinstance(failed, Behind)
        if target.get("include_base") and (behind or failed.log is not None):
            del row["pr"]
        if behind:
            raise Failed(f"{name} への PR #{pr} が検証ブランチと衝突しているか遅れている（{failed}）") from failed
        raise


def _await_verified(job: Job, step: Mapping[str, Any], name: str, pr: int, how: Any) -> Optional[str]:
    """検証ブランチ `name` のデプロイを設定の `deploy`（`how`）で待ち、通ったことを示す URL か文を返す。設定が無ければ None。"""
    if how is None:
        return None
    if isinstance(how, str):
        return job.outside.await_deploy(how, name, pr, step["seconds"], step["interval"])
    return deploys.await_verified(job.outside.pull_reader(), Git(job.main), job.data["remote"], pr, name, how)


def _pick_onto(job: Job, target: str, include_base: bool) -> dict[str, str]:
    """作業ブランチのコミット（マージを除く）を `target` の上へ移した短命ブランチを push し、ブランチ名と先頭を返す。

    移すのは `rebase --onto`（`<base>..HEAD` の cherry-pick と同じ）。作業ブランチへ検証ブランチをマージしない（起点を汚さないため）。
    `include_base` なら、短命ブランチの中で `target` の先頭へベースブランチの先頭をマージし、その上へ移す（#7046）。
    衝突したら短命ブランチを捨てて止まる。"""
    data = job.data
    remote, short = data["remote"], f"{data['branch']}-for-{target.replace('/', '-')}"
    onto, where = f"{remote}/{target}", target
    head = Git(job.tree).rev_parse("HEAD")
    place, git = places.resolve("worktrees", job.main) / short, Git(job.main)
    with _SHARED:
        git.fetch_branch_or_raise(remote, target)
        if include_base:
            git.fetch_branch_or_raise(remote, data["base"])
        git.attempt("worktree", "remove", "--force", str(place))  # 前の実行が途中で落ちて残したもの
        git.run("worktree", "add", "--no-track", "-B", short, str(place), head)
    try:
        work = Git(place)
        if include_base:
            onto, where = _with_base(job, work, onto, target), f"{data['base']} をマージした {target}"
        moved = work.attempt("rebase", "--onto", onto, f"{remote}/{data['base']}", short)
        if moved.returncode != 0:
            work.attempt("rebase", "--abort")
            raise Failed(f"{where} の上へ作業ブランチのコミットを移すと衝突した: {(moved.stdout + moved.stderr).strip()[-2000:]}")
        work.run("push", "--force", remote, short)
        return {"branch": short, "head": work.rev_parse("HEAD")}
    finally:
        with _SHARED:
            git.attempt("worktree", "remove", "--force", str(place))
            git.attempt("branch", "-D", short)


def _with_base(job: Job, work: Git, onto: str, target: str) -> str:
    """短命ブランチの作業場所 `work` で、検証ブランチの先頭 `onto` へベースブランチをマージしたコミット。衝突したら `Failed`。"""
    base = job.data["base"]
    work.run("switch", "--quiet", "--detach", onto)
    merged = work.attempt("merge", "-m", f"{target} へ {base} をマージする", f"{job.data['remote']}/{base}")
    if merged.returncode != 0:
        raise Failed(f"{target} へ {base} をマージすると衝突した: {(merged.stdout + merged.stderr).strip()[-2000:]}")
    return work.rev_parse("HEAD")


def _verify_body(job: Job, target: str) -> str:
    moved = f"{job.data['branch']}（PR #{job.data['pr']}）のコミットを {target} の上へ移した。"
    tail = Part(f"{moved}\n\nRefs {job.name}\n", keep=True)
    return _harmless(
        job, pr_text.within_limit([Part(_issue_line(job), keep=True), Part(f"{reviews.redacted_lines(job.data['summary'])}\n\n"), tail])
    )


def merge(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """CI を待ってマージする（人がマージする設定なら、人のマージを待つ。`gate.land`）。人が下書きにした PR なら、何も待たずに止まる（`gate.refuse_draft`）。CI を待つ前に、マージの順番（`order`）を押さえ、
    変えたファイルの重なる先の PR と、デフォルトブランチの CI が落ちている間と承認済みの版上げの止め（`order.wait_base`）があれば待つ。
    順番は、マージされるまで（衝突を解く間・失敗を直す間も）押さえ続ける。CI・検査の失敗を直す間だけは順番を譲る（`order.step_aside`。#6271）。
    AI が衝突を解く間は、CI の通った後の PR に追い越させる（`order.start_resolving`）。衝突を解くのは順番が来たときだけで、
    前の CI が落ちていれば、その失敗も一緒に直してから push する（`_take_base`。#6820）。
    後の PR は、追い越すと衝突を解いている PR をまた衝突させるなら待つ（`collide`）。ファイルが重なっても実際に衝突しない先の PR は待たない（`collide.apart`。#6980）。解き終えて push する前にマージ先が進んで
    衝突するなら、PR の工程が続けて解いてから push する（`_settle_newer_base`。#6969）。
    マージを送る直前に Issue の本文を読み直し、書き換えがあれば実装の工程へ戻り、足された着手の条件があれば止まる（`claims.recheck_body`。#6544）。
    順番を待つ間に自分の PR が外でマージされたら、待つのをやめてマージ済みとして終える（#6790）。
    マージを送る前に、要求の承認の後に受け入れ条件の意味が変わっていれば、マージせずに承認を取り直す（`requirement_snapshot`。#7076）。
    マージ済みの PR の続きは、決まっていない設計の承認があれば止まる（`claims.hold_for_design`。#6551）。
    工程に入った時にもう外でマージされていれば、作業ブランチを push し直さずに終える（`merged_outside`。#7180）。"""
    drop_kept(job)  # 前の CI の失敗は、再実行で通ったか、直して承認を移した。この後の衝突へ持ち越さない
    try:
        if not merged_outside.passed_at_merge(job):
            gate.refuse_draft(job)
            _merge_in_turn(job, step)
    except Conflict:
        order.start_resolving(job, *_resolving_from(job, Git(job.tree)))
        raise
    except Failed as failed:
        order.step_aside(job)
        raise doc_checks.for_docs(job, failed) from failed
    except Edited:
        order.step_aside(job)
        raise
    order.drop_turn(job)


def _resolving_from(job: Job, git: Git) -> tuple[Optional[str], Optional[str]]:
    """衝突を解き始める PR の、push した作業ブランチの先頭と、解くマージ先（`order.start_resolving` に渡す。#6969）。"""
    remote = job.data["remote"]
    return git.commit_or_none(f"refs/remotes/{remote}/{job.data['branch']}"), git.commit_or_none(f"{remote}/{job.data['base']}")


def _merge_in_turn(job: Job, step: Mapping[str, Any]) -> None:
    tree = job.tree
    checks = means.decide(destination.config_in(tree)).required
    overtakes = True  # 追い越してもマージできなかったら、この工程では自分の番まで待つ
    while True:
        prior.catch_up(job, Git(tree))  # 作業場所が PR の先頭より古いまま、古い先頭を待ち続けない（#7011）
        _push_checked(job, step, Git(tree))  # 前の実行が検査で止まり、push せずに残したマージも含む
        files = order.pr_files(job)
        head = Git(tree).run("rev-parse", "HEAD").strip()
        order.claim_turn(job, files, head)
        turn = _await_turn(job, step, files, head, checks if overtakes else None)
        if turn is order.Turn.MERGED:
            # 外でマージされた: 本文と承認は読み直さず、作業ブランチの先頭が入ったことだけを確かめて終える（#6790）
            gate.land(job, step, job.data["pr"], head, [])
            return
        # 承認した要求の意味が変わったか、設計に変更要求が届いていれば、マージせずに承認を取り直す（#7076・#7602）
        if requirement_snapshot.recheck_at_merge(job, step) or redesign.back_to_design(job):
            return
        order.start_landing(job)
        try:
            _land_confirmed(job, step, head, checks)
            return
        except (Ahead, release_hold.Held) as moved:  # 読んだ後に、リモートの作業ブランチが進んだか、版上げが承認された（#7754）
            if isinstance(moved, Ahead) and not prior.catch_up(job, Git(tree)):
                raise
            job.say(f"{moved} → 作業場所と順番を確かめ直してからマージし直す")
            order.stop_landing(job)
        except Behind as behind:
            if turn is order.Turn.OVERTAKE:  # 解くのは自分の番が来てから（#6820）
                job.say(f"{behind} → 自分の番が来るまで待つ")
                order.stop_landing(job)
                overtakes = False
                continue
            if _in_base(job, Git(tree), head):  # 外でマージされた後に、マージの後のマージ先へ進めない（#6468）
                job.say(f"{behind} → 作業ブランチの先頭はもうマージ先に入っているので、マージ済みとして終える")
                gate.land(job, step, job.data["pr"], head, [])
                return
            job.say(f"{behind} → マージ先を作業場所へマージする")
            fallen = job.outside.fallen_log(head, checks)
            if fallen is not None:
                gate.keep_approval(job, head)
            _take_base(job, Git(tree), step["seconds"], fallen)


def _land_confirmed(job: Job, step: Mapping[str, Any], head: str, checks: Sequence[str]) -> None:
    """本文と承認を確かめ直してから、先頭 `head` をマージする。"""
    body = claims.recheck_body(job, job.outside)  # マージの直前に本文を読み直す（#6544）
    claims.hold_for_design(job, body)  # 設計の承認の前に作りを入れない（#6551）
    gate.hold_to_approved(job, head)  # 承認した先頭を expect_head にしてマージする
    queued = gate.land(job, step, job.data["pr"], head, checks)
    if queued:  # マージされるのを待ち始めた時刻（`ndf run --report` の merge queue の時間。#6070）
        job.data["times"][-1]["queued"] = queued
    _show_late_rewrites(job)


def _await_turn(job: Job, step: Mapping[str, Any], files: list[str], head: str, checks: Optional[Sequence[str]]) -> order.Turn:
    """マージの順番と、デフォルトブランチの CI の直しを待つ。`checks` は、先の相手を追い越すかを決める必須のチェック（None なら追い越さない）。"""
    pr, outside = job.data["pr"], job.outside

    def merged() -> bool:
        return claims.own_pull_merged(job, outside)

    def ready(repaired: bool) -> bool:
        if checks is None:
            return False
        why = f"PR #{pr} をいまマージできるかを読めない"
        return bool(call_or_say(job, why, lambda: outside.can_merge(pr, head, checks, repaired), otherwise=False))

    apart = collide.apart(job)
    overtaking = order.Overtaking(ready, collide.checker(job), apart) if checks is not None else order.Overtaking(apart=apart)
    turn = order.wait_turn(job, files, step["seconds"], step["interval"], merged, overtaking)
    held = partial(release_hold.waits_for_release, job.folder, job.number, Git(job.tree), head, job.data["base"])
    if turn is not order.Turn.MERGED and order.wait_base(job, step["interval"], merged, held):
        return order.Turn.MERGED
    return turn


def _push_checked(job: Job, step: Mapping[str, Any], git: Git) -> None:
    """まだ push していないコミット（マージ先のマージ）があれば、検査（`check`）を通してから push する。

    衝突しなくても、両方の変更が合わさって検査に落ちることがある。落ちたら push せずに、直す工程へ渡す。"""
    remote, branch = job.data["remote"], job.data["branch"]
    pushed = f"refs/remotes/{remote}/{branch}"
    if git.has_ref(pushed) and git.run("rev-list", "--count", f"{pushed}..HEAD").strip() == "0":
        return
    check(job, step, None)
    while not prior.push(job, git):  # リモートの続きをマージしたら、合わせた結果も検査する
        check(job, step, None)


def _settle_newer_base(job: Job, step: Mapping[str, Any], git: Git) -> None:
    """push の前にマージ先が進んでいて、マージすると衝突するなら、続けてマージして解く（`_take_base` が `Conflict` を上げる）。

    衝突を解き終えた先頭を push すると、CI を 1 回流してから、また衝突を解くことになるためである（#6969）。作り直すファイルだけの衝突は数えない。"""
    theirs = _fetch_base(job, git)
    if git.is_ancestor(theirs, "HEAD"):
        return
    try:
        conflicted = collide.conflicted(job, git, "HEAD", theirs)
    except GitError as exc:
        job.say(f"push の前に、進んだマージ先と衝突するかを試せない（試さずに push する）: {exc}")
        return
    if not conflicted:
        return
    job.say(f"push の前にマージ先が進み、{', '.join(sorted(conflicted))} で衝突する → 続けて解いてから push する")
    try:
        _take_base(job, git, step["seconds"], None)
    except Conflict:
        order.start_resolving(job, *_resolving_from(job, git))  # 解くマージ先と、解き始めた時刻を新しくする
        raise


def _fetch_base(job: Job, git: Git) -> str:
    """マージ先を取ってきて、その参照（`<remote>/<base>`）を返す。"""
    remote, base = job.data["remote"], job.data["base"]
    with _SHARED:
        git.fetch_branch_or_raise(remote, base)
    return f"{remote}/{base}"


def _in_base(job: Job, git: Git, head: str) -> bool:
    """作業ブランチの先頭 `head` が、もうマージ先に入っているか（PR が外でマージされた後。#6468）。"""
    return git.is_ancestor(head, _fetch_base(job, git))


def _take_base(job: Job, git: Git, seconds: float, fallen: Optional[str]) -> None:
    """マージ先を作業場所へマージする。push は検査の後（`_push_checked`）。

    生成物だけの衝突は作り直して解き（`regenerate`）、ほかの衝突は、マーカーを残したまま `Conflict`。
    `fallen` は前の CI の落ちたログ（落ちていなければ None）。あれば衝突と一緒に AI へ渡し、衝突が無くても `Failed` で直す工程へ渡す。
    失敗を残したまま push すると、同じ失敗で CI の 1 回分が無駄になるためである（#6820）。"""
    base = job.data["base"]
    theirs = _fetch_base(job, git)
    ours = git.rev_parse("HEAD")
    since = git.merge_base(ours, theirs)
    candidates = assembled.touched(job.tree, git, since, ours, theirs) if terms.release_assembled(job.tree) else assembled.Touched([], [])
    merged = git.attempt("merge", "-m", f"{base} をマージする", theirs)
    left = _carry_assembled(job, git, candidates, (since, ours, theirs), merged.returncode == 0)
    if merged.returncode == 0 and left:
        raise Conflict("まとめの文書への変更を断片へ移せない", _left_note(left))
    if merged.returncode != 0 and not git_index.unmerged_entries(git) and not left:
        git.run("commit", "--no-edit")  # 衝突はまとめの文書だけで、断片へ移して解けた
    elif merged.returncode != 0:
        note = regenerate.settle_generated(job, git, seconds, _compose_env(job))
        if note is not None or left:
            files = git.run("status", "--short")
            log = f"{base} をマージすると衝突した。マーカーが作業場所に残っている\n{files}\n{merged.stdout}"
            log = f"{log}\n{note}" if note else log
            log = f"{log}\n\n{_left_note(left)}" if left else log
            if fallen is not None:
                log = f"{log}\n\n# 前の CI の失敗\n\n衝突を解くだけで終えず、次の失敗の原因も一緒に直す。\n\n{fallen}"
            _note_conflicted(job, git)
            raise Conflict(f"{base} と衝突した", log)
    if fallen is not None:
        raise Failed(f"前の CI が落ちたままなので、{base} をマージしただけでは push しない", fallen)


def _note_conflicted(job: Job, git: Git) -> None:
    """衝突したファイルを、時刻とともに記録に足す。`ndf supervisor` が衝突しやすい文書を選ぶのに読む（#6837）。"""
    names = sorted({path for path, _ in git_index.unmerged_entries(git)})
    if names:
        before = job.data["conflicted"] if "conflicted" in job.data else []  # 前のバージョンの記録は項目を持たない
        job.save(conflicted=[*before, {"at": record.now(), "files": names}])


def _carry_assembled(job: Job, git: Git, candidates: assembled.Touched, refs: tuple[str, str, str], committed: bool) -> list[str]:
    """まとめの文書を版上げで組み立てる設定で、PR がまとめの文書に直に書いた変更を断片へ移し、まとめの文書をマージ先の中身にする（#6835）。

    `refs` はマージの前の分岐点・作業ブランチの先頭・マージ先。マージを済ませていれば（`committed`）、移した変更をコミットする。
    移せなかった変更の説明を返す。"""
    since, ours, theirs = refs
    try:
        docs, left = assembled.carry_merge(job.tree, candidates, since, ours, theirs)
    except dpd.PartsError as exc:
        raise Failed(f"まとめの文書への変更を断片へ移せない: {exc}") from exc
    if docs:
        job.say(f"まとめの文書への直の変更を AI を呼ばずに断片へ移した: {', '.join(docs)}")
    if docs and committed and git.attempt("diff", "--cached", "--quiet").returncode != 0:
        git.run("commit", "-m", "まとめの文書への直の変更を断片へ移す")
    return left


def _left_note(left: list[str]) -> str:
    rows = "\n".join(f"- {why}" for why in left)
    return f"まとめの文書（版上げの PR だけが組み立てて入れる文書）への次の変更を、断片へ移せなかった。断片（用語集は元データ）へ書き、まとめの文書は直さない:\n{rows}"


def _deploy_rows(job: Job) -> list[Mapping[str, Any]]:
    """この Issue のマージの後に結果を待つ本番の届け先。宛て先が本番ブランチでなければ空（本番へは版上げの PR が届ける）。"""
    strategy = destination.base_strategy(job)
    if strategy is None or job.data["base"] != strategy.production:
        return []
    return deploys.awaited(strategy, bumped=False)


def deploy(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """本番ブランチへマージした後、設定のデプロイの結果を待つ。通らなければ Issue を閉じずに止まり、もう一度実行すると待ちから続ける。"""
    git, remote = Git(job.main), job.data["remote"]
    with _SHARED:
        git.fetch_branch_or_raise(remote, job.data["base"])  # この Issue が変えた設定も読む
    rows = _deploy_rows(job)
    if not rows:
        job.skip()
        return
    hub = job.outside.pull_reader()
    left = deploys.undelivered(hub, git, remote, hub.pull(job.data["pr"]), rows)
    if left:
        raise Failed(f"#{job.data['pr']} は {job.data['base']} へマージしたが、デプロイを確かめられない: {' / '.join(left)}")


def wrap_up(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """Issue を閉じて片付ける。満たせなかった受け入れ条件があれば、Issue は閉じずに残す（結果は `partial`）。

    作業場所を消す前に、検査がそこで立てた compose の環境（コンテナ・ネットワーク・ボリューム・イメージ）を消す（#5859）。
    途中で止まった Issue の環境は、再開に使うので消さない。

    残りが確かめだけ（コードの作業が無い）なら、残りを本文の `## 着手の条件` に書いて条件待ちのラベルを付け、`ndf supervisor` が
    条件の揃った周で流す（#6154）。書けなくても片付けは続ける（`ndf supervisor` は確かめ待ちとして残す）。
    コードの作業が残っても、決まっていない設計の承認があれば、その行だけを書いて条件待ちにする。作りの残りは受け入れ条件に残し、
    承認の後に流す（#6551）。設計の PR へのリンクの無い設計の承認の行は、この PR の URL で埋める。
    設計の承認を求める PR なら、条件待ちにする前に、承認の後の残りを本文に書く（`design_only`。#7400）。
    Issue への書き込みは、接続できずに届かなければ工程の失敗にし、接続が戻った後に届いていないものだけを行う（`after_merge`。#7801）。"""
    after_merge.drop_decided(job, lambda: _pull_text(job))
    done = criteria_marks.tested_criteria(material.answered_criteria(job.data))
    if done:  # PR の本文で確かめたと書いた受け入れ条件の行にチェックを付ける。付けられなくても片付けは続ける（#6457）
        after_merge.deliver(job, "確かめた受け入れ条件の行にチェックを付ける", lambda: job.outside.check_criteria(job.number, done))
    after = job.data.get(design_only.KEY)
    if after:
        # 書けなければ、承認の後は実装から流す
        after_merge.deliver(
            job, "設計の承認の後の残りを本文に書く", lambda: job.outside.note_in_issue(job.number, design_only.HEADING, after)
        )
    if job.data.get("unmet"):
        job.say(f"満たしていない受け入れ条件が {len(job.data['unmet'])} 件あるので Issue を閉じない")
        unmet = start_conditions.with_design_pr(job.data["unmet"], pull_url(job.outside.repo, job.data["pr"]))
        if not leftover.code_left(job.data):
            after_merge.wait_on(job, unmet)
        else:
            _wait_on_design(job, start_conditions.design_approvals(unmet))
    else:
        note = merged_outside.closing_note(job)
        after_merge.deliver(job, "Issue を閉じる", lambda: job.outside.close_issue(job.number, note), required=True)
    after_merge.unmark_running(job)
    clean_up(job)
    job.data.pop(after_merge.DELIVERED, None)


def clean_up(job: Job, own_tree: bool = True) -> None:
    """検査が立てた compose の環境・作業ブランチ（手元とリモート）を消す。`own_tree` なら作業場所も消す（#5859）。

    作業場所を消す前に compose の環境を消す。`own_tree` が偽（ほかの会話が開いた作業場所）なら作業場所は残す。"""
    for said in job.outside.drop_compose(job.tree):
        job.say(said)
    git, branch = Git(job.main), job.data["branch"]
    with _SHARED:
        if own_tree:
            git.attempt("worktree", "remove", "--force", job.data["worktree"])
        git.attempt("branch", "-D", prior.local_branch(job))  # 残した作業場所が開いているブランチは消えない
        git.attempt("push", job.data["remote"], "--delete", branch)  # GitHub がマージの後に消していれば失敗する


def _wait_on_design(job: Job, designs: list[str]) -> None:
    """コードの作業が残る Issue の、設計の承認の行 `designs` のうち決まっていないものだけを着手の条件に書き、条件待ちにする（#6551）。
    承認の済んだ続きの回に AI が同じ行を残りに書いても、書き直して承認を取り消さない。本文を読めなければ、決まっていないとみなして書く。"""
    if not designs:
        return
    failure = "Issue の本文を読めないので、設計の承認は決まっていないとみなす"
    body = after_merge.read_or_say(job, failure, lambda: job.outside.issue(job.number)["body"])
    if leftover.design_waits(designs, body):
        after_merge.wait_on(job, designs)


ACTIONS: dict[str, Action] = {
    f.__name__: redesign.redesign_first(destination.on_current_base(f))
    for f in (
        prepare,
        write_tests,
        mode_switch.switch,
        approve_merge,
        ai,
        check,
        need_review.need_review,
        criteria_review.review_criteria,
        split.estimate_size,
        split.review_size,
        reviews.review,
        docs,
        guide_review.read_guides,
        doc_checks.check_docs,
        doc_review.review_docs,
        play.preview,
        play.play,
        pr,
        verify,
        merge,
        rerun_ci,
        deploy,
        wrap_up,
    )
}
