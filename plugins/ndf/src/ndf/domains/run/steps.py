"""`ndf run` の工程の実装。定義（`contracts/workflow/run/`）の `run` の名前で `ACTIONS` から選ばれる。

作業場所と Git の操作はここが行い、AI・GitHub・検査のコマンドは `job.outside` を呼ぶ。
作業場所を作る前にディスクの空きを確かめて足りなければ空きを作り（`room.ensure_room`）、作った後は `.venv` を uv のキャッシュと共有する（`uv_share`）。
承認の工程（`approve`）は、記録に回答が無ければ、何を承認するかと読む材料（設計の要約と差分、PR があればその URL、設計のレビューの結果か省いた理由）を持って止まる。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.git import MERGE_HEAD, Git
from ndf.adapters.github_pulls import pull_url
from ndf.core import branch_strategy, json_pointer, places, uv_share
from ndf.domains.run import order, room
from ndf.domains.run.docs import design_chapters, docs
from ndf.domains.run.flow import Action, Job, Rejected, Waiting
from ndf.domains.run.outside import Answer, Behind, Conflict, Failed, Review
from ndf.domains.worktree import deps
from ndf.testing import means
from ndf.testing.scoped import SCOPE_KEY

# 検査とテストの設定の位置
SUITES = "/test/suites"
# 同じリポジトリの取得と worktree の増減は、同時に打つと Git のロックで落ちるので 1 つずつ行う
_SHARED = threading.Lock()


def _tree_of(job: Job) -> Path:
    return Path(job.data["worktree"])


def _config_in(tree: Path) -> dict[str, Any]:
    path = places.file_path("project", tree)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def check_commands(project: Mapping[str, Any]) -> list[str]:
    """手元で流す検査。静的解析は必ず流し、テストの全体は、任せられる CI が無いときだけ流す（`means.decide`）。"""
    lint = [s["command"] for s in json_pointer.value_of(project, SUITES, []) if s.get("kind") == "lint"]
    return [*lint, *(command for _, command in means.decide(project).suites)]


def _base_of(job: Job, git: Git, remote: str) -> str:
    """作業ブランチの分岐元・PR の宛て先・マージの前に作業ブランチへマージするブランチ。ブランチ戦略の設定の `branches.base`、設定が無ければリモートの既定ブランチ。"""
    if branch_strategy.SECTION in _config_in(job.main):
        try:
            return branch_strategy.load(job.main).base
        except branch_strategy.StrategyError as exc:
            raise Failed(f"{branch_strategy.SECTION} の設定が壊れている: {exc}") from exc
    base = git.remote_default_branch(remote)
    if base is None:
        raise Failed(f"{remote} の既定ブランチが分からない")
    return base


def choose_mode(job: Job, step: Mapping[str, Any]) -> str:
    """工程の定義の名前。初期開発のフェーズなら `step` の `initial`、ほかは Issue と変える見込みのファイルから AI が選ぶ。"""
    if branch_strategy.repo_phase(job.main) == "initial":
        job.save(mode_reason="フェーズが初期開発")
        return step["initial"]
    issue = job.outside.issue(job.number)
    prompt = contracts.load_text(f"workflow/run/{step['prompt']}").format(number=job.number, title=issue["title"], body=issue["body"])
    picked = job.outside.pick_mode(prompt, job.main, step, f"workflow/run/{step['schema']}")
    job.save(usd=round(job.data["usd"] + picked.usd, 4), mode_reason=picked.reason, mode_files=picked.files)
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
    done = deps.prepare(tree, if_unprepared=True)
    if done.failed:
        raise Failed(f"依存の用意に失敗した（{done.failed}）: {' / '.join(done.tail)}")


def _ask(job: Job, step: Mapping[str, Any], failure: Optional[str], **extra: str) -> Answer:
    """工程の指示を AI に渡して回答を得て、費用を足す。`extra` は工程の指示だけが使う値。"""
    issue, tree = job.outside.issue(job.number), _tree_of(job)
    project = _config_in(tree)
    scoped = [s[SCOPE_KEY] for s in json_pointer.value_of(project, SUITES, []) if s.get("kind") != "lint" and SCOPE_KEY in s]
    commands = [*check_commands(project), *(f"{c}（{{paths}} は触った所のテスト）" for c in scoped)]
    prompt = contracts.load_text(f"workflow/run/{step['prompt']}").format(
        worktree=tree,
        checks="\n".join(f"- {c}" for c in commands) or "- 決められたものは無い",
        number=job.number,
        title=issue["title"],
        body=issue["body"],
        failure=failure,
        rules=step.get("rules"),  # build と design の工程（設計を直す工程も）だけが持ち、直す工程の指示は使わない
        **extra,
    )
    answer = job.outside.ask(prompt, tree, step["seconds"])
    job.save(usd=round(job.data["usd"] + answer.usd, 4))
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
    chapters = design_chapters(_tree_of(job), job.data["mode_files"])
    answer = _ask(job, step, failure, chapters=chapters, feedback=_feedback(job, failure))
    job.save(design=answer.summary, feedback=None)


def design_review(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """設計を AI に 1 回だけレビューさせ、`must` の重要度の指摘を設計の直し（工程の `repair`）へ渡す。

    直した後はレビューをやり直さない。例外は `recheck` の重要度と観点の指摘が出たときで、直した後に 1 回だけ確かめる。
    結果は記録の `design_review`（回数・最後の回の指摘）に残し、承認の材料に載せる。終えたら直した後や却下の後に戻っても読み直さない。
    """
    if "design_review" not in job.data:
        job.save(design_review={"rounds": 0, "findings": [], "done": False})
    record = job.data["design_review"]
    if record["done"]:
        return
    tree, issue = _tree_of(job), job.outside.issue(job.number)
    Git(tree).run("add", "-A")  # 新しい文書も差分に載せる
    prompt = contracts.load_text(f"workflow/run/{step['prompt']}").format(
        worktree=tree, number=job.number, title=issue["title"], body=issue["body"]
    )
    found = job.outside.review(prompt, tree, step, f"workflow/run/{step['schema']}")
    must = [f for f in found.findings if f["severity"] in step["must"]]
    recheck = step["recheck"]
    again = record["rounds"] == 0 and any(f["severity"] in recheck["severity"] and f["aspect"] in recheck["aspect"] for f in must)
    record = {**record, "rounds": record["rounds"] + 1, "findings": found.findings, "done": not again}
    job.save(usd=round(job.data["usd"] + found.usd, 4), design_review=record)
    if must and record["rounds"] == 1:
        text = "\n".join(_review_line(f) for f in must)
        raise Failed(f"設計のレビューで直すべき指摘が {len(must)} 件ある", f"設計のレビューの指摘（直して、設計の文書へ反映する）:\n{text}")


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
    git = Git(_tree_of(job))
    git.run("add", "-A")  # 新しいファイルも差分に載せる
    return {"summary": data.get("design"), "diff": git.run("diff", "HEAD")}


def check(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    tree = _tree_of(job)
    git = Git(tree)
    marks = [line for line in git.attempt("diff", "--check", "HEAD").stdout.splitlines() if line.endswith("leftover conflict marker")]
    if marks:
        raise Failed("衝突マーカーが残っている", "\n".join(marks))
    git.run("add", "-A")  # 新しいファイルも検査の対象にする
    logs = []
    for command in check_commands(_config_in(tree)):
        out = job.outside.command(command, tree, step["seconds"])
        if out is not None:
            logs.append(f"## {command}\n{out}")
    if logs:
        raise Failed(f"検査が {len(logs)} 件落ちた", "\n\n".join(logs))


def _review_line(f: Mapping[str, Any]) -> str:
    place = f["path"] if f["line"] is None else f"{f['path']}:{f['line']}"
    return f"- [{f['severity']}] {place}（{f['aspect']}）{f['body']}"


def _review_diff(job: Job, step: Mapping[str, Any]) -> Review:
    """マージ先との分岐点からの作業場所の差分を、工程の指示で AI に読ませて指摘を得て、費用を足す。"""
    tree, issue = _tree_of(job), job.outside.issue(job.number)
    git = Git(tree)
    git.run("add", "-A")
    since = git.merge_base(f"{job.data['remote']}/{job.data['base']}", "HEAD")
    prompt = contracts.load_text(f"workflow/run/{step['prompt']}").format(
        worktree=tree, since=since, number=job.number, title=issue["title"], body=issue["body"]
    )
    found = job.outside.review(prompt, tree, step, f"workflow/run/{step['schema']}")
    job.save(usd=round(job.data["usd"] + found.usd, 4))
    return found


def review(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """AI に差分を読ませ、`must` の重要度の指摘を直させる。`rounds` 回目にも残れば、初期開発なら PR に残して進み、ほかは止まる。

    レビューを終えたら（指摘が無い・上限に当たった）記録の `review_done` を立て、直した後や CI の直しから戻っても読み直さない。
    止まった後に再実行すると、指摘を PR に残して進む。
    """
    if job.data.get("review_done"):
        return
    found = _review_diff(job, step)
    rounds = job.data["reviews"] + 1
    must = [f for f in found.findings if f["severity"] in step["must"]]
    job.save(reviews=rounds, review_findings=found.findings)
    text = "\n".join(_review_line(f) for f in must)
    if must and rounds < step["rounds"]:
        job.save(review_fixes=job.data["review_fixes"] + 1)
        raise Failed(f"レビューで直すべき指摘が {len(must)} 件ある", f"レビューの指摘（直した後の検査から進め直す）:\n{text}")
    job.save(review_done=True)
    if not must:
        return
    if branch_strategy.repo_phase(job.main) == "initial":
        job.say(f"{rounds} 回レビューしても直すべき指摘が {len(must)} 件残った → PR に残して進む")
        return
    raise Failed(f"{rounds} 回レビューしても直すべき指摘が {len(must)} 件残った。直すか、もう一度実行して PR に残して進める:\n{text}")


def _review_note(data: Mapping[str, Any]) -> str:
    if not data["reviews"]:
        return ""
    head = f"Review: {data['reviews']} 回（指摘を直した {data['review_fixes']} 回）"
    left = data["review_findings"]
    lines = "\n".join(_review_line(f) for f in left)
    return f"{head}。残した指摘:\n{lines}\n\n" if left else f"{head}。残した指摘は無い\n\n"


def pr(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    git, data = Git(_tree_of(job)), job.data
    git.run("add", "-A")
    if git.run("status", "--porcelain") or git.has_ref(MERGE_HEAD):
        git.run("commit", "-m", f"{data['commit']}\n\nRefs #{job.number}")
    if git.run("rev-list", "--count", f"{data['remote']}/{data['base']}..HEAD").strip() == "0":
        raise Failed("AI が何も変えなかった")
    git.run("push", data["remote"], data["branch"])
    if "pr" not in data:
        note = f"Docs: {data['docs']}\n\n" if data.get("docs_asked") else ""
        mode = f"Mode: {data['mode']}（{data['mode_reason']}）\n\n" if "mode" in data else ""
        body = f"{data['summary']}\n\n{mode}{_review_note(data)}{note}{_close_line(job)}\n"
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
    targets = branch_strategy.load(job.main).verify_branches
    done: dict[str, dict[str, Any]] = job.data.setdefault("verify", {})
    for target in targets:
        name = target["branch"]
        row = done.setdefault(name, {})
        if "pr" not in row:
            row.update(_pick_onto(job, name))
            row["pr"] = job.outside.create_pr(row["branch"], name, f"{job.data['title']}（{name}）", _verify_body(job, name))
            job.save(verify=done)
            job.say(f"{name} へ PR #{row['pr']} を出した")
        if not row.get("merged"):
            try:
                job.outside.merge(row["pr"], row["head"], job.outside.required_checks(name), step["seconds"], step["interval"])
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
    head = Git(_tree_of(job)).rev_parse("HEAD")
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
    tree = _tree_of(job)
    while True:
        files = order.pr_files(job)
        if job.data["conflicts"] >= order.HOLD_AFTER:
            order.claim_turn(job, files)
        order.wait_turn(job, files, step["seconds"], step["interval"])
        try:
            head = Git(tree).run("rev-parse", "HEAD").strip()
            job.outside.merge(job.data["pr"], head, means.decide(_config_in(tree)).required, step["seconds"], step["interval"])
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
    """Issue を閉じて片付ける。満たせなかった受け入れ条件があれば、Issue は閉じずに残す（結果は `partial`）。"""
    if job.data.get("unmet"):
        job.say(f"満たしていない受け入れ条件が {len(job.data['unmet'])} 件あるので Issue を閉じない")
    else:
        job.outside.close_issue(job.number)
    git, branch = Git(job.main), job.data["branch"]
    with _SHARED:
        git.attempt("worktree", "remove", "--force", job.data["worktree"])
        git.attempt("branch", "-D", branch)
        git.attempt("push", job.data["remote"], "--delete", branch)  # GitHub がマージの後に消していれば失敗する


ACTIONS: dict[str, Action] = {
    f.__name__: f for f in (prepare, design, design_review, approve, ai, check, review, docs, pr, verify, merge, wrap_up)
}
