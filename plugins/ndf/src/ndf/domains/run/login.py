"""`ndf run --detach` の中と `ndf supervisor` の、AI の起動で使うつもりのアカウントでログインしているかの確かめ（#5855・#5903）。

`claude auth status` で、ログインと設定のディレクトリが使うつもりのものかを確かめる。アカウントの登録簿があれば、AI の起動で使うつもりの
アカウント（`--account` か登録簿から選んだもの）の環境で確かめる。違えば、見ている設定のディレクトリを添えた停止理由を返す。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Mapping, Optional

from ndf import identity
from ndf.adapters import claude
from ndf.contracts import limits
from ndf.domains.relay import account_registry as reg
from ndf.domains.run import account, detach

NO_ACCOUNT = "アカウントの登録簿に起動できるアカウントが無く、起動したときの環境でも確かめられない"


def account_login_problem(environ: Mapping[str, str], cwd: Path, wanted: Optional[str], runner: Any = subprocess.run) -> Optional[str]:
    """AI の起動で使うつもりのアカウントでログインしているか（#5903）。そうなら None、違えば停止理由と案内の文。

    登録簿があれば、`wanted`（`--account`）か登録簿から選んだアカウントの環境（`account.pick_account` の値を重ねたもの）で確かめる。
    登録簿が無い・起動できるアカウントが無ければ、AI の起動と同じく起動したときの環境 `environ` で確かめる。"""
    picked = account.pick_account(environ, cwd, [], wanted)
    if isinstance(picked, account.Unusable):
        return picked.line
    if picked is None:
        problem = login_problem(environ, runner)
        return f"{NO_ACCOUNT}。{problem}" if problem is not None and reg.names(reg.store_dir(reg.with_shared(environ))) else problem
    if picked.key:  # API キーの起動はログインを使わない
        return None
    env = {**environ, **{k: v for k, v in picked.env.items() if v is not None}}
    for gone in (k for k, v in picked.env.items() if v is None):
        env.pop(gone, None)
    problem = login_problem(env, runner)
    return None if problem is None else f"アカウント {picked.name} で確かめた: {problem}"


def login_problem(environ: Mapping[str, str], runner: Any = subprocess.run) -> Optional[str]:
    """`claude auth status` で、ログインしていて、設定のディレクトリが使うつもりのもの（`CLAUDE_CONFIG_DIR`、無ければ `~/.claude`）か。
    そうなら None、違えば停止理由と案内の文。"""
    want = identity.claude_config_root(environ)
    hint = (
        f"見ている設定のディレクトリは {want}（CLAUDE_CONFIG_DIR）。tmux のサーバーは起動した時点の環境を持つので、"
        f"ログイン済みの会話から --detach をもう一度実行するか、そのディレクトリで claude auth login する"
    )
    try:
        done = runner(
            [claude.CLAUDE, "auth", "status", "--json"], env=dict(environ), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=limits.seconds(detach.LIMIT), check=False,
        )  # fmt: skip
        got = json.loads(done.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:  # 確かめられなければ始めずに止まる
        return f"claude auth status を読めない: {exc}。{hint}"
    if not isinstance(got, dict) or not got.get("loggedIn"):
        return f"tmux の中の claude がログインしていない。{hint}"
    seen = got.get("configDirectory")
    if not isinstance(seen, str) or Path(seen).expanduser().resolve() != want.expanduser().resolve():
        return f"tmux の中の claude が別の設定のディレクトリ（{seen}）を見ている。{hint}"
    return None
