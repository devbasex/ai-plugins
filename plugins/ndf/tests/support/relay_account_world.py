"""登録済みアカウントと共有の設定ディレクトリを作るテストの部品（`test_account_dir`・`test_account_files` が共有する）。値はすべて偽の値。"""

from __future__ import annotations

from pathlib import Path

from relay_children import _json

from ndf.domains.relay import account_registry as reg

ACCESS = "fake-access-value-3604"
REFRESH = "fake-refresh-value-3604"


def _world(tmp_path: Path, name: str = "work1", *, org: str = "o1") -> dict:
    """共有の設定ディレクトリ・登録の保存先・使える登録済みアカウントを 1 つ作る。"""
    shared = tmp_path / "shared"
    shared.mkdir(exist_ok=True)
    _json(shared / ".claude.json", {"projects": {}})
    _json(shared / ".credentials.json", {"claudeAiOauth": {"accessToken": "shared-access", "refreshToken": "shared-refresh"}})
    store = shared / "ndf" / "accounts"
    acc = store / name
    acc.mkdir(mode=0o700, parents=True)  # NDF と同じく本人だけが読める（macOS の保留はこれを確かめて書く）
    row = {"name": name, "email": f"{name}@example.com", "needs_relogin": False}
    if org:
        row["org_id"] = org
    _json(acc / reg.ACCOUNT_FILE, row)
    _json(acc / reg.CRED_FILE, {"claudeAiOauth": {"accessToken": ACCESS, "refreshToken": REFRESH}})
    _json(acc / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": f"{name}@example.com", "organizationUuid": "o1"}, "userID": "u"})
    cwd = tmp_path / "work"
    cwd.mkdir(exist_ok=True)
    return {"shared": shared, "store": store, "acc": acc, "cwd": cwd, "shared_file": shared / ".claude.json"}
