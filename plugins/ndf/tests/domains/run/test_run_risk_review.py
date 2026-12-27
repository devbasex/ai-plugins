"""初期開発（`prototype`）で、危ない変更の差分だけをレビューする（#6873）: 見分け・直し・読み直し・止まり方と、PR と承認の材料への載せ方。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.contracts import limits
from ndf.domains.run import docs, flow, material, prompt_diff
from ndf.domains.run.outside import Answer, Failed

from .conftest import git
from .test_run import Fake, _with_phase, drive


def _finding(severity: str) -> dict[str, Any]:
    return {"severity": severity, "aspect": "secrets_permissions_approval", "path": "auth.py", "line": 3, "body": f"{severity} の抜け"}


def _settings(repo: Path, **values: Any) -> None:
    (repo / ".ndf/settings.json").write_text(json.dumps({"version": 1, **values}), encoding="utf-8")


class Writes(Fake):
    """実装で `files` を書く AI。直しの回は a.txt だけが変わる。"""

    def __init__(self, main: Path, *files: str):
        super().__init__(main)
        self.files = files

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        if len(self.prompts) == 1:
            git(worktree, "checkout", "--", "a.txt")
            for name in self.files:
                (worktree / name).parent.mkdir(parents=True, exist_ok=True)
                (worktree / name).write_text("中身\n")
        return answer


def _times(data: dict, step: str) -> list[dict]:
    return [t for t in data["times"] if t["step"] == step]


def test_条件に触れる差分はレビューし_major_は直してから_読み直さずに_PR_にする(repo: Path) -> None:
    outside = Fake(repo)
    outside.picks, outside.findings = ["review"], [[_finding("major")]]
    data = drive(repo, outside)
    assert data["status"] == "done"
    assert outside.calls == ["ask", "check", "review", "ask", "check", "pr", "merge", "close"]
    assert "major の抜け" in outside.prompts[2]  # 直しの指示に指摘が載る
    assert "公開したコントラクト" in outside.triaged[0] and "+1" in outside.triaged[0] and len(outside.triaged) == 1
    assert "Review: 1 回（指摘を直した 1 回）。レビューした理由: 見分けた理由。指摘:\n- [major] auth.py:3" in outside.bodies[0]


def test_条件に当たらない差分はレビューせず_工程の並びも_しなかった理由も残る(repo: Path) -> None:
    outside = Fake(repo)
    data = drive(repo, outside)
    assert (data["status"], data["reviews"]) == ("done", 0)
    assert outside.calls == ["ask", "check", "pr", "merge", "close"] and len(outside.triaged) == 1
    ids = [t["step"] for t in data["times"]]
    assert [i for i in ids if i not in ("need_review", "review")] == [
        "review_criteria", "split", "prepare", "build", "split_built", "check", "docs", "read_guides", "check_docs", "review_docs", "pr", "approve_merge", "merge", "deploy", "close",
    ]  # fmt: skip
    assert _times(data, "review")[0]["skipped"] is True
    assert "Review: していない（見分けた理由）" in outside.bodies[0]


@pytest.mark.parametrize("path", ["src/auth/login.py", "docs/auth/roles.md"])
def test_設定に挙げたパスに触れた差分は_AI_に聞かずにレビューする(repo: Path, path: str) -> None:
    _settings(repo, run={"review_paths": ["**/auth/**"]})
    outside = Writes(repo, path)
    data = drive(repo, outside)
    assert (data["status"], data["reviews"], outside.triaged) == ("done", 1, [])
    assert f"レビューした理由: 設定の run.review_paths のパスに触れた: {path}" in outside.bodies[0]


def test_文書とテストだけの差分は_AI_に聞かずにレビューしない(repo: Path) -> None:
    outside = Writes(repo, "README.md", "tests/test_a.py")
    data = drive(repo, outside)
    assert (data["status"], data["reviews"], outside.triaged) == ("done", 0, [])
    assert "Review: していない（変えたのが文書とテストだけ）" in outside.bodies[0]


@pytest.mark.parametrize("path", ["requirements.txt", "src/pkg/__init__.py"])
def test_動作を決めるファイルは文書とテストに数えず_AI_に聞く(repo: Path, path: str) -> None:
    outside = Writes(repo, "README.md", path)
    drive(repo, outside)
    assert len(outside.triaged) == 1


@pytest.mark.parametrize("stopped", ["need_review", "review"])
def test_指示がモデルの上限を超えそうなら_AI_を呼ばずに_大きさと大きいファイルと次にすることを示して止まる(
    repo: Path, stopped: str
) -> None:
    if stopped == "review":  # 見分けの AI に聞かずにレビューへ進む
        _settings(repo, run={"review_paths": ["大きい.txt"]})
    most = int(limits.value(prompt_diff.PROMPT_LIMIT, "count"))

    class Huge(Fake):
        def ask(self, *args: Any, **kwargs: Any) -> Answer:
            answer = super().ask(*args, **kwargs)
            (args[1] / "大きい.txt").write_text("あ" * (most // 3) + "\n")  # 文字数では上限より小さく、バイト数で上限を超える
            return answer

    outside = Huge(repo)
    data = drive(repo, outside)
    assert (data["status"], data["step"], data["reviews"], data["repairs"]) == ("stopped", stopped, 0, 0)
    assert outside.calls == ["ask", "check"] and outside.triaged == []  # 見分けもレビューも直しの AI も呼ばない
    assert f"{most:,} バイト" in data["reason"] and "差分" in data["reason"] and "分け" in data["reason"]
    largest = data["reason"].split("差分の大きいファイル:\n")[1].splitlines()
    assert largest[0].startswith("- 大きい.txt（") and largest[1].startswith("- a.txt（")


MADE_LINES = 12


def _made(name: str, text: str) -> str:
    return "".join(f"{name} {n} {text}\n" for n in range(MADE_LINES))


def test_10MB_を超える生成物は_見分けにもレビューにも_中身の代わりに数と行数と主なパスだけを載せて進む(repo: Path) -> None:
    (repo / "gen").mkdir()
    (repo / "gen/old.json").write_text(_made("old", "消える中身"))
    rows = {"workflow": {"regenerate": [{"paths": ["gen/**"], "command": "x"}]}}
    (repo / ".ndf/project.json").write_text(json.dumps({**json.loads((repo / ".ndf/project.json").read_text()), **rows}))
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "生成物")
    git(repo, "push")

    class Generates(Fake):
        def ask(self, prompt: str, worktree: Path, *args: Any, **kwargs: Any) -> Answer:
            answer = super().ask(prompt, worktree, *args, **kwargs)
            (worktree / "gen/old.json").unlink(missing_ok=True)
            text = "生成" * 180_000  # 1 行で約 1MB
            (worktree / "gen/大きい.json").write_text(_made(str(len(self.prompts)), text))
            for n in range(MADE_LINES):
                (worktree / f"gen/s{n:02}.json").write_text("小さい中身\n")
            (worktree / "src.py").write_text("".join(f"value_{n} = {n}\n" for n in range(300)))
            return answer

    outside = Generates(repo)
    outside.picks, outside.findings = ["review"], [[_finding("critical")], []]
    data = drive(repo, outside)
    assert (data["status"], data["reviews"]) == ("done", 2)
    first, second = (p for p in outside.prompts if "# 前の回の指摘" in p)
    assert "直した差分:" in second  # 直した差分にも生成物が入る
    for prompt in (outside.triaged[0], first, second):
        assert "省いた生成物: 14 ファイル（+24 行・-12 行）" in prompt
        assert "- gen/大きい.json（+12 行・-0 行）" in prompt and "- gen/old.json（+0 行・-12 行）" in prompt
        assert "gen/s11.json" not in prompt  # 主なパスだけを挙げる
        assert "生成生成" not in prompt and "小さい中身" not in prompt
        assert all(f"+value_{n} = {n}\n" in prompt for n in range(300))  # 生成物でないファイルは全文が載る


def test_生成物だけの差分でも_省いたことを載せて見分ける(repo: Path) -> None:
    rows = {"workflow": {"regenerate": [{"paths": ["gen/**"], "command": "x"}]}}
    (repo / ".ndf/project.json").write_text(json.dumps({**json.loads((repo / ".ndf/project.json").read_text()), **rows}))
    git(repo, "commit", "-am", "生成物")
    git(repo, "push")
    outside = Writes(repo, "gen/a.json")
    assert drive(repo, outside)["status"] == "done"
    assert "省いた生成物: 1 ファイル（+1 行・-0 行）" in outside.triaged[0] and "diff --git" not in outside.triaged[0]


def test_critical_は直した後に_1_回だけ読み直し_消えていれば進む(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.picks, outside.findings = ["review"], [[_finding("critical")], [_finding("major")]]
    data = drive(repo, outside)
    assert (data["status"], data["reviews"]) == ("done", 2)  # 残った major は PR に残して進む
    assert outside.calls == ["ask", "check", "review", "ask", "check", "review", "pr", "merge", "close"]
    assert "critical の抜け" in outside.prompts[-1] and len(outside.triaged) == 1
    assert "major の抜け（2 回目）" in outside.bodies[0]


def test_critical_が残ればマージせずに止まり_再実行でも消えるまで進まない(repo: Path) -> None:
    outside = Fake(repo)
    outside.picks, outside.findings = ["review"], [[_finding("critical")]] * 3
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "review")
    assert "critical の抜け" in data["reason"]
    data = drive(repo, outside)
    assert (data["status"], data["reviews"]) == ("stopped", 3) and "pr" not in outside.calls
    data = drive(repo, outside)  # 人が直した後
    assert (data["status"], data["reviews"]) == ("done", 4)


def test_直す_AI_が落ちた後の再実行は_指摘を直さずに進まない(repo: Path) -> None:
    outside = Fake(repo)
    outside.picks, outside.findings = ["review"], [[_finding("major")]]
    ask = outside.ask

    def fall(prompt: str, *args: Any, **kwargs: Any) -> Answer:
        if "major の抜け" in prompt and "fell" not in outside.calls:
            outside.calls.append("fell")
            raise Failed("AI が落ちた")
        return ask(prompt, *args, **kwargs)

    outside.ask = fall  # type: ignore[method-assign]
    assert drive(repo, outside)["status"] == "stopped"
    data = drive(repo, outside)
    assert (data["status"], data["reviews"]) == ("done", 1)
    assert outside.calls == ["ask", "check", "review", "fell", "ask", "check", "pr", "merge", "close"]


@pytest.mark.parametrize("broken", ["need_review", "review"])
def test_見分けかレビューの_AI_が失敗したら_レビュー済みとせずに止まり_再実行でその工程から進む(repo: Path, broken: str) -> None:
    outside = Fake(repo)
    outside.picks = ["review", "review"]
    kept = {"decide": outside.decide, "review": outside.review}

    def fall(*args: Any) -> Any:
        # 着手の前の工程の AI は落とさない（#6981・#7034・#7077）
        if str(args[-1]).endswith(("need_approval.schema.json", "review_criteria.schema.json", "split.schema.json")):
            return kept["decide"](*args)
        raise Failed("AI が時間の上限で終わった")

    setattr(outside, "decide" if broken == "need_review" else "review", fall)
    data = drive(repo, outside)
    assert (data["status"], data["step"], data["reviews"]) == ("stopped", broken, 0)
    assert "pr" not in outside.calls and not data.get("review_done")
    for name, call in kept.items():
        setattr(outside, name, call)
    data = drive(repo, outside)
    assert (data["status"], data["reviews"]) == ("done", 1)


def test_レビューしないと決めた後に_CI_の直しで中身が変われば見分け直す(repo: Path) -> None:
    outside = Fake(repo)
    outside.picks = ["skip", "review"]
    outside.merge_errors = [Failed("CI が落ちた", "ログ")]
    data = drive(repo, outside)
    assert (data["status"], data["reviews"], len(outside.triaged)) == ("done", 1, 2)
    assert outside.calls == ["ask", "check", "pr", "merge", "ask", "check", "review", "merge", "close"]


def test_承認の材料から_レビューの有無と理由と指摘が読める(repo: Path) -> None:
    outside = Fake(repo)
    outside.picks, outside.findings = ["review"], [[_finding("major")]]
    drive(repo, outside)

    def item(number: int) -> dict[str, Any]:
        job = flow.Job.open(number, repo / ".ndf/run", repo, outside)
        job.data.update(mode="prototype")
        return material.merge_items(job, "HEAD", [])["verification"]["review"]

    found = item(7)
    assert (found["rounds"], found["fixes"], found["why"], found["findings"][0]["handed_to_fix"]) == (1, 1, "見分けた理由", True)
    drive(repo, outside, number=8)
    assert item(8) == {"state": "none", "detail": "差分のレビューをしていない（モード prototype。見分けた理由）"}


def test_リポジトリの観点をレビューの指示に載せる(repo: Path) -> None:
    (repo / ".ndf/review.json").write_text(json.dumps({"version": 1, "focus": ["認可をサーバーの側で掛けているか {そのまま}"]}))
    git(repo, "add", ".ndf/review.json")
    git(repo, "commit", "-m", "観点")
    git(repo, "push")
    outside = Fake(repo)
    outside.picks = ["review"]
    drive(repo, outside)
    assert "必ず確かめる" in outside.prompts[-1] and "  - 認可をサーバーの側で掛けているか {そのまま}\n" in outside.prompts[-1]


def test_マージ先をマージして文脈の行だけがずれても_同じ差分とみなす() -> None:
    before = "--- a/x\n+++ b/x\n@@ -1,2 +1,3 @@\n 前\n+足した\n"
    assert docs.changes_hash(before) == docs.changes_hash(before.replace("@@ -1,2 +1,3 @@\n 前", "@@ -9,2 +9,3 @@\n 別の行"))
    assert docs.changes_hash(before) != docs.changes_hash(before.replace("足した", "変えた"))
