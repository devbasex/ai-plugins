"""バトラーの会話へ捌きの Skill を入れる（#6739）: 役が butler の会話は、起動の文に読む指示が無くても Skill の本文を持って始まる。"""

from __future__ import annotations

import pytest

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


@pytest.mark.parametrize(("role", "source"), [(None, "startup"), ("organizer", "startup"), ("butler", "resume")])
def test_other_conversations_and_resume_do_not_get_the_skill(tmp_path, monkeypatch, role, source):
    """バトラーでない会話には入れない。再開は前の本文が会話に残るので入れ直さない。"""
    if role is None:
        monkeypatch.delenv("NDF_RELAY_ROLE", raising=False)
    else:
        monkeypatch.setenv("NDF_RELAY_ROLE", role)
    assert butler.HEAD not in _start(tmp_path, source)
