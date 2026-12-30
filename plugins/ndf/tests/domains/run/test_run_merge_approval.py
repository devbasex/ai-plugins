"""`ndf run` の本番へのマージの承認（#5851）: 運用中のフェーズでだけ止まり、承認した先頭でだけマージする。"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Optional

import pytest
from strategy_fixture import section

from ndf.domains.run import flow, gate, steps
from ndf.domains.run.outside import Answer, Behind, Failed

from .conftest import git
from .test_run import Fake, _with_phase, approved_at, run_with_mode
from .test_run_verify import VerifyFake, _with_verify, drive_standard

OURS = Path(__file__).resolve().parents[5] / ".ndf/project.json"  # このリポジトリの設定
LIGHT = {"title": "文言を直す", "body": "画面の文言だけを変える"}


def _light(main: Path, phase: str) -> Fake:
    _with_phase(main, phase)
    outside = Fake(main)
    outside.issue_text = LIGHT
    return outside


def _head(data: dict) -> str:
    return git(Path(data["worktree"]), "rev-parse", "HEAD").strip()


def test_運用中は本番へのマージの前に承認で止まり_承認の後にだけ承認した先頭でマージする(repo: Path) -> None:
    outside = _light(repo, "production")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert "merge" not in outside.calls
    approval = data["approval"]
    assert (approval["what"], approval["pulls"], approval["head"]) == (
        "『題』: 本番へのマージ",
        ["https://github.com/o/r/pull/70"],
        _head(data),
    )
    assert approval["into"] == "承認すると main へマージし、本番へ反映され得る"
    route = approval["route"]  # 停止理由の設定と、替えたときの違い（#7649）
    assert (route["waits_for"], route["cause"]["key"], route["cause"]["value"]) == ("gate", "project.phase", "production")
    assert [(c["key"], c["value"]) for c in route["changes"]] == [("project.phase", "initial")]
    # 無い材料は「無し」でなく名前で書く
    assert any("検証ブランチ（branches.verify）の設定が無い" in r for r in approval["risks"])
    again = Fake(repo)
    assert run_with_mode(repo, again)["step"] == "approve_merge" and again.calls == []  # 回答が無ければ止まり続ける
    data = approved_at(repo, again, "approve_merge")
    assert (data["status"], again.calls, again.heads) == ("done", ["merge", "close"], [approval["head"]])
    assert data["merge_approved_head"] == approval["head"]


def test_承認の後に作業ブランチへコミットが足されるとマージせずに止まり_もう一度承認を求める(repo: Path) -> None:
    outside = _light(repo, "early")
    data = run_with_mode(repo, outside)
    shown = data["approval"]["head"]
    tree = Path(data["worktree"])
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    (tree / "b.txt").write_text("承認の外\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-m", "承認の外のコミット")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert "merge" not in outside.calls
    assert data["approval"]["head"] != shown and "承認した" in data["approval"]["reask"]
    assert "+承認の外" in data["approval"]["reask"]  # 承認した差分から変わった所だけを見せる（#6350）
    data = approved_at(repo, outside, "approve_merge")  # 新しい先頭を承認すれば、その先頭でマージする
    assert (data["status"], outside.heads) == ("done", [data["merge_approved_head"]])


def test_承認を待つ間に別の場所から_PR_へ足されても_回答なしの走り直しは新しい先頭の材料で質問し_マージしない(
    repo: Path, tmp_path: Path
) -> None:
    """作業場所は PR の先頭より古い。早送りしないと、古い先頭の材料のまま問い続ける（#6590）。"""
    outside = _light(repo, "early")
    data = run_with_mode(repo, outside)
    shown, other = data["approval"]["head"], tmp_path / "other"
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))
    git(other, "switch", data["branch"])
    (other / "b.txt").write_text("足した\n")
    git(other, "add", "-A")
    git(other, "commit", "-m", "PR へ足す")
    git(other, "push")
    moved = git(other, "rev-parse", "HEAD").strip()
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["approval"]["head"]) == ("waiting", "approve_merge", moved)
    assert moved != shown and data["approvals"] == [] and "merge" not in outside.calls
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], outside.heads) == ("done", [moved])


