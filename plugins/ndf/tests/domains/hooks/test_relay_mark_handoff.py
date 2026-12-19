"""中継の下で、引継ぎ文書を書いて区切ったのに応答にブロックが無いときの変更要求（#6529）。"""

from __future__ import annotations

import json

import pytest

from ndf.domains.relay import signals

from ._hooks import call_entry, ndf_repo, stop

BLOCK = "```ndf-next\n/goal 次のセグメント\n```"
CUT = "この会話はここで区切ります。次の会話は、引継ぎの文書の「次にすること」のセクションから始めます。"
# 運用上限（350,000）未満で判断開始の値（300,000）以上の文脈の量
OVER = 305_000


def _record(kind, content, **extra):
    return {"type": kind, "message": {"content": content, **extra}}


def _setup(root, tokens=OVER, doc_body=f"# 引継ぎ\n\n## 次に実行するコマンド\n\n{BLOCK}\n", written=True, prompt_after=False):
    """メインディレクトリの引継ぎ文書と、今の入力の後にそれを Write した会話の記録を置く。"""
    ndf_repo(root)
    doc = root / ".ndf" / "handoff" / "next.md"
    doc.parent.mkdir()
    doc.write_text(doc_body, encoding="utf-8")
    write = {"type": "tool_use", "id": "t1", "name": "Write", "input": {"file_path": str(doc), "content": doc_body}}
    rows = [_record("user", "作業を進めて")]
    if written:
        rows += [_record("assistant", [write]), _record("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}])]
    if prompt_after:
        rows.append(_record("user", "次の作業"))
    rows.append(_record("assistant", [{"type": "text", "text": CUT}], usage={"input_tokens": tokens}))
    (root / "transcript.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _end(root, reply=CUT):
    return call_entry("claude", "Stop", stop(root, reply, session_id="s1", background_tasks=[]))


def test_a_cut_without_the_block_is_pushed_back_once(relay, tmp_path):
    _setup(tmp_path)
    out = _end(tmp_path)
    assert out["decision"] == "block" and "ndf-next のブロック" in out["reason"]
    assert signals.read_next(relay) is None
    # 2 回目は変更要求しない（止まり続けない）
    assert "ndf-next のブロック" not in ((_end(tmp_path) or {}).get("reason") or "")


def test_the_block_after_the_pushback_switches_to_the_next_conversation(relay, tmp_path):
    _setup(tmp_path)
    assert _end(tmp_path)["decision"] == "block"
    _end(tmp_path, f"区切ります。\n\n{BLOCK}")
    assert signals.read_next(relay)["block"] == "/goal 次のセグメント"


@pytest.mark.parametrize(
    "setup",
    [
        {"tokens": 1_000},
        {"doc_body": "# 引継ぎ\n\n書いただけ\n"},
        {"written": False},
        {"prompt_after": True},
    ],
    ids=["below-decide-from", "doc-without-block", "no-handoff-written", "written-before-this-input"],
)
def test_a_reply_not_meant_to_cut_is_not_pushed_back(relay, tmp_path, setup):
    _setup(tmp_path, **setup)
    out = _end(tmp_path, "作業の報告: テストを足した。")
    assert "ndf-next のブロック" not in ((out or {}).get("reason") or "")


def test_outside_the_relay_nothing_is_pushed_back(tmp_path):
    _setup(tmp_path)
    out = _end(tmp_path)
    assert "ndf-next のブロック" not in ((out or {}).get("reason") or "")
