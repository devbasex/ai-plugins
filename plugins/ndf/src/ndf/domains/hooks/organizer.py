"""オーガナイザーの目録（#6510。設計は docs/ndf/detail/roles.md の「オーガナイザーの目録と時機の知らせ」）。

目録のSSOT は Skill `development-workflow` の `organizer-commands.json` で、NDF が持つ。プロジェクトとフロントに固有の手段は
設定 `organizer.commands`（`.ndf/settings.json` ほか）で足し、同じ名前の行は置き換える。窓口（`cli`・`screen`）を指定した行は、
その窓口の会話にだけ出す。

- `session_text`: セッションの始めに会話へ入れる目録の文
- `plain_writing_rule`: ビギナーモードの段階がある利用者で、目録に続けて入れる、人へ届く文の書き方の指示
- `hint_lines`: `ndf supervisor` の結果に出来事（承認ゲート・レフェリーの対処の頼み・人の作業・新しいバージョン）があれば、出来事ごとに
  使うコマンドを 1 行で並べた文
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import issue_home, settings
from ndf.domains.ask import beginner_stage, beginner_writing, window_kind
from ndf.domains.hooks import tables

CATALOG = tables.PLUGIN_ROOT / "skills" / "development-workflow" / "organizer-commands.json"
# プロジェクトとフロントの手段を設定する設定のキー
KEY = "organizer.commands"
HEAD = "【ndf-organizer】"
SESSION_HEAD = f"{HEAD}オーガナイザーの目録（使うコマンドと時機。SSOT は development-workflow の organizer-commands.json）:"


def catalog() -> dict[str, Any]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def uses_ndf(cwd: Optional[Path], env: Mapping[str, str]) -> bool:
    """`cwd` を含むリポジトリが NDF の設定（`.ndf/`）を持つか。持たないリポジトリの会話へ目録を入れない（Value 2・4）。"""
    main = settings.opened_from(cwd, env).main
    return main is not None and (main / settings.SETTINGS_DIR).is_dir()


def ticket_rule(cwd: Optional[Path], env: Mapping[str, str]) -> str:
    """`cwd` を含むリポジトリで書く番号の決まり。管理先が Redmine でなければ空（#7151）。"""
    main = settings.opened_from(cwd, env).main
    return "" if main is None else issue_home.ticket_rule_of(main)


def plain_writing_rule(cwd: Optional[Path], env: Mapping[str, str]) -> str:
    """人へ届く文の書き方の指示。ビギナーモードの段階が無ければ空（#6701）。"""
    row = settings.read_leniently(lambda: beginner_stage.stage_row(settings.opened_from(cwd, env), in_hook=True), None)
    return "" if row is None else beginner_writing.writing_text(row)


def added_commands(cwd: Optional[Path], env: Mapping[str, str]) -> dict[str, Any]:
    """設定 `organizer.commands` で足した手段（名前 → 行）。読めない設定は足さない（目録の知らせで会話を止めない）。"""
    # 壊れた設定は ndf settings が知らせる。ここは NDF の目録だけを出し、理由を計測の記録へ渡す
    value = settings.read_leniently(lambda: settings.opened_from(cwd, env).resolve(KEY).value, {})
    return value if isinstance(value, dict) else {}


def catalog_rows(cwd: Optional[Path], env: Mapping[str, str]) -> list[dict[str, Any]]:
    """この会話の窓口に出す目録の行（NDF の行の後に設定した行。同じ名前は置き換える）。"""
    merged = {**catalog()["commands"], **added_commands(cwd, env)}
    kind = window_kind.kind_of(env)
    return [{"name": name, **row} for name, row in merged.items() if row.get("window") in (None, kind)]


def session_text(found: list[dict[str, Any]], *rules: str) -> str:
    """目録の文。番号の書き方（#7151）と人へ届く文の書き方（#6701）の決まり `rules` のうち、空でないものを末尾に足す。"""
    lines = [SESSION_HEAD]
    for row in found:
        avoid = f"（打たない: {row['avoid']}）" if row.get("avoid") else ""
        lines.append(f"- {row['when']}: `{row['command']}`{avoid}")
    return "\n".join([*lines, *(f"{HEAD}{rule}" for rule in rules if rule)])


def found_events(result: Any) -> list[str]:
    """`ndf supervisor` の結果に出た出来事（目録の `events` の語）を、目録の並びで返す。

    出来事は、`items` の行の `result` が `result` で `with` の欄を持つ（`with` が無ければ問わない）か、`metrics` の `metric` の値が空でないとき出る。"""
    if not isinstance(result, Mapping):
        return []
    items = result.get("items")
    items = [i for i in items if isinstance(i, Mapping)] if isinstance(items, list) else []
    metrics = result.get("metrics")
    metrics = metrics if isinstance(metrics, Mapping) else {}
    return [name for name, rule in catalog()["events"].items() if _seen(rule, items, metrics)]


def _seen(rule: Mapping[str, Any], items: list[Mapping[str, Any]], metrics: Mapping[str, Any]) -> bool:
    if "metric" in rule:
        return bool(metrics.get(rule["metric"]))
    return any(i.get("result") == rule["result"] and ("with" not in rule or i.get(rule["with"])) for i in items)


def hint_lines(result: Any, found: list[dict[str, Any]]) -> str:
    """出来事ごとに 1 行: `【ndf-organizer】<出来事>: `<コマンド>` · ...`。出来事が無ければ空。"""
    events = catalog()["events"]
    lines = []
    for event in found_events(result):
        commands = [f"`{r['command']}`" for r in found if "events" in r and event in r["events"]]
        if commands:
            lines.append(f"{HEAD}{events[event]['head']}: {' · '.join(commands)}")
    return "\n".join(lines)