def _push_base(tmp_path: Path, name: str, text: str) -> None:
    """承認を待つ間に、マージ先が進む。"""
    other = tmp_path / "other"
    if not other.exists():
        git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))
    (other / name).write_text(text)
    git(other, "add", "-A")
    git(other, "commit", "-m", "別の変更")
    git(other, "push")


def test_マージ先をマージして先頭が進んでも_変えた中身が同じなら承認を引き継いでマージする(repo: Path, tmp_path: Path) -> None:
    outside = _light(repo, "early")
    outside.merge_errors = [Behind("遅れている")]
    shown = run_with_mode(repo, outside)["approval"]["head"]
    _push_base(tmp_path, "c.txt", "別の変更\n")
    data = approved_at(repo, outside, "approve_merge")
    assert data["status"] == "done" and len(data["approvals"]) == 1  # 聞き直さない（#6350）
    assert outside.calls.count("merge") == 2 and outside.heads[-1] == data["merge_approved_head"] != shown


def test_マージ先との衝突を解いた後も_変えた行が同じなら承認を引き継ぎ_違えば違う所だけを見せて聞き直す(repo: Path, tmp_path: Path) -> None:
    """承認の後にマージ先と衝突し、解いたコミットを足した。比べるのは承認した差分と今の差分の、足した・消した行（#6350）。"""
    (repo / "a.txt").write_text("0\n1\n")
    git(repo, "commit", "-am", "2 行にする")
    git(repo, "push")
    git(repo, "switch", "-c", "work")
    (repo / "a.txt").write_text("0\n承認した行\n")
    git(repo, "commit", "-am", "承認する変更")
    approved = git(repo, "rev-parse", "HEAD").strip()
    _push_base(tmp_path, "a.txt", "マージ先の行\n1\n")  # 隣の行を変え、マージで衝突させる
    git(repo, "fetch")
    assert subprocess.run(["git", "merge", "origin/main"], cwd=repo, capture_output=True).returncode != 0
    (repo / "a.txt").write_text("マージ先の行\n承認した行\n")
    git(repo, "commit", "-am", "衝突を解く")
    job = flow.Job.open(7, repo / ".ndf/run", repo, Fake(repo))
    job.data.update(worktree=str(repo), remote="origin", base="main", merge_approved_head=approved)
    head = git(repo, "rev-parse", "HEAD").strip()
    gate.hold_to_approved(job, head)
    assert job.data["merge_approved_head"] == head
    (repo / "a.txt").write_text("マージ先の行\n解くときに変えた行\n")
    git(repo, "commit", "-am", "承認の後に中身を変える")
    moved = git(repo, "rev-parse", "HEAD").strip()
    with pytest.raises(flow.Unapproved):
        gate.hold_to_approved(job, moved)
    assert job.data["merge_approved_head"] is None
    assert "-+承認した行" in job.data["reask"] and "++解くときに変えた行" in job.data["reask"]  # 先頭の記号は承認した差分か今の差分か
    assert "マージ先の行" not in job.data["reask"]  # 同じ所は見せない


CI_LOG = "## test: failure\nCI で落ちたテストのログ"


class FallenCi(Fake):
    """必須の CI の検査が、決めた先頭で落ちている GitHub。`fallen` は落ちたと読ませる残りの回数。"""

    __test__ = False

    def __init__(self, main: Path):
        super().__init__(main)
        self.issue_text = LIGHT
        self.fallen = 0

    def fallen_log(self, head: str, checks: Sequence[str]) -> Optional[str]:
        self.fallen -= 1
        return CI_LOG if self.fallen >= 0 else None


def _ci_refused() -> Failed:
    return Failed("#70 の CI が 1 件落ちた", CI_LOG)


@pytest.mark.parametrize("phase", ["initial", "production"])
def test_必須の_CI_の検査が落ちている_PR_では_承認を求めずに直し_直した先頭で承認を求める(repo: Path, phase: str) -> None:
    _with_phase(repo, phase)
    outside = FallenCi(repo)
    outside.required = "ラベル"  # 初期開発（prototype）でも承認を待たせる
    outside.fallen = 1
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge"), data.get("reason")
    assert data["repairs"] == 1 and "CI で落ちたテストのログ" in outside.prompts[-1]  # 直す AI に CI のログを渡した
    assert data["approval"]["head"] == _head(data) and "merge" not in outside.calls


