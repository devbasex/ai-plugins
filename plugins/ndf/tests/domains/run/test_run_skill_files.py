"""工程の指示が指す Skill の文書（#6105）: あるものだけをパスで渡し、無ければ省いて知らせる。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from ndf.contracts import contracts_dir
from ndf.domains.run import flow, skill_files, step_settings
from ndf.domains.run.outside import Outside

from .test_run import Fake, run_with_mode

# 工程の指示と、その工程で必ず指す Skill
PROMPTS = {
    "test.md": ("requirements-design", "tdd-cycle"),
    "build.md": ("refactoring", "problem-solving", "logging-guidelines", "quality-gates"),
    "design.md": ("design", "ml-model-structure", "logging-guidelines"),
    "docs.md": ("document-style",),
    "fix.md": ("problem-solving", "pr-review"),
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
