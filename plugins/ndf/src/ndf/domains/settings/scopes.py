"""`ndf settings schema`・`list`・`get`: キーの定義と、今効いている値・決めたスコープ・使わなかった値を返す（#6247）。

値を解くのは `ndf.core.settings` で、ここは場所（作業場所とメインディレクトリ）を求めて結果 JSON にする。何も書かない。
公開の設定から外したキーが残っているときに、`ndf` のコマンドを始める前に止める停止理由の文も、ここが作る（#7719）。見つけるのは `ndf.core.settings`
（hook も同じ関数を使う）である。
"""

from __future__ import annotations

import json
import os
import shlex
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf import cli, identity
from ndf.adapters import git, secret_lines
from ndf.contracts import result, settings_renames
from ndf.core import places
from ndf.core import settings as core

TOOL = cli.tool_of("ndf.domains.settings.cli")
# 入出力の形のバージョン。項目を足すだけなら上げず、消すか意味を変えるときに上げる
IO_FORMAT = 1
# 結果と記録に、NDF のバージョンを載せる欄
NDF_VERSION = "ndf_version"
# スキーマからそのまま返す、値の形の決まり
SHAPE = ("type", "enum", "minimum", "exclusiveMinimum", "maximum", "exclusiveMaximum", "pattern", "description")
# 廃止したコンテナのスコープ（#6435）の値を移す先の案内（書こうとしたとき・残っている値を返すとき）
RETIRED_GUIDE = (
    "コンテナのスコープは廃止した（コンテナはセッションに紐づいて短命で、作り直すと値が消えるため）。"
    "マシンで決める値は所有PC に書く（コンテナの外は --scope pc、中は PC の pc.json に書いて ndf settings receive --scope pc で渡す）。"
    "リポジトリで決める値は --scope repo、その clone だけの値は --scope local で書く"
)

# 扱うリポジトリのディレクトリを渡す引数の名前。`--repo` には <所有者>/<リポジトリ> を渡すコマンドもあり、ディレクトリのときだけ見る
REPO_OPTIONS = ("--root", "--cwd", "--repo")
ISSUE_GUIDE = "変える必要がある値なら、消す前に NDF のリポジトリの Issue に、値と困っていることを書く"


def stamp() -> dict[str, Any]:
    return {"format": IO_FORMAT, NDF_VERSION: identity.version_of(identity.ROOT)}


def opened_at(root: Path) -> core.Settings:
    """`root` から見た設定。git のリポジトリの外なら、リポジトリと個人設定の無い設定。"""
    here = root.resolve()
    if not here.is_dir():
        raise core.SettingsError(f"ディレクトリが無い: {root}")
    if not any((base / ".git").exists() for base in (here, *here.parents)):
        return core.Settings(None, None, os.environ)
    try:
        return core.Settings(git.repo_roots(here).top, places.main_dir(here), os.environ)
    except (git.GitError, places.PlaceError) as exc:
        raise core.SettingsError(f"{root} のリポジトリの場所を求められない: {exc}") from exc


def _definition_item(found: core.Definition) -> dict[str, Any]:
    rules = found.rules
    optional: dict[str, Any] = {
        "trouble": rules.trouble,
        "choices": rules.choices,
        "writer": rules.writer,
        "unit": rules.unit,
        "description_en": rules.description_en,
        "since": rules.since,
        "env": found.env,
    }
    return {
        "kind": "setting-definition",
        "key": found.key,
        **{name: found.schema[name] for name in SHAPE if name in found.schema},
        "default": core.default_of(found),
        "scopes": list(rules.scopes),
        "merge": rules.merge,
        "applies": rules.applies,
        "class": rules.class_,
        "settable": found.settable,
        "pending": rules.pending,
        **{name: value for name, value in optional.items() if value is not None},
        **({"on_since": rules.on_since, "issue": rules.issue} if found.is_feature else {}),
    }


def _unused_item(one: core.Unused) -> dict[str, Any]:
    path = {} if one.written.path is None else {"path": one.written.path}
    return {"scope": one.written.scope, "value": one.written.value, **path, "reason": one.reason}