def test_直しても_CI_が落ちたままなら_承認を求めずに上限で止まる(repo: Path) -> None:
    _with_phase(repo, "production")
    outside = FallenCi(repo)
    outside.fallen = 100
    data = run_with_mode(repo, outside)
    assert (data["status"], data["repairs"], "approval" in data) == ("stopped", 3, False)


def test_承認の後にマージが_CI_で断られたら_承認を有効なまま直し_聞き直さずにマージする(repo: Path) -> None:
    outside = _light(repo, "production")
    shown = run_with_mode(repo, outside)["approval"]["head"]
    outside.merge_errors = [_ci_refused(), _ci_refused()]  # 1 回で直らなくても聞き直さない
    data = approved_at(repo, outside, "approve_merge")
    assert data["status"] == "done", data.get("reason")
    assert (len(data["approvals"]), data["repairs"]) == (1, 2)
    assert outside.heads[0] == shown and outside.heads[-1] == data["merge_approved_head"] != shown


def test_承認の後にマージ先に遅れ_前の_CI_も落ちていたら_直した後も聞き直さずにマージする(repo: Path, tmp_path: Path) -> None:
    _with_phase(repo, "production")
    outside = FallenCi(repo)
    run_with_mode(repo, outside)
    _push_base(tmp_path, "c.txt", "別の変更\n")
    outside.merge_errors, outside.fallen = [Behind("遅れている")], 1
    data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], len(data["approvals"]), data["repairs"]) == ("done", 1, 1), data.get("reason")


