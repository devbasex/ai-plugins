"""揺れない待ち・テスト環境の回収の判定・振る舞いの確認の起動。"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.testing import behavior, testenv, waits


def test_returns_before_fails_only_when_the_body_waited():
    with waits.returns_before(30):
        pass
    with pytest.raises(AssertionError):
        with waits.returns_before(0):
            pass


def test_location_seen_climbs_to_the_nearest_surviving_ancestor(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    assert testenv.location_seen(main / ".worktrees" / "gone", main)
    # 親ごと消えた worktree も、残る祖先が同じファイルシステムなら確かめられる
    assert testenv.location_seen(tmp_path / "parent-gone" / "child-gone" / "wt", main)
    # 残る祖先が根だけなら確かめられない
    assert not testenv.location_seen(Path("/ndf-no-such-root-dir") / "wt", main)


def test_owner_of_compares_workdirs_with_row_worktrees():
    assert testenv.owner_of([], ["/w/a"]) == (testenv.NONE, "")
    assert testenv.owner_of(["/w/a", "/w/a/sub"], ["/w/a"]) == (testenv.OWN, "")
    owner, why = testenv.owner_of(["/w/ab"], ["/w/a"])
    assert owner == testenv.FOREIGN and "/w/ab" in why


def test_behavior_check_command_passes_the_prompt_as_one_argument(tmp_path):
    argv = behavior.claude_check_command(tmp_path, "確かめる 'こと'")
    assert argv[:2] == ["claude", "-p"] and argv[-1] == "確かめる 'こと'"
    assert argv[argv.index("--plugin-dir") + 1] == str(tmp_path)
