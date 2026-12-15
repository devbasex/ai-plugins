"""相手役の起動と委譲（`ndf delegate-run`）の安全装置の引数。

サンドボックスを使えない起動は止める。安全装置を外して起動する経路は持たない（起動の設定の承認は #5777 で消した）。
"""

from __future__ import annotations

from ndf.adapters import agents
from ndf.contracts import facts, internal

# ランタイムの表（安全装置の引数の列を持つ）
RUNTIMES = "runtimes"
# 用途ごとの、サンドボックスの中で起動する引数の列（表 runtimes）。review は cross 系の相手役（読むだけ）、delegate は手順書に従う
# 作業の委譲（ndf delegate-run）
SANDBOXED = {"review": "sandbox_args", "delegate": "delegate_sandbox_args"}
USES = tuple(SANDBOXED)
# 安全装置を外す引数の列（NDF は渡さない。委譲のコマンドが自分で持つことを断るのに使う）
UNSANDBOXED = "unsandboxed_args"


def safety_args(runtime: str, use: str) -> list[str]:
    """ランタイム `runtime` を用途 `use` で起動するときの安全装置の引数。使えなければ `precondition` で止める。

    安全装置の列を 1 つも持たない行（claude）は空。名前空間が必要なサンドボックスは、作れる環境でだけ使える。
    """
    if use not in USES:
        raise internal.InternalError("precondition", f"安全装置の引数の用途 use は {' か '.join(USES)}（渡された値: {use}）")
    row = facts.row(RUNTIMES, runtime)
    if not any(column in row for column in (*SANDBOXED.values(), UNSANDBOXED)):
        return []
    if SANDBOXED[use] not in row:
        raise internal.InternalError("precondition", f"{runtime} は用途 {use} のサンドボックスの引数を持たないので、起動しない")
    if "sandbox_needs_userns" in row and row["sandbox_needs_userns"] and not agents.user_namespaces():
        raise internal.InternalError("precondition", f"{runtime} のサンドボックスに必要な名前空間をこの環境で作れないので、起動しない")
    return list(row[SANDBOXED[use]])