def value_item(got: core.Resolved) -> dict[str, Any]:
    item: dict[str, Any] = {"kind": "setting", "key": got.definition.key, "value": got.value, "scope": got.scope}
    if got.path is not None:
        item["path"] = got.path
    if got.merged:
        item["merged"] = list(got.merged)
    rules = got.definition.rules
    return {**item, "applies": rules.applies, "pending": rules.pending, "unused": [_unused_item(u) for u in got.unused]}


def unknown_item(one: core.Unused) -> dict[str, Any]:
    """知らないキーか、廃止したスコープに残っている値のキー（`reason` で分ける）。値は返さない。"""
    return {"kind": "unknown-setting", "key": one.written.value, "scope": one.written.scope, "path": one.written.path, "reason": one.reason}


# --- 公開の設定から外したキー（#7719）---


def gone_line(gone: core.GoneKey, value: Any) -> str:
    """外したキー 1 つの、書いてある値・外した理由・消した後の動き。秘密の形の値は出さない。"""
    reasons = {"internal": "NDF が内部で決める値にした", "constant": "値を固定した", "unused": "読む所が無かった"}
    wrote = "秘密の形なので出さない" if secret_lines.contains_secret(value) else json.dumps(value, ensure_ascii=False)
    then = "" if gone.then is None else f"（外した時点の既定は {json.dumps(gone.then, ensure_ascii=False)}）"
    if gone.reason == "unused":
        after = "消しても動きは変わらない"
    elif gone.then is not None and value == gone.then:
        after = "消すと NDF の値で動く。書いてある値は、外した時点の既定と同じである"
    else:
        after = "消すと、NDF の値で動く"
    return f"- {gone.definition.key}: 書いてある値は {wrote}。{reasons[gone.reason]}{then}。{after}"


def gone_step(found: core.GoneValue, env: Mapping[str, str]) -> str:
    """外したキーを消すために、次にすること。"""
    key, scope = found.gone.definition.key, found.written.scope
    if scope == core.REPO:
        return settings_renames.migrate_steps(found.root)
    unset = f"ndf settings unset {key} --scope {scope}"
    if scope == core.LOCAL:
        return f"{unset} --root {shlex.quote(str(found.root))} を打つ"
    if core.in_container(env):
        return f"コンテナの中のファイルは渡されたコピーなので、元の PC で {unset} を打ち、ndf settings receive --scope {scope} で渡し直す"
    return f"{unset} を打つ"


def gone_text(found: Iterable[core.GoneValue], env: Mapping[str, str]) -> str:
    """見つけた外したキーの全部を、ファイルごとに並べた、停止理由の文。"""
    files: dict[tuple[Optional[Path], Optional[str]], list[core.GoneValue]] = {}
    for one in found:
        files.setdefault((one.root, one.written.path), []).append(one)
    lines = []
    for (_root, path), rows in files.items():
        lines.append(f"{path} に、公開の設定から外したキーがあるので止まった。")
        lines += [gone_line(one.gone, one.written.value) for one in rows]
        lines += [f"次にすること: {step}" for step in dict.fromkeys(gone_step(one, env) for one in rows)]
    return "\n".join([*lines, ISSUE_GUIDE])


def gone_at(places: Iterable[Optional[Path]], env: Mapping[str, str]) -> Optional[str]:
    """`places` を含む作業場所のどれかと、ユーザー・所有PC に、残っていると止める外したキーがあれば、停止理由の文。無ければ None。"""
    # 同じファイルを 2 度並べない（どの場所から見ても、ユーザー・所有PC のファイルは同じ）
    left = (one for at in places for one in core.gone_from(at, env) if one.gone.stops)
    found = {(one.root, one.written.scope, one.gone.definition.key): one for one in left}
    return gone_text(found.values(), env) if found else None


def _named_dirs(argv: Sequence[str]) -> list[Path]:
    """引数 `argv` が、扱うリポジトリとして名指ししたディレクトリ。"""
    named = []
    for name, following in zip(argv, [*argv[1:], ""]):
        option, eq, value = name.partition("=")
        if option in REPO_OPTIONS:
            named.append(Path(value if eq else following))
    return [path for path in named if path.is_dir()]


def gone_for(argv: Sequence[str]) -> Optional[str]:
    """サブコマンドを引数 `argv` で呼ぶ前に止めるための、停止理由の文（止めないなら None）。打った場所と、引数が名指ししたリポジトリを見る。"""
    if not core.gone_keys():
        return None
    return gone_at([Path.cwd(), *_named_dirs(argv)], os.environ)


