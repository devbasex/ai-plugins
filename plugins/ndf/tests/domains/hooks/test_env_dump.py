"""環境変数を値ごと並べる呼び出しの guard（#6219）: 並べる形を止め、値を落とす形と起動の形を通す。値は作り物を使う。"""

from __future__ import annotations

import json

import pytest

from ndf.domains.hooks import metrics

from ._hooks import bash, call_entry, deny_reason, records

# 作り物の秘密の値（止めた文と記録に入らないことを確かめる）
FAKE = "fake-secret-0000"


@pytest.mark.parametrize(
    "command",
    [
        # 報告の 1: env の出力を名前の前方一致で絞る
        "env | grep ^GH_",
        # 報告の 2: docker inspect で .Config.Env を並べて awk で絞る
        "docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' app | awk -F= '$1 ~ /TOKEN/'",
        "docker inspect app",
        "docker container inspect -f '{{json .Config}}' app",
        "docker inspect --format='{{json .}}' app",
        "env",
        "printenv",
        "export -p",
        "declare -x",
        "export",
        "typeset -x",
        "timeout 5 env",
        "env -u PATH",
        f"FOO={FAKE} env",
        "echo $(env)",
        "docker compose config",
        "docker-compose -f a.yml config",
        "cat /proc/1/environ",
        "tr '\\0' '\\n' < /proc/self/environ",
        "bash -c 'env | sort'",
        "ssh -p 22 host env",
        "ssh host 'printenv | grep TOKEN'",
        "docker exec -it app env",
        "docker exec app sh -c 'cat /proc/1/environ'",
    ],
)
def test_listing_with_values_is_denied(tmp_path, command):
    reason = deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, command)))
    assert reason is not None and "compgen -e" in reason


@pytest.mark.parametrize(
    "command",
    [
        "env | cut -d= -f1",
        "env | grep ^GH_ | cut -d '=' -f 1",
        "tr '\\0' '\\n' < /proc/1/environ | cut --delimiter== --fields=1",
        "compgen -e",
        f"env FOO={FAKE} python3 run.py",
        "env -u TOKEN make test",
        "printenv HOME",
        "export FOO=1",
        "declare -f",
        "docker inspect --format '{{.State.Status}}' app",
        # 止めた文が勧める、名前だけを出す書式
        "docker inspect --format '{{range .Config.Env}}{{println (index (split . \"=\") 0)}}{{end}}' app",
        "docker compose config --services",
        "docker exec app ls",
        "ssh host uptime",
        "command -v env",
    ],
)
def test_names_only_and_launch_forms_pass(tmp_path, command):
    assert call_entry("claude", "PreToolUse", bash(tmp_path, command)) is None


def test_values_stay_out_of_the_reason_and_the_records(tmp_path):
    out = call_entry("claude", "PreToolUse", bash(tmp_path, f"ssh host 'TOKEN={FAKE} env'"))
    assert deny_reason(out) is not None
    assert FAKE not in json.dumps(out, ensure_ascii=False)
    assert FAKE not in json.dumps(records(), ensure_ascii=False)
    assert metrics.stats(records())["guards"]["env-dump"]["denies"] == 1


def test_repeated_denials_are_not_downgraded(tmp_path):
    for _ in range(5):
        assert deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, "env"))) is not None
