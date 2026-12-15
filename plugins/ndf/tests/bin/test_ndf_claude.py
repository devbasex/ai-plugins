"""このプラグインだけを読む claude の起動の引数（`ndf launch-args`。#3409・docs/ndf/detail/install.md の「決めたことと理由」）。"""

from __future__ import annotations

from ndf import identity
from ndf.adapters import claude

ROOT = identity.ROOT


def test_launch_args_load_only_this_plugin():
    assert claude.plugin_args(ROOT) == ["--plugin-dir", str(ROOT)]