def gone_item(one: core.GoneValue, env: Mapping[str, str]) -> dict[str, Any]:
    """書いてある、公開の設定から外したキー（#7719）。値は使わない。"""
    row, wrote = one.gone, one.written
    return {
        **{"kind": "gone-setting", "key": row.definition.key, "scope": wrote.scope, "path": wrote.path},
        **{"value": secret_lines.masked_value(wrote.value), "reason": row.reason},
        **({} if row.then is None else {"then": row.then}),
        "next": gone_step(one, env),
    }


def still_unknown(unknown: list[core.Unused], left: list[core.GoneValue]) -> list[core.Unused]:
    """知らないキーのうち、外したキーとして返すもの（`left`）と、それを入れた区分を除いたもの。"""
    names = {(one.written.scope, one.gone.definition.key) for one in left}
    return [u for u in unknown if not any(s == u.written.scope and f"{key}.".startswith(f"{u.written.value}.") for s, key in names)]


def _written_items(opened: core.Settings, scope: str) -> list[dict[str, Any]]:
    """スコープ `scope` に書いてある値だけ。既定のスコープは、既定の値を持つキーの全部。"""
    out = []
    for found in core.definitions().values():
        rows = opened.written(found) if scope != core.DEFAULT else [core.Written(scope, core.default_of(found), None)]
        for one in rows:
            if one.scope == scope and one.value is not None:
                path = {} if one.path is None else {"path": one.path}
                out.append(
                    {"kind": "setting", "key": found.key, "value": one.value, "scope": scope, **path, "pending": found.rules.pending}
                )
    return out


def schema(name: Optional[str] = None) -> dict[str, Any]:
    """キーの定義の一覧。`name`（キーの名前か区分）があれば、当たるキーだけ。"""
    try:
        found = core.definitions().values() if name is None else core.definitions_of(name)
    except core.SettingsError as exc:
        return result.stopped(TOOL, "invalid", str(exc))
    items = [_definition_item(one) for one in found]
    return result.result(TOOL, result.OK, f"設定のキーは {len(items)} 個", items, stamp())


def value_list(root: Path, scope: Optional[str]) -> dict[str, Any]:
    """効いている値の一覧。`scope` があれば、そのスコープに書いてある値の一覧。"""
    try:
        opened = opened_at(root)
        if scope is None:
            items = [value_item(opened.resolve(key)) for key in core.definitions()]
        else:
            items = _written_items(opened, scope)
        left = [one for one in opened.gone() if scope in (None, one.written.scope)]
        unknown = [unknown_item(u) for u in still_unknown(opened.unknown(), left) if scope in (None, u.written.scope)]
        retired = [unknown_item(u) for u in opened.retired()] if scope is None else []
        metrics = {**stamp(), "revisions": opened.revisions, "copied": opened.copied()}
    except core.SettingsError as exc:
        return result.stopped(TOOL, "invalid", str(exc))
    note = f"。公開の設定から外したキーが {len(left)} 個書いてあり、使わない（消し方は items の next）" if left else ""
    note += f"。知らないキーが {len(unknown)} 個ある" if unknown else ""
    if retired:
        note += f"。廃止したコンテナのスコープに {len(retired)} 個の値があり、使わない（{RETIRED_GUIDE}）"
    return result.result(
        TOOL,
        result.OK,
        f"設定の値は {len(items)} 個{note}",
        [*items, *[gone_item(one, os.environ) for one in left], *unknown, *retired],
        metrics,
    )


def got(root: Path, key: str) -> dict[str, Any]:
    """1 つのキーの値と出どころ。"""
    try:
        opened = opened_at(root)
        found = opened.resolve(key)
    except core.SettingsError as exc:
        return result.stopped(TOOL, "invalid", str(exc))
    unread = found.definition.rules.pending and found.scope != core.LAUNCH
    note = "。この値を使う側は、まだこの設定を読まない" if unread else ""
    summary = f"{key} は {found.scope} の値が効く{note}"
    return result.result(TOOL, result.OK, summary, [value_item(found)], {**stamp(), "revisions": opened.revisions})
