"""nd-factory の `nd-app` がある所での道。環境は nd ランタイムが PC の Docker に立てるので、操作をそのまま渡す。

`nd-app status --json` の形が NDF との間の決まりで、`ndf local-env` の結果も同じ形にする。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ndf import contracts
from ndf.adapters.secret_lines import redact
from ndf.domains.local_env import LocalEnvError
from ndf.domains.worktree import container

COMMAND = "nd-app"
# `nd-app status --json` から読む項目を持つ、結果 JSON のスキーマ。nd-factory がほかの項目を足しても写さない
RESULT_SCHEMA = contracts.schema_path("io/local-env.result")


def has_nd_app() -> bool:
    return shutil.which(COMMAND) is not None


def run(operation: str, cwd: Path) -> str:
    """`nd-app <操作>` を打ち、標準出力を返す。"""
    done = container.run_process([COMMAND, *operation.split()], cwd, None)
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()[-20:]
        raise LocalEnvError("check_failed", f"{COMMAND} {operation} に失敗した: " + "\n".join(redact(line) for line in lines))
    return done.stdout


def nd_status(cwd: Path) -> dict[str, Any]:
    try:
        found: dict[str, Any] = json.loads(run("status --json", cwd))
        known = contracts.load_json(RESULT_SCHEMA)["properties"]["metrics"]["properties"]
        return {key: found[key] for key in known}
    except (json.JSONDecodeError, KeyError) as exc:
        raise LocalEnvError("invalid", f"{COMMAND} status --json の出力を読めない: {exc!r}") from exc
