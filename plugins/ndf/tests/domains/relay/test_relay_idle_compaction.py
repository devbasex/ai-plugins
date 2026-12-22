"""中継の子の「空いている間の自動圧縮」（`idleCompaction`）を止め、運用上限が自動圧縮の動く量以上なら知らせる（#6289）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ndf.contracts import limits
from ndf.domains.relay import account_choice, claude_args, cli, context_thresholds
from ndf.domains.relay.idle_compaction import KEY, SETTINGS
from relay_children import FakeChild, rows_of, run_wrapper

USER_FILE = {"env": {"X": "1"}, "model": "opus"}


def _settings_of(argv: list) -> list:
    return [v for o, v in claude_args.options(argv[1:]) if o == "--settings"]


def _first(tmp_path: Path, **changes):
    _, spawn, w = run_wrapper(tmp_path, [FakeChild([], 0)], **changes)
    argv, _ = spawn.calls[0]
    return argv, w


def _put(path: Path, data: dict) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path.read_bytes()


def test_child_gets_idle_compaction_off_and_the_user_file_stays(tmp_path):
    # 6289:1: 子の --settings に idleCompaction: false が渡り、利用者の settings.json は 1 バイトも変わらない
    user = tmp_path / "claude" / "settings.json"
    before = _put(user, USER_FILE)
    argv, _ = _first(tmp_path)
    assert [json.loads(v) for v in _settings_of(argv)] == [{KEY: False}]
    assert user.read_bytes() == before


@pytest.mark.parametrize(
    ("where", "origin"),
    [(Path("claude/settings.json"), "利用者の設定"), (Path(".claude/settings.local.json"), "プロジェクトのローカルの設定")],
)
@pytest.mark.parametrize("value", [True, False])
def test_an_explicit_user_value_is_left_as_is(tmp_path, where, origin, value):
    # 6289:2: 利用者が設定の層で明示した値には重ねない（中継の --settings を足さず、出所を記録に残す）
    _put(tmp_path / where, {KEY: value})
    argv, w = _first(tmp_path)
    assert _settings_of(argv) == []
    assert rows_of(w, "idle_compaction")[0]["reason"] == origin


def test_the_users_own_settings_flag_stays_alone(tmp_path):
    # 6289:2: 利用者の --settings は、そのまま 1 つだけ（中継の値を足さない）
    mine = json.dumps({KEY: True})
    argv, _ = _first(tmp_path, args=("--settings", mine))
    assert _settings_of(argv) == [mine]


def test_later_relay_settings_merge_into_the_same_one():
    # 起床の hook の登録など、後から足す中継の設定は同じ 1 つの --settings に重なり、idleCompaction: false は残る
    hooks = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "c"}]}]}}
    got = account_choice.with_settings(account_choice.with_settings(["claude", "--session-id", "s"], SETTINGS), json.dumps(hooks))
    assert [json.loads(v) for v in _settings_of(got)] == [{KEY: False, **hooks}]


def _resolve(monkeypatch, capsys, limit: int) -> dict:
    monkeypatch.setenv("NDF_CONTEXT_LIMIT", str(limit))
    assert cli.main(["context", "resolve"]) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_resolve_warns_when_the_limit_reaches_auto_compaction(monkeypatch, capsys):
    # 6289:3: 運用上限が自動圧縮の動く量以上なら、resolve の結果に警告が出る
    auto = int(limits.value(context_thresholds.AUTO_COMPACT, "count"))
    got = _resolve(monkeypatch, capsys, auto)
    assert len(got["warnings"]) == 1 and str(auto) in got["warnings"][0]


def test_resolve_has_no_warning_with_the_defaults(monkeypatch, capsys):
    # 7023: 何も設定していなければ、運用上限は自動圧縮の窓を下回り、警告を出さない
    monkeypatch.delenv("NDF_CONTEXT_LIMIT", raising=False)
    assert cli.main(["context", "resolve"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert got["metrics"] == {"decide_from": 400_000, "limit": 450_000} and "warnings" not in got


def test_resolve_has_no_warning_below_auto_compaction(monkeypatch, capsys):
    auto = int(limits.value(context_thresholds.AUTO_COMPACT, "count"))
    assert "warnings" not in _resolve(monkeypatch, capsys, auto - 1)
