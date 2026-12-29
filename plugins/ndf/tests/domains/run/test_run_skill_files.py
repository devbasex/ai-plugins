"""工程の指示が指す Skill の文書（#6105）: あるものだけをパスで渡し、無ければ省いて知らせる。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from ndf.contracts import contracts_dir
from ndf.domains.run import flow, skill_files, step_settings
from ndf.domains.run.outside import Outside

from .test_run import Fake, run_with_mode

# 工程の指示と、その工程で必ず指す Skill
PROMPTS = {
    "test.md": ("requirements-design", "tdd-cycle"),
    "build.md": ("refactoring", "tdd-cycle", "problem-solving", "logging-guidelines", "quality-gates"),
    "design.md": ("design", "ml-model-structure", "logging-guidelines"),
    "docs.md": ("document-style",),
    "guides.md": ("document-drafting",),
    "fix.md": ("problem-solving", "pr-review", "tdd-cycle"),
    "review_criteria.md": ("tdd-cycle",),
    "review.md": ("qa-security-scan",),
}


@pytest.mark.parametrize("name", PROMPTS)
def test_工程の指示は_その工程の_Skill_の実在する文書をパスで指す(name: str) -> None:
    said: list[str] = []
    text = skill_files.load_prompt(flow.definition_file(name), said.append)
    assert said == [] and skill_files.RULE in text and "{skills" not in text and "{contracts" not in text
    paths = re.findall(rf"^  - {re.escape(str(skill_files.root()))}/(\S+\.md): ", text, re.MULTILINE)
    assert {p.split("/")[0] for p in paths} >= set(PROMPTS[name])


def test_文書を書き直す指示は_Skill_の外にある書き方の基準も実在するパスで指す() -> None:
    text = skill_files.load_prompt(flow.definition_file("docs.md"), print)
    paths = re.findall(rf"^  - ({re.escape(str(contracts_dir()))}/\S+\.md): ", text, re.MULTILINE)
    assert paths and all(Path(p).is_file() for p in paths)


def test_issue_7556_章を絞って読ませる行は_文書に実在する見出しを挙げる() -> None:
    """見出しの改名で章が見つからなくなると、AI が全体を読むか基準を読まずに進むので、名前のずれを止める。"""
    named = [
        (path, heading)
        for name in PROMPTS
        for path, chapters in re.findall(
            r"^  - (/\S+\.md): .*（((?:「[^」]+」)+)の章だけ）", skill_files.load_prompt(flow.definition_file(name), print), re.MULTILINE
        )
        for heading in re.findall(r"「([^」]+)」", chapters)
    ]
    assert named
    missing = [(p, h) for p, h in named if not re.search(rf"^#+ {re.escape(h)}$", Path(p).read_text(encoding="utf-8"), re.MULTILINE)]
    assert missing == []


def test_文書が無ければ_あるものだけを指し_省いたことを知らせる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pr-review/references").mkdir(parents=True)
    (tmp_path / "pr-review/references/ci-failures.md").write_text("基準\n")
    monkeypatch.setattr(skill_files, "root", lambda: tmp_path)
    said: list[str] = []
    text = skill_files.load_prompt(flow.definition_file("fix.md"), said.append)
    assert f"{tmp_path}/pr-review/references/ci-failures.md: " in text and "problem-solving" not in text
    assert len(said) == 1 and "problem-solving/SKILL.md" in said[0] and "ci-failures" not in said[0]


def test_文書が_1_つも無くても_工程は止まらずにマージまで進む(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(skill_files, "roots", lambda: dict.fromkeys(("skills", "contracts"), tmp_path / "無い"))
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert data["step"] == "approve_merge", data.get("reason")  # 承認を待つ所まで、失敗せずに進んだ
    assert not any(skill_files.RULE in p or "{skills" in p for p in outside.prompts)
    assert "指示 build.md が指す Skill の文書が無いので、参照を省いて進む" in capsys.readouterr().err


def test_レビューの_AI_は_Skill_の文書も読める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.run import outside as module

    seen = []

    def fake_call(prompt: str, cwd: Path, seconds: float, schema: str, launch: object) -> tuple:
        seen.append(launch)
        return {"findings": []}, 0.1, None

    monkeypatch.setattr(module, "call_ai", fake_call)
    Outside(tmp_path, "o/r", "Read").review("p", tmp_path, {"seconds": 1}, "workflow/run/review.schema.json")
    assert seen[0].readable == (tmp_path, skill_files.root(), contracts_dir())


# --- プロジェクトの MVV（#5775。MVV で承認を通さず、判断を MVV に沿わせる） ----------------------------------


@pytest.mark.parametrize("name", ["design.md", "build.md", "review.md"])
def test_issue_5775_作業場所に_MVV_があれば_設計_実装_レビューの指示が_MVV_を指して読ませる(name: str, tmp_path: Path) -> None:
    mvv = tmp_path / skill_files.mvv_file()
    mvv.parent.mkdir(parents=True)
    mvv.write_text("# p のプロジェクト MVV\n")
    text = skill_files.load_prompt(flow.definition_file(name), print, tmp_path)
    assert "{mvv_rule}" not in text
    assert f"- {skill_files.MVV_RULE.format(path=mvv)}\n" in text


@pytest.mark.parametrize("tree", [None, "空"])
@pytest.mark.parametrize("name", ["design.md", "build.md", "review.md"])
def test_issue_5775_MVV_が無ければ_MVV_の行を省く(name: str, tree: object, tmp_path: Path) -> None:
    text = skill_files.load_prompt(flow.definition_file(name), print, tmp_path if tree else None)
    assert "{mvv_rule}" not in text and str(skill_files.mvv_file()) not in text and "Mission と Vision" not in text


def test_issue_5775_MVV_のあるリポジトリでは_工程の_AI_に_MVV_のパスが渡る(repo: Path) -> None:
    from .conftest import git

    (repo / skill_files.mvv_file()).write_text("# r のプロジェクト MVV\n\n## Value\n\n1. 待たせない\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "MVV")
    git(repo, "push", "origin", "main")
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert data["step"] == "approve_merge", data.get("reason")
    told = [p for p in outside.prompts if f"/{skill_files.mvv_file()}（このプロジェクトの MVV）" in p]
    assert len(told) >= 2  # 実装の工程とレビューの工程


# --- 確認を済みとする時点（#6454。staging のリポジトリはリリースの後に確かめる行を作らせない） ----------------------------


def _build_prompts(outside: Fake) -> list[str]:
    return [p for p in outside.prompts if p.startswith("次の Issue をこの作業場所で実装してください。")]


def test_issue_6454_staging_のリポジトリでは_build_の_AI_にリリース後の確認の行を書かせない(repo: Path) -> None:
    (repo / ".ndf/settings.json").write_text(json.dumps({"version": 1, "verify": {"settled_at": "staging"}}))
    outside = Fake(repo)
    run_with_mode(repo, outside)
    built = _build_prompts(outside)
    assert built and all(step_settings.SETTLE_RULES[step_settings.STAGING] in p for p in built)
    assert "リリースの後にもう一度確かめる行" in step_settings.SETTLE_RULES[step_settings.STAGING]


def test_issue_6454_既定の_release_のリポジトリでは_build_の指示を変えない(repo: Path) -> None:
    outside = Fake(repo)
    run_with_mode(repo, outside)
    built = _build_prompts(outside)
    assert built and all(step_settings.SETTLE_RULES[step_settings.STAGING] not in p for p in built)
    assert all("どれにも分けられないものは human にする。unmet_code は" in p for p in built)


# --- プロジェクトの指針（#6489。ワーカーの工程の AI にも、指針の判断の基準を届ける） ----------------------------------


def _write_policy(tree: Path, text: str) -> Path:
    path = tree / skill_files.policy_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("name", ["design.md", "test.md", "build.md", "fix.md", "review.md"])
def test_issue_6489_作業場所に指針があれば_設計_テスト_実装_直し_レビューの指示に指針の本文が入る(name: str, tmp_path: Path) -> None:
    path = _write_policy(tmp_path, "# 指針\n\n- 対応する言語は日本語だけ {波括弧も崩れない}\n")
    said: list[str] = []
    text = skill_files.load_prompt(flow.definition_file(name), said.append, tmp_path).format_map(_Blank())
    assert "{policy_rule}" not in text and said == []
    assert skill_files.POLICY_RULE.format(path=path) in text
    assert "  - 対応する言語は日本語だけ {波括弧も崩れない}\n" in text


@pytest.mark.parametrize("tree", [None, "空", "中身が空"])
@pytest.mark.parametrize("name", ["design.md", "test.md", "build.md", "fix.md", "review.md"])
def test_issue_6489_指針が無ければ指示に何も足さない(name: str, tree: object, tmp_path: Path) -> None:
    if tree == "中身が空":
        _write_policy(tmp_path, "\n")
    without = skill_files.load_prompt(flow.definition_file(name), print)
    text = skill_files.load_prompt(flow.definition_file(name), print, tmp_path if tree else None)
    assert "{policy_rule}" not in text and "このプロジェクトの指針" not in text
    assert text == without


def test_issue_6489_大きすぎる指針は上限で切り_切ったことを指示と知らせの両方で伝える(tmp_path: Path) -> None:
    path = _write_policy(tmp_path, "あ" * skill_files.POLICY_LIMIT + "ここは入らない")
    said: list[str] = []
    text = skill_files.load_prompt(flow.definition_file("build.md"), said.append, tmp_path)
    assert "あ" * skill_files.POLICY_LIMIT in text and "ここは入らない" not in text
    assert skill_files.POLICY_CUT.format(limit=skill_files.POLICY_LIMIT, path=path) in text
    assert len(said) == 1 and str(path) in said[0] and str(skill_files.POLICY_LIMIT) in said[0]


def test_issue_6489_上限ちょうどの指針は切らない(tmp_path: Path) -> None:
    _write_policy(tmp_path, "い" * skill_files.POLICY_LIMIT)
    said: list[str] = []
    section = skill_files.policy_section(tmp_path, said.append)
    assert "い" * skill_files.POLICY_LIMIT in section and "省いた" not in section and said == []


def test_issue_6489_指針のあるリポジトリでは_工程の_AI_に指針の本文が渡る(repo: Path) -> None:
    from .conftest import git

    _write_policy(repo, "# 指針\n\n- 対応する言語は日本語だけ\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "指針")
    git(repo, "push", "origin", "main")
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert data["step"] == "approve_merge", data.get("reason")
    told = [p for p in outside.prompts if "- 対応する言語は日本語だけ" in p]
    assert len(told) >= 2  # 実装の工程とレビューの工程


class _Blank(dict):
    """呼ぶ側の `format` の差し込みを、名前のまま残す（指針の本文の波括弧が崩れないかだけを見る）。"""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


# --- 新しいバージョンで落ちる不具合の直し（#6578。固定を既定にせず、最新に上げる案を先に調べる） ----------------------------------


@pytest.mark.parametrize("name", ["build.md", "fix.md"])
def test_issue_6578_実装と直しの指示は_バージョンで落ちる不具合の直し方を実在するパスで指す(name: str) -> None:
    text = skill_files.load_prompt(flow.definition_file(name), print)
    path = skill_files.root() / "problem-solving/references/version-upgrades.md"
    assert f"  - {path}: " in text and path.is_file()
    assert "最新の安定版で動かす" in path.read_text(encoding="utf-8")


def test_issue_6578_レビューは理由と確かめ直す条件の無いバージョンの固定を_version_pin_で指摘できる() -> None:
    schema = json.loads((contracts_dir() / "workflow/run/review.schema.json").read_text(encoding="utf-8"))
    aspects = schema["properties"]["findings"]["items"]["properties"]["aspect"]["enum"]
    text = skill_files.load_prompt(flow.definition_file("review.md"), print)
    assert "version_pin" in aspects and "（観点は version_pin）" in text


def test_issue_6578_承認の材料の変わる動作に_最新にする案を採らなかった理由を書かせる() -> None:
    schema = json.loads((contracts_dir() / "workflow/run/answer.schema.json").read_text(encoding="utf-8"))
    behavior = schema["properties"]["approval_material"]["properties"]["behavior"]["description"]
    assert "最新にする案を採らなかった理由" in behavior


def test_issue_6578_固定の確かめ直しの行は_依存の側の_Issue_が閉じるのを待つ条件に読める() -> None:
    from ndf.domains.run import start_conditions

    text = (skill_files.root() / "problem-solving/references/version-upgrades.md").read_text(encoding="utf-8")
    assert "`after: <依存の側の Issue の owner/repo#番号>`" in text
    condition = start_conditions.condition_of("- after: astral-sh/uv#123")
    assert condition is not None and condition["kind"] == start_conditions.AFTER
    assert (condition["repo"], condition["number"]) == ("astral-sh/uv", 123)


# --- テストの階層の既定（#7546。単体テストを先に選び、e2e を必要な所だけに絞る） ----------------------------------


def _levels() -> Path:
    return skill_files.root() / "tdd-cycle/references/testing-levels.md"


@pytest.mark.parametrize("name", ["test.md", "build.md", "fix.md", "review_criteria.md"])
def test_issue_7546_テストを書く工程と条件の見直しの指示は_階層の決まりを写さずに_testing_levels_を指す(name: str) -> None:
    text = skill_files.load_prompt(flow.definition_file(name), print)
    assert f"  - {_levels()}: " in text and _levels().is_file()
    rows = re.findall(
        r"^\| ([^|]+) \| [^|]+ \|$", _levels().read_text(encoding="utf-8").split("## e2e に置くもの\n")[1].split("\n## ")[0], re.M
    )
    assert len(rows) == 6  # 見出しと区切りと 4 つの置くもの
    assert not [row for row in rows[2:] if row in text]


def test_issue_7546_実装の指示は_足した_e2e_ごとに単体テストで確かめられない理由を_PR_の本文に書かせる() -> None:
    text = skill_files.load_prompt(flow.definition_file("build.md"), print)
    [line] = [line for line in text.splitlines() if "この PR に e2e を足したら" in line]
    assert "単体テストで確かめられない理由" in line and "summary に書く" in line


@pytest.mark.parametrize(("name", "told"), [("build.md", "満たしたと数える"), ("test.md", "既定は単体テスト")])
def test_issue_7546_e2e_と書いた条件も_表に当たらなければ下の階層で確かめる(name: str, told: str) -> None:
    text = skill_files.load_prompt(flow.definition_file(name), print)
    [line] = [line for line in text.splitlines() if "受け入れ条件に「（e2e）」とあっても" in line]
    assert told in line and "Issue の文よりこの行を優先する" in line


def test_issue_7546_条件の見直しの指示は_表に当たらない確かめを_e2e_に指定した条件を足させない() -> None:
    text = skill_files.load_prompt(flow.definition_file("review_criteria.md"), print)
    assert "e2e に置くものに当たらない確かめを、e2e に指定した条件を足さない" in text


@pytest.mark.parametrize("pointed", [True, False])
def test_issue_7546_判断の_AI_は_指示が指す_Skill_の文書だけを作業場所のほかに読める(
    pointed: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ndf.domains.run import outside as module

    seen = []

    def fake_talk(prompt: str, cwd: Path, seconds: float, schema: str, launch: Any) -> module.Called:
        seen.append(launch)
        return module.Called({}, 0.1, None, None)

    monkeypatch.setattr(module, "call_talk", fake_talk)
    prompt = f"{_levels()} を読む" if pointed else "p"
    Outside(tmp_path, "o/r", "Read").decide(prompt, tmp_path, {"seconds": 1}, "workflow/run/review_criteria.schema.json")
    assert seen[0].readable == ((tmp_path, skill_files.root()) if pointed else (tmp_path,))
