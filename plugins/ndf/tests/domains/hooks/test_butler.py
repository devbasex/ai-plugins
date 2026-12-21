"""バトラーの会話へ捌きの Skill を入れる（#6739）: 役が butler の会話は、起動の文に読む指示が無くても Skill の本文を持って始まる。"""

from __future__ import annotations

import json
import subprocess

import pytest

from ndf.domains.hooks import organizer, tables
from ndf.domains.hooks.guards import butler

from ._hooks import advise_text, call_entry, sample


def _start(cwd, source="startup"):
    return advise_text(call_entry("claude", "SessionStart", sample("claude", "SessionStart", cwd, source=source))) or ""


@pytest.mark.parametrize("source", ["startup", "compact", "clear"])
def test_butler_conversation_starts_with_the_skill_body(tmp_path, monkeypatch, source):
    """役が butler の会話は、捌き方（回答する・人へ出す・取り下げる）の決まりを持って始まる。頭書きは入れない。"""
    monkeypatch.setenv("NDF_RELAY_ROLE", "butler")
    text = _start(tmp_path, source)
    assert butler.HEAD in text
    assert "## 捌き方" in text and "`ndf ask answer <ID> --option <名前>`" in text and "`ndf ask retract <ID> --reason <理由>`" in text
    assert "disable-model-invocation" not in text


def test_butler_conversation_gets_the_whole_skill_after_the_organizer_catalog(tmp_path, monkeypatch):
    """オーガナイザーの目録と一緒に入る会話でも、本文は注入の上限で切れず最後の行まで入る（#6853）。"""
    monkeypatch.setenv("NDF_RELAY_ROLE", "butler")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".ndf").mkdir()
    rows = {f"tool-{i}": {"when": "プロジェクトの手段を使う" * 10, "command": f"tool-{i} <パス>"} for i in range(5)}
    (tmp_path / ".ndf" / "settings.json").write_text(json.dumps({"version": 1, "organizer": {"commands": rows}}), encoding="utf-8")
    text = _start(tmp_path)
    assert organizer.SESSION_HEAD in text and "`tool-4 <パス>`" in text
    body = (tables.PLUGIN_ROOT / "skills/butler/SKILL.md").read_text(encoding="utf-8").split("---\n", 2)[2].strip()
    assert text.endswith(f"{butler.HEAD}\n\n{body}")


@pytest.mark.parametrize(("role", "source"), [(None, "startup"), ("organizer", "startup"), ("butler", "resume")])
def test_other_conversations_and_resume_do_not_get_the_skill(tmp_path, monkeypatch, role, source):
    """バトラーでない会話には入れない。再開は前の本文が会話に残るので入れ直さない。"""
    if role is None:
        monkeypatch.delenv("NDF_RELAY_ROLE", raising=False)
    else:
        monkeypatch.setenv("NDF_RELAY_ROLE", role)
    assert butler.HEAD not in _start(tmp_path, source)
