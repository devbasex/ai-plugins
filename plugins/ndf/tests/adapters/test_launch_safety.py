"""安全装置の引数（`launch_safety.safety_args`）の、用途とランタイムごとの判定。名前空間を作れるかは差し替える。"""

from __future__ import annotations

import pytest

from ndf.adapters import agents, launch_safety
from ndf.contracts import internal


@pytest.mark.parametrize(
    ("runtime", "use", "can", "args"),
    [
        ("claude", "review", False, []),
        ("claude", "delegate", False, []),
        ("kiro", "review", False, ["--trust-tools=fs_read"]),  # 読むだけの指定は名前空間を使わない
        ("codex", "review", True, ["-s", "read-only"]),
        ("codex", "delegate", True, ["-s", "workspace-write"]),
    ],
)
def test_the_sandbox_arguments(monkeypatch, runtime: str, use: str, can: bool, args: list[str]) -> None:
    monkeypatch.setattr(agents, "user_namespaces", lambda: can)
    assert launch_safety.safety_args(runtime, use) == args


@pytest.mark.parametrize(
    ("runtime", "use", "can", "word"),
    [
        ("codex", "review", False, "名前空間"),
        ("codex", "delegate", False, "名前空間"),
        ("kiro", "delegate", True, "サンドボックス"),
        ("agy", "delegate", True, "サンドボックス"),
        ("agy", "review", True, "サンドボックス"),
        ("codex", "write", True, "use"),
    ],
)
def test_a_launch_without_a_sandbox_stops(monkeypatch, runtime: str, use: str, can: bool, word: str) -> None:
    monkeypatch.setattr(agents, "user_namespaces", lambda: can)
    with pytest.raises(internal.InternalError) as got:
        launch_safety.safety_args(runtime, use)
    assert got.value.kind == "precondition" and word in str(got.value)
