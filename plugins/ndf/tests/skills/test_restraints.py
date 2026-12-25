"""Skill の行いの縛り（#7163）: ミッションのセッションでは本文に出さず、ほかでは今までどおり出す。

Claude Code が Skill を開くときの `!` の行の展開を、同じシェルのコマンドで行って本文を組む。"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[2] / "skills"
CALL = re.compile(r"(?:^|(?<=\s))!`([^`]+)`", re.M)
# 設計書（nd-factory の mission-freedom.md の「ai-plugins で要る変更」）の表の Skill ごとの、縛りの文の一部
RESTRAINED = {
    "chrome-cdp": ["対象の origin の Cookie だけ", "利用者のタブを閉じない・移動しない", "利用者に確かめてから行う"],
    "theme": ["1 回に 1 つ", "質問を 1 つだけ", "AI が代わりに決めると", "人が決めていないことを、決めたことに書かない"],
    "ndf-policies": ["明示して頼んだときだけ"],
    "pr": ["直接コミット禁止", "同意を確認してから", "リクエストを同意とみなす"],
    "official-skills-autoloader": ["同意が得られていない", "同意なしに行いません", "インストールしてよろしいですか"],
    "satellite": ["頼まれた範囲だけ", "頼まれた操作だけ", "名指しで頼んだときだけ"],
    "issue-discovery": ["明示的に指示したときだけ実行する"],
    "out-of-scope": ["候補を示して利用者に聞く", "承認資料として確かめる"],
    "worktree": ["人の承認を受けて", "のは利用者が決める"],
    "backlog-refinement": ["順序そのものは人が決める", "自分では書き換えない", "| **返す** |"],
    "requirements-design": ["利用者へ一覧で示す", "箇条書きにして質問する", "ndf-ask:cost"],
    "release": ["運用者に確認する", "決まらなければ止めて報告する"],
}
# 頭書きに書くと行いの縛りになる語（同意・承認・明示の指示・先に示す・1 つずつ問う）
RESTRAINT_WORDS = re.compile(r"explicit|approv|consent|permission|confirm|one question|showing|同意|承認|明示|許可|確認|確かめ", re.I)
# ミッションのセッションでも残る、承認ゲートの回答と共通原則の C3〜C5 の文
KEPT = {
    "chrome-cdp": [
        "本番へのマージ・リリース・版上げの承認",
        "取り返しのつかない操作",
        "上の 2 つは、このセッションでも利用者の名指しが必要",
    ],
    "pr": ["ndf-ask:redline:C5", "承認が必要なリポジトリ"],
    "satellite": ["| 承認・却下・質問への回答 | しない。利用者がフロントで行う |", "共通原則の C3〜C5"],
    "out-of-scope": ["ndf-ask:redline:C5"],
    "worktree": ["捨てるかを利用者に任せる"],
    "requirements-design": ["共通原則の C3〜C5"],
    "release": ["承認を得るまで進めない", "ndf-gate:2", "ndf-ask:redline:C4"],
}


def _opened(name: str, mission: str) -> str:
    """Skill `name` を開いたときに Claude が読む本文（`mission` は `NDF_MISSION_SESSION` の値）。"""
    folder = SKILLS / name

    def run(found: re.Match[str]) -> str:
        env = {"PATH": "/usr/bin:/bin", "CLAUDE_SKILL_DIR": str(folder), "NDF_MISSION_SESSION": mission}
        return subprocess.run(["bash", "-c", found[1]], env=env, capture_output=True, text=True, check=True).stdout.strip()

    return CALL.sub(run, (folder / "SKILL.md").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", RESTRAINED)
def test_ミッションのセッションでは縛りの文を出さず_ほかでは今までどおり出す(name: str) -> None:
    usual, mission = _opened(name, ""), _opened(name, "1")
    assert [p for p in RESTRAINED[name] if p not in usual] == []
    assert [p for p in RESTRAINED[name] if p in mission] == []


@pytest.mark.parametrize("name", KEPT)
def test_承認ゲートと共通原則の文は_ミッションのセッションでも出る(name: str) -> None:
    mission = _opened(name, "1")
    assert [p for p in KEPT[name] if p not in mission] == []


@pytest.mark.parametrize("name", RESTRAINED)
def test_決まりが無いと伝える文は_残る箇条や表の隣に出ない(name: str) -> None:
    """隣に出ると、残る決まり（本番の承認など）まで打ち消して読める。"""
    lines = _opened(name, "1").splitlines()
    said = [i for i, line in enumerate(lines) if "ここの決まりは無い" in line]
    beside = [n for i in said for n in lines[max(0, i - 1) : i + 2] if re.match(r"\s*(?:[-*|]|\d+\.)", n)]
    assert beside == []


@pytest.mark.parametrize("name", RESTRAINED)
def test_本文が呼ぶ縛りと_縛りのファイルの項目が同じ順に揃う(name: str) -> None:
    called = [c.split()[2:4] for c in CALL.findall((SKILLS / name / "SKILL.md").read_text(encoding="utf-8"))]
    written = re.findall(r"^<!-- restraint: (\S+) -->$", (SKILLS / name / "restraints.md").read_text(encoding="utf-8"), re.M)
    assert sorted(called) == sorted([name, w] for w in written)


@pytest.mark.parametrize("name", RESTRAINED)
def test_AIに渡る頭書きに_行いの縛りの語が無い(name: str) -> None:
    """頭書きは出し分けられない。`disable-model-invocation: true` の Skill の頭書きは、Claude Code が AI に渡さない。"""
    head = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8").split("---\n")[1]
    passed = [] if "disable-model-invocation: true" in head else re.findall(r"^(?:description|when_to_use): .*$", head, re.M)
    assert [w for line in passed for w in RESTRAINT_WORDS.findall(line)] == []
