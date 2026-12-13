"""`ndf run` の工程の実装。定義（`contracts/workflow/run/`）の `run` の名前で `ACTIONS` から選ばれる。

作業場所と Git の操作はここが行い、AI・GitHub・検査のコマンドは `job.outside` を呼ぶ。
作業場所を作る前にディスクの空きを確かめて足りなければ空きを作り（`room.ensure_room`）、作った後は `.venv` を uv のキャッシュと共有する（`uv_share`）。
作業場所で打つコマンド（依存の用意・検査）と AI には、リポジトリごとに違う `COMPOSE_PROJECT_NAME` を渡す（`compose`。#5862）。
承認の工程（`approve`）は、記録に回答が無ければ、何を承認するかと読む材料（設計の要約と差分、PR があればその URL、設計のレビューの結果か省いた理由）を持って止まる。
本番へのマージの承認（`approve_merge`。運用中のフェーズで本番ブランチへマージするときだけ）は、承認した先頭を記録の `merge_approved_head` に残し、
マージ（`merge`）はその先頭でだけマージする。先頭が進んでいれば `Unapproved` で承認へ戻る（#5851）。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import MERGE_HEAD, Git
from ndf.adapters.github_pulls import pull_url
from ndf.core import branch_strategy, json_pointer, places, uv_share
from ndf.domains.run import compose, gate, order, reviews, room
from ndf.domains.run.docs import design_chapters, docs
from ndf.domains.run.flow import Action, Job, Rejected, Unapproved, Waiting, definition_file
from ndf.domains.run.outside import Answer, Behind, Conflict, Failed
from ndf.domains.worktree import deps
from ndf.testing import means
from ndf.testing.scoped import SCOPE_KEY

# 検査とテストの設定の位置
SUITES = "/test/suites"
# 同じリポジトリの取得と worktree の増減は、同時に打つと Git のロックで落ちるので 1 つずつ行う
_SHARED = threading.Lock()


def _config_in(tree: Path) -> dict[str, Any]:
    path = places.file_path("project", tree)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def check_commands(project: Mapping[str, Any]) -> list[str]:
    """手元で流す検査。静的解析は必ず流し、テストの全体は、任せられる CI が無いときだけ流す（`means.decide`）。"""
    lint = [s["command"] for s in json_pointer.value_of(project, SUITES, []) if s.get("kind") == "lint"]
    return [*lint, *(command for _, command in means.decide(project).suites)]


def _declared_strategy(job: Job) -> Optional[branch_strategy.Strategy]:
    """メインディレクトリのブランチ戦略の設定。セクションが無ければ None、壊れていれば `Failed`。"""
    if branch_strategy.SECTION not in _config_in(job.main):
        return None
    try:
        return branch_strategy.load(job.main)
    except branch_strategy.StrategyError as exc:
        raise Failed(f"{branch_strategy.SECTION} の設定が壊れている: {exc}") from exc


def _declared_commit(job: Job) -> Optional[str]:
    """PR をマージする方式。ブランチ戦略の設定の `merge.commit`、設定が無ければ None（基底のブランチで許された方式から選ぶ）。"""
    strategy = _declared_strategy(job)
    return strategy.merge_commit if strategy is not None else None


def _base_of(job: Job, git: Git, remote: str) -> str:
    """作業ブランチの分岐元・PR の宛て先・マージの前に作業ブランチへマージするブランチ。ブランチ戦略の設定の `branches.base`、設定が無ければリモートの既定ブランチ。"""
    strategy = _declared_strategy(job)
    if strategy is not None:
        return strategy.base
    base = git.remote_default_branch(remote)
    if base is None:
        raise Failed(f"{remote} の既定ブランチが分からない")
    return base


def choose_mode(job: Job, step: Mapping[str, Any]) -> str:
    """工程の定義の名前。初期開発のフェーズなら `step` の `initial`、ほかは Issue と変える見込みのファイルから AI が選ぶ。"""
    if branch_strategy.repo_phase(job.main) == "initial":
        job.save(mode_reason="フェーズが初期開発")
        return step["initial"]
    picked = job.outside.pick_mode(job.prompt(step), job.main, step, definition_file(step["schema"]))
    job.charge(picked.usd, mode_reason=picked.reason, mode_files=picked.files)
    job.say(f"モード {picked.mode}: {picked.reason}")
    return picked.mode


def prepare(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    git, branch = Git(job.main), f"run/{job.number}"
    remote = git.remote()
    tree = places.resolve("worktrees", job.main) / branch
    with _SHARED:
        base = _base_of(job, git, remote)
        git.fetch_branch_or_raise(remote, base)
        created = not tree.exists()
        if created:
            for note in room.ensure_room(job, [tree.parent, job.path.parent]):
                job.say(note)
            git.run("worktree", "add", "--no-track", "-B", branch, str(tree), f"{remote}/{base}")
    job.save(remote=remote, branch=branch, base=base, worktree=str(tree))
    if created:
        shared = uv_share.sync_venv(tree)
        if shared.warning() is not None:
            job.say(str(shared.warning()))
    done = deps.prepare(tree, if_unprepared=True, env=_compose_env(job))
    if done.failed:
        raise Failed(f"依存の用意に失敗した（{done.failed}）: {' / '.join(done.tail)}")


def _compose_env(job: Job) -> dict[str, str]:
    """作業場所で打つコマンドと AI へ重ねる環境（`compose.env`）。"""
    return compose.env(job.tree, job.outside.repo, job.number)


def _ask(job: Job, step: Mapping[str, Any], failure: Optional[str], **extra: str) -> Answer:
    """工程の指示を AI に渡して回答を得て、費用を足す。`extra` は工程の指示だけが使う値。"""
    tree = job.tree
    project = _config_in(tree)
    scoped = [s[SCOPE_KEY] for s in json_pointer.value_of(project, SUITES, []) if s.get("kind") != "lint" and SCOPE_KEY in s]
    commands = [*check_commands(project), *(f"{c}（{{paths}} は触った所のテスト）" for c in scoped)]
    prompt = job.prompt(
        step,
        worktree=tree,
        checks="\n".join(f"- {c}" for c in commands) or "- 決められたものは無い",
        failure=failure,
        rules=step.get("rules"),  # build と design の工程（設計を直す工程も）だけが持ち、直す工程の指示は使わない
        **extra,
    )
    answer = job.outside.ask(prompt, tree, step["seconds"], env=_compose_env(job))
    job.charge(answer.usd)
    return answer


def _feedback(job: Job, failure: Optional[str]) -> str:
    """設計の指示へ渡す、却下の理由と設計のレビューの指摘（設計を直す工程の失敗の記録）。"""
    rejected = f"前の設計は却下された。理由: {job.data['feedback']}" if job.data.get("feedback") else None
    return "\n\n".join(text for text in (rejected, failure) if text)


def ai(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    answer = _ask(job, step, failure)
    job.save(commit=answer.title)
    if "title" not in job.data:
        job.save(title=answer.title, summary=answer.summary, unmet=list(answer.unmet))


def design(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """コードの前に文書の一式の書き直す章を AI に直させ、要約を承認の材料に残す。PR の題と本文には使わない（実装の回答から作る）。

    書き直す章は、モードを決めたときの変える見込みのファイル（記録の `mode_files`）から決める。却下の理由と、設計のレビューの指摘（`failure`）を渡す。"""
    chapters = design_chapters(job.tree, job.data["mode_files"])
    answer = _ask(job, step, failure, chapters=chapters, feedback=_feedback(job, failure))
    job.save(design=answer.summary, feedback=None)


def approve(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """回答が無ければ、何を承認するか（工程の `what`）と読む材料を持って止まる。却下なら理由を持って `Rejected`。"""
    given = job.data.get("answer")
    if given is None or given["step"] != step["id"]:
        raise Waiting({"what": step["what"], **_approval_material(job), **_design_review_note(job, step)})
    job.save(answer=None)
    if not given["approved"]:
        raise Rejected(given["reason"] or "理由なし")


def _design_review_note(job: Job, step: Mapping[str, Any]) -> dict[str, Any]:
    """設計のレビューの結果。レビューした設計はその記録、省いた設計は省いた理由（工程の `no_design_review` とモードを選んだ理由）。"""
    if "design_review" in job.data:
        record = job.data["design_review"]
        return {"design_review": {"rounds": record["rounds"], "findings": record["findings"]}}
    if "no_design_review" in step:
        reason = f"{step['no_design_review']}（モード {job.data.get('mode')}: {job.data.get('mode_reason')}）"
        return {"design_review": {"skipped": reason}}
    return {}


def _approval_material(job: Job) -> dict[str, Any]:
    """承認で読む材料。PR があればその URL、無ければ設計の要約と作業場所の差分。"""
    data = job.data
    if "pr" in data:
        return {"pr": pull_url(job.outside.repo, data["pr"])}
    git = Git(job.tree)
    git.run("add", "-A")  # 新しいファイルも差分に載せる
    return {"summary": data.get("design"), "diff": git.run("diff", "HEAD")}


def approve_merge(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """運用中のフェーズで本番ブランチへマージする前に、承認を待つ。承認した先頭（記録の `merge_approved_head`）がそのままなら、もう一度は求めない。

    回答の後に作業ブランチの先頭が、止まったときに見せた先頭（記録の `approval.head`）から進んでいれば、承認にせず、もう一度承認を求める。"""
    if not gate.guarded(job.main) or job.data["base"] != _production_of(job):
        return
    head = Git(job.tree).rev_parse("HEAD")
    if job.data.get("merge_approved_head") == head:
        return
    targets = _verify_targets(job)
    given = job.data.get("answer")
    if given is None or given["step"] != step["id"]:
        raise Waiting(gate.merge_material(job.data, job.outside.repo, step["what"], head, targets))
    job.save(answer=None)
    if not given["approved"]:
        raise Rejected(given["reason"] or "理由なし")
    shown = job.data["approval"]["head"]
    if shown != head:
        job.save(reask=f"承認した {shown[:12]} の後に作業ブランチへコミットが足された（今の先頭は {head[:12]}）")
        raise Waiting(gate.merge_material(job.data, job.outside.repo, step["what"], head, targets))
    job.save(merge_approved_head=head, reask=None)


def _production_of(job: Job) -> str:
    """本番ブランチ。ブランチ戦略の設定が無ければ、開発のブランチ（リモートの既定ブランチ）がそのまま本番へ届く。"""
    if branch_strategy.SECTION not in _config_in(job.main):
        return str(job.data["base"])
    return branch_strategy.load(job.main).production


def _verify_targets(job: Job) -> list[str]:
    """設定の検証ブランチの名前。ブランチ戦略の設定が無ければ空。"""
    if branch_strategy.SECTION not in _config_in(job.main):
        return []
    return [t["branch"] for t in branch_strategy.load(job.main).verify_branches]


def _hold_to_approved(job: Job, head: str) -> None:
    """承認した先頭と違う先頭はマージしない。承認を消して `Unapproved` で承認の工程へ戻る。"""
    approved = job.data.get("merge_approved_head")
    if approved is not None and approved != head:
        job.save(merge_approved_head=None, reask=f"承認した {approved[:12]} の後に作業ブランチの先頭が {head[:12]} に進んだ")
        raise Unapproved(job.data["reask"])


def check(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    tree = job.tree
    git = Git(tree)
    marks = [line for line in git.attempt("diff", "--check", "HEAD").stdout.splitlines() if line.endswith("leftover conflict marker")]
    if marks:
        raise Failed("衝突マーカーが残っている", "\n".join(marks))
    git.run("add", "-A")  # 新しいファイルも検査の対象にする
    logs = []
    for command in check_commands(_config_in(tree)):
        out = job.outside.command(command, tree, step["seconds"], env=_compose_env(job))
        if out is not None:
            logs.append(f"## {command}\n{out}")
    if logs:
        raise Failed(f"検査が {len(logs)} 件落ちた", "\n\n".join(logs))


def pr(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    git, data = Git(job.tree), job.data
    git.run("add", "-A")
    if git.run("status", "--porcelain") or git.has_ref(MERGE_HEAD):
        git.run("commit", "-m", f"{data['commit']}\n\nRefs #{job.number}")
    if git.run("rev-list", "--count", f"{data['remote']}/{data['base']}..HEAD").strip() == "0":
        raise Failed("AI が何も変えなかった")
    git.run("push", data["remote"], data["branch"])
    if "pr" not in data:
        note = f"Docs: {data['docs']}\n\n" if data.get("docs_asked") else ""
        mode = f"Mode: {data['mode']}（{data['mode_reason']}）\n\n" if "mode" in data else ""
        body = f"{data['summary']}\n\n{mode}{reviews.review_note(data)}{note}{_close_line(job)}\n"
        job.save(pr=job.outside.create_pr(data["branch"], data["base"], data["title"], body))
        job.say(f"PR #{data['pr']} を出した")


def _close_line(job: Job) -> str:
    """PR の本文の Issue への参照。満たせなかった受け入れ条件があれば、マージで閉じないように `Refs` にして残りを並べる。"""
    unmet = job.data.get("unmet")
    if not unmet:
        return f"Closes #{job.number}"
    lines = "\n".join(f"- {u}" for u in unmet)
    return f"満たしていない受け入れ条件（Issue は開いたまま残す）:\n{lines}\n\nRefs #{job.number}"


def verify(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """ブランチ戦略の設定の検証ブランチ（`branches.verify`）ごとに、作業ブランチのコミットを cherry-pick した PR を出してマージし、デプロイを待つ。

    進みは記録の `verify`（検証ブランチ → `pr`・`merged`・`deploy`）に残し、もう一度実行すると終わった所を飛ばす。設定が無ければ何もしない。"""
    if branch_strategy.SECTION not in _config_in(job.main):
        return
    strategy = branch_strategy.load(job.main)
    done: dict[str, dict[str, Any]] = job.data.setdefault("verify", {})
    for target in strategy.verify_branches:
        name = target["branch"]
        row = done.setdefault(name, {})
        if "pr" not in row:
            row.update(_pick_onto(job, name))
            row["pr"] = job.outside.create_pr(row["branch"], name, f"{job.data['title']}（{name}）", _verify_body(job, name))
            job.save(verify=done)
            job.say(f"{name} へ PR #{row['pr']} を出した")
        if not row.get("merged"):
            try:
                checks = job.outside.required_checks(name)
                job.outside.merge(row["pr"], row["head"], checks, step["seconds"], step["interval"], strategy.merge_commit)
            except Behind as behind:
                raise Failed(f"{name} への PR #{row['pr']} が検証ブランチと衝突しているか遅れている（{behind}）") from behind
            row["merged"] = True
            job.save(verify=done)
            with _SHARED:
                Git(job.main).attempt("push", job.data["remote"], "--delete", row["branch"])  # GitHub がマージの後に消していれば失敗する
        if "deploy" not in row:
            workflow = target.get("deploy")
            row["deploy"] = job.outside.await_deploy(workflow, name, row["pr"], step["seconds"], step["interval"]) if workflow else None
            job.save(verify=done)
            job.say(f"{name} のデプロイ: {row['deploy'] or 'workflow の設定が無いので待たない'}")


def _pick_onto(job: Job, target: str) -> dict[str, str]:
    """作業ブランチのコミット（マージを除く）を `target` の上へ移した短命ブランチを push し、ブランチ名と先頭を返す。

    移すのは `rebase --onto`（`<base>..HEAD` の cherry-pick と同じ）。作業ブランチへ検証ブランチをマージしない（起点を汚さないため）。
    衝突したら取り消して止まる。"""
    data = job.data
    remote, short = data["remote"], f"{data['branch']}-for-{target.replace('/', '-')}"
    head = Git(job.tree).rev_parse("HEAD")
    place, git = places.resolve("worktrees", job.main) / short, Git(job.main)
    with _SHARED:
        git.fetch_branch_or_raise(remote, target)
        git.attempt("worktree", "remove", "--force", str(place))  # 前の実行が途中で落ちて残したもの
        git.run("worktree", "add", "--no-track", "-B", short, str(place), head)
    try:
        work = Git(place)
        moved = work.attempt("rebase", "--onto", f"{remote}/{target}", f"{remote}/{data['base']}")
        if moved.returncode != 0:
            work.attempt("rebase", "--abort")
            raise Failed(f"{target} の上へ作業ブランチのコミットを移すと衝突した: {(moved.stdout + moved.stderr).strip()[-2000:]}")
        work.run("push", "--force", remote, short)
        return {"branch": short, "head": work.rev_parse("HEAD")}
    finally:
        with _SHARED:
            git.attempt("worktree", "remove", "--force", str(place))
            git.attempt("branch", "-D", short)


def _verify_body(job: Job, target: str) -> str:
    return (
        f"{job.data['summary']}\n\n{job.data['branch']}（PR #{job.data['pr']}）のコミットを {target} の上へ移した。\n\nRefs #{job.number}\n"
    )


def merge(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """CI を待ってマージする。マージの前に、変えたファイルの重なる押さえ（`order`）があれば待つ。

    衝突を `order.HOLD_AFTER` 回解いた PR は、マージされるまで順番を押さえる（解く間も押さえ続ける）。"""
    tree = job.tree
    while True:
        files = order.pr_files(job)
        if job.data["conflicts"] >= order.HOLD_AFTER:
            order.claim_turn(job, files)
        order.wait_turn(job, files, step["seconds"], step["interval"])
        try:
            head = Git(tree).run("rev-parse", "HEAD").strip()
            _hold_to_approved(job, head)  # 承認した先頭を expect_head にしてマージする
            checks = means.decide(_config_in(tree)).required
            job.outside.merge(job.data["pr"], head, checks, step["seconds"], step["interval"], _declared_commit(job))
            break
        except Behind as behind:
            job.say(f"{behind} → マージ先を作業場所へマージする")
            _take_base_or_claim(job, Git(tree), files)
    if job.data.get("hold"):
        order.drop_turn(job)


def _take_base_or_claim(job: Job, git: Git, files: list[str]) -> None:
    """マージ先を作業場所へマージする。衝突して、これから解く衝突で押さえる回数に届くなら、解く前に順番を押さえる。"""
    try:
        _take_base(job, git)
    except Conflict:
        if job.data["conflicts"] + 1 >= order.HOLD_AFTER:
            order.claim_turn(job, files)
        raise


def _take_base(job: Job, git: Git) -> None:
    """マージ先を作業場所へマージして push する。衝突したら、マーカーを残したまま `Conflict`。"""
    remote, base = job.data["remote"], job.data["base"]
    with _SHARED:
        git.fetch_branch_or_raise(remote, base)
    merged = git.attempt("merge", "-m", f"{base} をマージする", f"{remote}/{base}")
    if merged.returncode != 0:
        files = git.run("status", "--short")
        raise Conflict(f"{base} と衝突した", f"{base} をマージすると衝突した。マーカーが作業場所に残っている\n{files}\n{merged.stdout}")
    git.run("push", remote, job.data["branch"])


def wrap_up(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """Issue を閉じて片付ける。満たせなかった受け入れ条件があれば、Issue は閉じずに残す（結果は `partial`）。

    作業場所を消す前に、検査がそこで立てた compose の環境（コンテナ・ネットワーク・ボリューム・イメージ）を消す（#5859）。
    途中で止まった Issue の環境は、再開に使うので消さない。"""
    if job.data.get("unmet"):
        job.say(f"満たしていない受け入れ条件が {len(job.data['unmet'])} 件あるので Issue を閉じない")
    else:
        job.outside.close_issue(job.number)
    for said in job.outside.drop_compose(job.tree):
        job.say(said)
    git, branch = Git(job.main), job.data["branch"]
    with _SHARED:
        git.attempt("worktree", "remove", "--force", job.data["worktree"])
        git.attempt("branch", "-D", branch)
        git.attempt("push", job.data["remote"], "--delete", branch)  # GitHub がマージの後に消していれば失敗する


ACTIONS: dict[str, Action] = {
    f.__name__: f
    for f in (prepare, design, reviews.design_review, approve, approve_merge, ai, check, reviews.review, docs, pr, verify, merge, wrap_up)
}
