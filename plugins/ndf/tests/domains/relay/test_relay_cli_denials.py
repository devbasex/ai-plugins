"""`ndf relay denials-reset`: レーンの区分の無い質問の拒否の通算を 0 に戻す（#4304 の Task 17）。

`test_relay_cli.py` の行数の安全網を越えるので分けた。
"""

from __future__ import annotations

import os

from ndf import identity
from ndf.domains.relay import cli, registry, signals, signals_denial

LAUNCH_ID = "c" * 32


def test_denials_reset_returns_the_total_to_zero(monkeypatch, hold_lock, capsys, last_result):
    d = registry.wrapper_dir(identity.load().state_dir, "lane-1")
    fd = hold_lock(d / registry.LOCK_FILE)
    try:
        assert signals_denial.bump_denial(d, LAUNCH_ID, "s", f"{signals.NO_SOURCE}x", 0.1) == (1, 1)
        assert cli.main(["denials-reset", "lane-1"]) == 0
        assert last_result(capsys.readouterr().out)["status"] == "ok"
        # 通算だけが 0 に戻り、同じ文の回数は残る
        assert signals_denial.bump_denial(d, LAUNCH_ID, "s", f"{signals.NO_SOURCE}x", 0.1) == (2, 1)
    finally:
        os.close(fd)


def test_denials_reset_of_a_wrapper_that_is_not_running_does_nothing(capsys, last_result):
    assert cli.main(["denials-reset", "lane-1"]) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"
    assert not registry.wrapper_dir(identity.load().state_dir, "lane-1").exists()