def test_CI_の失敗を直す途中で止まり_実装からやり直したら_もう一度承認を求める(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """作り直した中身は、人が承認したものと違う。"""
    outside = _light(repo, "production")
    run_with_mode(repo, outside)
    outside.merge_errors = [_ci_refused()]

    def broken(*_args: object) -> Answer:
        raise Failed("AI が止まった")

    with monkeypatch.context() as patched:
        patched.setattr(outside, "ask", broken)
        assert approved_at(repo, outside, "approve_merge")["status"] == "stopped"
    flow.redo_build(flow.Job.open(7, repo / ".ndf/run", repo, outside), "作り直す")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge"), data.get("reason")


def _asks_again(data: dict, shown: str, outside: Fake, part: str) -> None:
    """承認した先頭のほかはマージを送らず、変わった所を見せて聞き直している。"""
    assert (data["status"], data["step"]) == ("waiting", "approve_merge"), data.get("reason")
    assert set(outside.heads) == {shown} and data["approval"]["head"] == _head(data) != shown
    assert part in data["approval"]["reask"]


def test_CI_の失敗を直す間に人が作業ブランチへ_push_したら_承認を引き継がずに聞き直す(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = _light(repo, "production")
    shown = run_with_mode(repo, outside)["approval"]["head"]
    outside.merge_errors = [_ci_refused()]
    fix = outside.ask

    def pushed_meanwhile(*args: object, **kwargs: object) -> Answer:
        other = tmp_path / "person"
        git(tmp_path, "clone", "-q", "-b", "run/7", str(tmp_path / "origin.git"), str(other))
        (other / "b.txt").write_text("人の直し\n")
        git(other, "add", "-A")
        git(other, "commit", "-qm", "人の直し")
        git(other, "push", "-q")
        return fix(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(outside, "ask", pushed_meanwhile)
    _asks_again(approved_at(repo, outside, "approve_merge"), shown, outside, "+人の直し")


@pytest.mark.parametrize("stopped_in", ["ask", "command"])
def test_CI_の失敗を直す途中で止まり_人が作業場所を変えて再開したら_承認を引き継がずに聞き直す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, stopped_in: str
) -> None:
    outside = _light(repo, "production")
    shown = run_with_mode(repo, outside)["approval"]["head"]
    outside.merge_errors = [_ci_refused(), _ci_refused()]

    def broken(*_args: object, **_kwargs: object) -> None:
        raise Failed("止まった")

    with monkeypatch.context() as patched:
        patched.setattr(outside, stopped_in, broken)
        data = approved_at(repo, outside, "approve_merge")
    assert (data["status"], data["step"]) == ("stopped", {"ask": "merge", "command": "check"}[stopped_in])
    (Path(data["worktree"]) / "b.txt").write_text("人の直し\n")
    _asks_again(run_with_mode(repo, outside), shown, outside, "+人の直し")


def test_CI_の再実行で通った後にマージ先と衝突し_解いて中身が変わったら_承認を引き継がずに聞き直す(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = _light(repo, "production")
    shown = run_with_mode(repo, outside)["approval"]["head"]
    outside.merge_errors = [_ci_refused(), Behind("遅れている")]
    _push_base(tmp_path, "a.txt", "マージ先の行\n")
    fix = outside.ask

    def rerun_first(*_args: object, **_kwargs: object) -> Answer:
        monkeypatch.setattr(outside, "ask", fix)
        return Answer("s", "題", flow.Spend(), ci_rerun="504 が返った")

    monkeypatch.setattr(outside, "ask", rerun_first)
    monkeypatch.setattr(outside, "fallen_log", lambda head, checks: None)
    monkeypatch.setitem(steps.ACTIONS, flow.RERUN, lambda job, step, failure: job.save(ci_rerun=None))
    data = approved_at(repo, outside, "approve_merge")
    assert data["conflicts"] == 1
    _asks_again(data, shown, outside, f"++{len(outside.prompts)}")


def test_CI_を再実行する間に人が_PR_へ_push_したら_早送りした先頭へ承認を引き継がずに聞き直す(repo: Path, tmp_path: Path) -> None:
    """早送り（#6590）で入った人のコミットへ、CI の失敗で残した承認を移さない。"""
    outside = _light(repo, "production")
    shown = run_with_mode(repo, outside)["approval"]["head"]
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    job.save(merge_approved_head=shown)
    gate.keep_approval(job, shown)
    assert job.data[flow.KEPT_APPROVAL] == shown
    other = tmp_path / "person"
    git(tmp_path, "clone", "-q", "-b", "run/7", str(tmp_path / "origin.git"), str(other))
    (other / "b.txt").write_text("人の直し\n")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "人の直し")
    git(other, "push", "-q")
    asking = next(s for s in flow.load("light")["steps"] if s["id"] == "approve_merge")
    with pytest.raises(flow.Waiting) as waiting:
        gate.approve_merge(job, asking, None)
    assert waiting.value.approval["head"] == _head(job.data) != shown
    assert "+人の直し" in waiting.value.approval["reask"]


def test_CI_を再実行する間に人がコミットを足したら_承認を引き継がずに聞き直す(repo: Path) -> None:
    """CI の失敗で残した承認は、直しの外で変わった中身へは移さない。"""
    outside = _light(repo, "production")
    run_with_mode(repo, outside)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    tree, approved = job.tree, _head(job.data)
    job.save(merge_approved_head=approved)
    outside.merge_errors = [_ci_refused()]
    merging = next(s for s in flow.load("light")["steps"] if s["id"] == "merge")
    with pytest.raises(Failed):
        gate.land(job, merging, 70, approved, [])
    (tree / "b.txt").write_text("承認の外\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-m", "承認の外のコミット")
    with pytest.raises(flow.Unapproved):
        gate.hold_to_approved(job, _head(job.data))
    asking = next(s for s in flow.load("light")["steps"] if s["id"] == "approve_merge")
    with pytest.raises(flow.Waiting):
        gate.approve_merge(job, asking, None)


@pytest.mark.parametrize("phase", [None, "prod"])
def test_フェーズが無いか選択肢の外なら_運用中と同じく_AI_がモードを選び_承認で止まる(repo: Path, phase: str | None) -> None:
    """運用中の書き忘れと書き間違いを、初期開発と取り違えない（#6012）。"""
    if phase is not None:
        _with_phase(repo, phase)
    outside = Fake(repo)
    outside.issue_text = LIGHT
    data = run_with_mode(repo, outside)
    assert (outside.calls[0], data["mode"]) == ("mode", "light")
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert "merge" not in outside.calls


def test_初期開発のリポジトリでは止まらない(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, flow.load("light"), steps.ACTIONS)
    assert job.data["status"] == "done" and "approval" not in job.data
    assert outside.calls[-2:] == ["merge", "close"]


@pytest.mark.parametrize("explicit", [True, None])
def test_初期開発の_trunk_は_環境に承認の明示の設定があるときだけ_マージの前に止まる(repo: Path, explicit: bool | None) -> None:
    strategy = section("web-trunk")
    production = {"name": "production", "role": "production", "channel": "production"}
    strategy["deploy_environments"] = [production if explicit is None else {**production, "approval": explicit}]
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch_strategy": strategy}))
    _with_phase(repo, "initial")
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert data["mode"] == "prototype"
    if explicit is None:
        assert (data["status"], "approval" in data, "merge" in outside.calls) == ("done", False, True)
        return
    assert (data["status"], data["step"], "merge" in outside.calls) == ("waiting", "approve_merge", False)
    assert approved_at(repo, outside, "approve_merge")["status"] == "done"


@pytest.mark.skipif(not OURS.is_file(), reason="プラグインだけを写した実行にはリポジトリの設定が無い")
def test_7037_このリポジトリの設定では_Issue_の_PR_のマージは承認で止まらない(repo: Path) -> None:
    ours = json.loads(OURS.read_text(encoding="utf-8"))
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch_strategy": ours["branch_strategy"]}))
    _with_phase(repo, ours["phase"])
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert (data["status"], "approval" in data, "merge" in outside.calls) == ("done", False, True), data.get("reason")


def test_本番でない開発のブランチへのマージでは止まらない(repo: Path) -> None:
    outside = _light(repo, "production")
    project = json.loads((repo / ".ndf/project.json").read_text())
    project["branch_strategy"] = section("web-develop")  # branches.base が develop、本番は main
    (repo / ".ndf/project.json").write_text(json.dumps(project))
    git(repo, "commit", "-qam", "develop の始め")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/develop")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["base"]) == ("done", "develop")
    assert "approval" not in data


def test_検証ブランチのデプロイの後に止まり_デプロイの_URL_を材料に載せる(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    _with_phase(repo, "early")
    outside = VerifyFake(repo, origin)
    data = drive_standard(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert outside.calls[-1] == "deploy deploy-qa.yml" and "merge" not in outside.calls
    assert data["approval"]["deploys_checked"] == [
        "qa/epsilon: デプロイが通った https://github.com/o/r/actions/runs/1（PR https://github.com/o/r/pull/80）"
    ]


def test_版上げの_PR_の承認を待つと材料を返し_Issue_を省いた_release_と_approve_で進む(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli
    from ndf.domains.run import release as run_release

    asked: list[bool] = []

    def release(level: str, main: Path, rows: object, approve: bool, _commit: str | None) -> dict:
        asked.append(approve)
        if not approve:
            raise run_release.ApprovalWaiting({"what": "本番へのリリース", "pr": "https://github.com/o/r/pull/9"})
        return {"version": "1.2.4"}

    monkeypatch.chdir(repo)
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.setattr(run_cli, "_sweep", lambda main: [])
    monkeypatch.setattr(run_release, "release", release)
    assert run_cli.main(["--release", "patch"]) != 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["metrics"]["release"]["approval"]["pr"] == "https://github.com/o/r/pull/9"
    assert [g["name"] for g in out["gaps"]] == ["https://github.com/o/r/pull/9"]
    # フロントのある会話では AskUserQuestion の入力を返さず、承認待ちの行を 1 行だけ返す（#6475・#6487）
    ask = out["metrics"]["release"]["ask"]
    assert (ask["window"], "ask_user_question" in ask) == ("screen", False)
    assert "\n" not in ask["approval_line"] and "ndf supervisor --approve release" in ask["approval_line"]
    assert "利用者が承認した後にだけ --release patch --approve" in out["cause"]["detail"]
    assert run_cli.main(["--release", "patch", "--approve"]) == 0
    assert asked == [False, True]
    with pytest.raises(SystemExit):
        run_cli.main(["--reject", "遅い"])  # 却下には Issue の番号が必要
