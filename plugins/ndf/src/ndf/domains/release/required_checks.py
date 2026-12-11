"""必須のチェックの名前と発行元を読み、PR の実行を指定の発行元のものに絞る部品（`land` が使う。#3506）。"""

from __future__ import annotations

from ndf.adapters import ci
from ndf.adapters.github import text_of
from ndf.adapters.github_rules import REQUIRED_RULE
from ndf.contracts import facts

# 結論の出ていない状態（事実の表 ci-outcomes の pending。commit status の `pending` を含む）
PENDING_STATES = frozenset(facts.ids(facts.CI_OUTCOMES, outcome="pending"))
# 従来の保護の `app_id` で「どの発行元でもよい」を表す値
ANY_APP = -1


def status_run(status: dict, app: int | None = None) -> dict:
    """commit status 1 件を check run の形にする（`ci.read` に渡す）。`app` は書き手の GitHub App（分かれば `app.id` に入れる）。"""
    state = text_of(status["state"]).lower()
    conclusion = "" if state in PENDING_STATES else state
    run = {
        "name": text_of(status["context"]),
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        "completed_at": text_of(status["updated_at"]) if conclusion else "",
        "started_at": text_of(status["created_at"]),
        "id": int(status["id"]),
    }
    if app is not None:
        run["app"] = {"id": app}
    return run


def array_of(raw: dict, key: str) -> list:
    """`raw[key]` が配列ならそれ、ほかは空の配列。"""
    got = raw.get(key)
    return got if isinstance(got, list) else []


def app_of_id(value: object) -> int | None:
    """発行元のアプリの ID（指定が無い・どれでもよい（-1）なら None）。"""
    return value if isinstance(value, int) and not isinstance(value, bool) and value != ANY_APP and value > 0 else None


def protection_checks(branch: dict) -> list[tuple[str, int | None]]:
    """`GET /branches/<名前>` の従来の保護の必須のチェック（名前, 発行元）。`contexts` は発行元を持たない。"""
    protection = branch.get("protection")
    checks = protection.get(REQUIRED_RULE) if isinstance(protection, dict) else None
    if not isinstance(checks, dict):
        return []
    contexts: list[tuple[str, int | None]] = [(text_of(c), None) for c in array_of(checks, "contexts")]
    return contexts + [(text_of(c["context"]), app_of_id(c.get("app_id"))) for c in array_of(checks, "checks") if isinstance(c, dict)]


def restricted(name: str, apps: dict[str, frozenset[int]]) -> list[frozenset[int]]:
    """チェックの名前 `name` が `ci.read` の検証で当たる、発行元を指定された必須のチェックのアプリの集合の並び。"""
    return [want for required, want in apps.items() if ci.fulfils(name, required)]  # noqa: NDF201 上限: 発行元を指定した必須のチェックの数（ci.fulfils は名前の検証だけで外へ出ない）


def from_sources(runs: list[dict], apps: dict[str, frozenset[int]]) -> list[dict]:
    """発行元を指定された必須のチェックに当たる実行は、指定のアプリのもの（check run と、そのアプリの bot が書いた commit status）
    だけを残す（同じ名前の別の発行元を数えない。#3506）。

    当たるかは `ci.read` と同じ検証（`ci.fulfils`）で決める。生の名前で絞ると、前置きや分割ジョブの末尾の付いた別の発行元の
    実行（`other / pytest`）が絞り込みを抜け、`ci.read` が必須のチェックとして数える。同じ名前に別々のアプリが指定されていれば、
    1 つの実行では満たせないため残さない（待ちが止める）。"""
    return [r for r in runs if all(want == {_app_of(r)} for want in restricted(text_of(r.get("name")), apps))]


def _app_of(run: dict) -> object:
    """実行の発行元のアプリの ID（`app` が無い commit status は None）。"""
    app = run.get("app")
    return app.get("id") if isinstance(app, dict) else None
