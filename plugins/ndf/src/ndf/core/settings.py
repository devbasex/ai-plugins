"""設定のスコープごとの値から、キーごとに 1 つの値を解く（#6247。設計は docs/ndf/detail/settings.md）。

キーの定義は設定のスキーマ（`contracts/schemas/ndf-settings/`）のそのキーの所にあり、スコープ・重ね方などは注釈 `x-ndf` が持つ。
キーの名前は `<設定ファイルの名前>.<ファイルの中の位置>`（`worktree.disk.free_floor_gib` など）で、`settings.json` のキーだけは
ファイルの名前を付けない（`relay.context_limit` など）。hook からも読めるよう、標準ライブラリだけに依存する。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple, Optional, TypeVar

from ndf import identity, place_paths, values
from ndf.adapters import git_layout

# 設定のスコープ。後ろほど優先する
DEFAULT, USER, PC, REPO, LOCAL, LAUNCH = "default", "user", "pc", "repo", "local", "launch"
HOST_SCOPES = (USER, PC)
# 廃止したコンテナのスコープ（#6435）。コンテナはセッションに紐づいて短命なので、コンテナごとに設定を持たない。
# 残っている `container.json` の値は使わず、`retired` が案内する
CONTAINER = "container"
SCOPES = (DEFAULT, *HOST_SCOPES, REPO, LOCAL, LAUNCH)
# 重ね方
OVERRIDE, DEEP, MIN, MAX, PC_FIRST = "override", "deep", "min", "max", "pc_first"
# 区分
NORMAL, GUARD, COMMAND = "normal", "guard", "command"
# 使わなかった理由
OVERRIDDEN, NOT_ALLOWED, INVALID, UNKNOWN, REMOVED = "overridden", "scope_not_allowed", "invalid", "unknown_key", "removed"
RETIRED = "scope_retired"  # 廃止したスコープに残っている値
LARGER, SMALLER = "larger", "smaller"  # 小さい方・大きい方で比べて負けた値
# スコープを持つ新しいキーのファイル。ユーザー・所有PC のファイルも、このファイルのバージョンの決まりを使う
SHARED_FILE = place_paths.name_in_place("scoped-settings")
# リポジトリの設定の保存先（`.ndf`）
SETTINGS_DIR = identity.FIXED_WORDS["ndf_settings_dir"]
# Docker と Podman がコンテナの中に置く目印のファイル。どれかがあればコンテナの中とみなす
CONTAINER_MARKERS = (Path("/.dockerenv"), Path("/run/.containerenv"))
# 通知の宛て先とメンションのキーの接頭辞（値を環境変数の名前で受け渡す。`notify_env`）
NOTIFY_KEYS = "notify."
# 既定をマシンの CPU とメモリから決めるキーの、`default_from` の表の名前（`machine-capacity#max_runs` など）
MACHINE = "machine-capacity"
# 表の名前 → 値を求める関数。`ndf.testing.capacity` が読まれたときに `MACHINE` を登録する。この部品は hook からも読まれ、マシンの値を測る
# 依存（psutil）を import できないためである。登録が無ければ、そのキーの既定は None になる
COMPUTED: dict[str, Callable[[], Mapping[str, Any]]] = {}
# フィーチャートグルの区分（キーは `features.<名前>`。#6691）と、起動ごとの値を読む環境変数の名前の接頭辞（後ろは名前の大文字）
FEATURES = "features"
FEATURE_ENV = "NDF_FEATURE_"
# 目印を作らない実行環境で、起動する側がコンテナの中だと知らせる環境変数（値 1）
CONTAINER_ENV = identity.env_name("in-container")
# キーに数えない最上位の項目（`copied` はユーザーと所有PC のコピーの出どころ）
COPIED = "copied"
# リポジトリの流してよい範囲のキー。`ndf supervisor` と棚卸しが読む
ISSUE_SCOPE = "queue.scope"
# 計画の対象を担当者で絞るかのキー（#7113）
ISSUE_ASSIGNEE = "queue.assignee"
# 知らないキーの誤りの文に示す、名前の近いキーの数
NEAR_KEYS = 3
# 一覧の項目の中のキーを指す、キーの名前のマーカー（`deploy_environments[].approval`）
EACH = "[]"
META = ("version", "$schema", COPIED)
# hook の読み方で読めなかった設定の理由（理由 → None。同じ理由は 1 つにまとめる）。hook の計測の記録へ渡す（`take_unread`）
_UNREAD: dict[str, None] = {}
_T = TypeVar("_T")
_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
    "array": (list,),
    "object": (dict,),
    "null": (type(None),),
}


class SettingsError(Exception):
    """設定を読めない・バージョンを知らない・値の形が違う・キーを知らない。既定へ倒さずに止まる。"""


# 注釈 `x-ndf` のうち、人へ見せる説明だけの項目に付けるマーカー
_EXPLAINS_ONLY = {"explains": True}


@dataclass(frozen=True)
class Rules:
    """注釈 `x-ndf`。書かないときの値は、スコープを持つ前と同じ動き（リポジトリだけに置ける上書きのキー）になる。"""

    scopes: tuple[str, ...] = (REPO,)
    merge: str = OVERRIDE
    applies: str = "step"
    class_: str = NORMAL
    writer: Optional[str] = None
    unit: Optional[str] = None
    description_en: Optional[str] = None
    since: Optional[str] = None
    env: Optional[str] = None
    removed_env: Optional[str] = None  # 消した環境変数。残っていても使わず、`removed` として返す
    default_from: Optional[str] = None
    pending: bool = False  # 値を使う側を、まだこの設定へ移していない
    on_since: Optional[str] = None  # フィーチャートグルの既定を On にしたバージョン。Off の間は None
    issue: Optional[int] = None  # フィーチャートグルを入れた Issue の番号
    trouble: Optional[str] = field(default=None, metadata=_EXPLAINS_ONLY)  # この設定が効く困りごと（#7649）
    choices: Optional[Mapping[str, str]] = field(default=None, metadata=_EXPLAINS_ONLY)  # 値（`choice_name` の形）→ その値の意味（#7649）
    public: Optional[str] = field(default=None, metadata=_EXPLAINS_ONLY)  # 公開の設定に置く理由の種類（#7719）
    decider: Optional[str] = field(default=None, metadata=_EXPLAINS_ONLY)  # 守りの区分でなくても人が決めるキーに `human` を書く（#7718）
    no_decision: Optional[str] = field(default=None, metadata=_EXPLAINS_ONLY)  # だれも決めなくてよい理由（#7718）


# 注釈 `x-ndf` のうち、人へ見せる説明だけの項目の名前。これだけを持つ項目は、1 つのキーとして分けない（#7649）
EXPLAINS = frozenset(f.name for f in fields(Rules) if f.metadata)


@dataclass(frozen=True)
class Definition:
    """キー 1 つの定義。`file` は `.ndf/` の中のファイルの名前、`pointer` はその中の位置、`apart` は下の位置のうち別のキーとして扱うもの。"""

    key: str
    file: str
    pointer: tuple[str, ...]
    from_main: bool
    schema: dict[str, Any]
    rules: Rules
    apart: tuple[str, ...] = ()

    @property
    def settable(self) -> bool:
        """`ndf settings set` で書いてよいキーか。"""
        return self.rules.class_ != COMMAND and self.rules.writer is None and not self.rules.pending

    @property
    def is_feature(self) -> bool:
        """フィーチャートグルか。"""
        return self.key.startswith(f"{FEATURES}.")

    @property
    def env(self) -> Optional[str]:
        """起動ごとの値を読む環境変数の名前。フィーチャートグルでは、キーの名前から作る。"""
        return FEATURE_ENV + self.pointer[-1].upper() if self.is_feature else self.rules.env


class Written(NamedTuple):
    """1 つのスコープに書いてある値。`path` はファイル（起動ごとでは環境変数の名前、既定では None）。"""

    scope: str
    value: Any
    path: Optional[str]


class Unused(NamedTuple):
    written: Written
    reason: str


class GoneKey(NamedTuple):
    """公開の設定から外したキー（#7719）。`reason` は外した理由の種類、`then` は外した時点の既定（無かったキーでは None）。"""

    definition: Definition
    reason: str
    then: Any


class GoneValue(NamedTuple):
    """外したキーが書いてある所。`root` は、ファイルが属する作業場所かメインディレクトリ（ユーザー・所有PC では None）。"""

    gone: GoneKey
    written: Written
    root: Optional[Path]


@dataclass(frozen=True)
class Resolved:
    """解いた値。`merged` は、重ねて 1 つの値にしたスコープ（優先の低い順。1 つだけなら空）。"""

    definition: Definition
    value: Any
    scope: str
    path: Optional[str]
    unused: tuple[Unused, ...] = ()
    merged: tuple[str, ...] = ()


# --- キーの定義 ---


def _read_contract(rel: str) -> Any:
    return json.loads((place_paths.CONTRACTS_DIR / f"{rel}.json").read_text(encoding="utf-8"))


def _rules(raw: Mapping[str, Any]) -> Rules:
    given = {"class_" if k == "class" else k: tuple(v) if k == "scopes" else v for k, v in raw.items()}
    return Rules(**given)


def _ref_merged(node: dict[str, Any], defs: Mapping[str, Any]) -> dict[str, Any]:
    """`$ref` を持つ項目を、参照先と重ねた定義。"""
    if "$ref" not in node:
        return node
    return {**defs[node["$ref"].rpartition("/")[2]], **{k: v for k, v in node.items() if k != "$ref"}}


def _keys_in(
    node: dict[str, Any], defs: dict[str, Any], at: tuple[str, ...]
) -> Iterator[tuple[tuple[str, ...], dict[str, Any], tuple[str, ...]]]:
    """スキーマのキーの（位置, 定義, 別のキーとして扱う下の位置）。注釈 `x-ndf` を持つ項目と、下のキーを持たない項目が 1 つのキーになる。"""
    node = _ref_merged(node, defs)
    props = node["properties"] if "properties" in node else {}
    if at and ("x-ndf" in node or "properties" not in node):
        apart = {name: sub for name, sub in props.items() if "x-ndf" in sub and not EXPLAINS.issuperset(sub["x-ndf"])}
        yield at, node, tuple(apart)
        props = apart
    for name, sub in props.items():
        if at or name not in META:
            yield from _keys_in(sub, defs, (*at, name))


@cache
def _declared() -> dict[str, tuple[dict[str, Any], tuple[str, ...]]]:
    """リポジトリの設定のファイルの名前→（スキーマ, メインディレクトリから読む最上位のキー）。"""
    rows = _read_contract("domains/ndf-files")["rows"]
    found = [
        r
        for r in rows
        if r["kind"] == "ndf_settings" and r["tracked"] and place_paths.rel(r["location"]) == SETTINGS_DIR and r["path"].endswith(".json")
    ]
    return {
        r["path"]: (_read_contract(f"schemas/ndf-settings/{r['id']}.schema"), tuple(r["main_keys"]) if "main_keys" in r else ())
        for r in found
    }


def key_prefix(file: str) -> tuple[str, ...]:
    """設定のファイル `file` のキーの名前の接頭辞。`settings.json` のキーには付けない。"""
    return () if file == SHARED_FILE else (file.removesuffix(".json"),)


@cache
def definitions() -> dict[str, Definition]:
    """この NDF が知る全部のキー（キーの名前の順）。"""
    out = {}
    for file, (schema, main_keys) in _declared().items():
        prefix = key_prefix(file)
        defs = schema["$defs"] if "$defs" in schema else {}
        for at, node, apart in _keys_in(schema, defs, ()):
            key = ".".join((*prefix, *at))
            out[key] = Definition(key, file, at, at[0] in main_keys, node, _rules(node["x-ndf"]) if "x-ndf" in node else Rules(), apart)
    return dict(sorted(out.items()))


@cache
def _sub_keys() -> dict[str, Definition]:
    """専用のコマンドだけが書くキー（`writer`）の下の項目（キーの名前の順。#7649）。値は上のキーに含まれるので `definitions` には数えず、
    定義だけを返す。一覧の項目の中は、名前に `EACH` を付ける。"""
    out: dict[str, Definition] = {}

    def walk(top: Definition, node: dict[str, Any], defs: Mapping[str, Any], at: tuple[str, ...]) -> None:
        for name, raw in node["properties"].items() if "properties" in node else ():
            sub, here = _ref_merged(raw, defs), (*at, name)
            each = _ref_merged(sub["items"], defs) if "items" in sub else {}
            notes = sub["x-ndf"] if "x-ndf" in sub else {}
            rules = replace(top.rules, trouble=notes.get("trouble"), choices=notes.get("choices"))
            key = ".".join((top.key, *here))
            out[key] = Definition(key, top.file, (*top.pointer, *here), top.from_main, sub, rules)
            walk(top, sub, defs, here)
            walk(top, each, defs, (*at, f"{name}{EACH}"))

    for found in definitions().values():
        if found.rules.writer is not None:
            schema = _declared()[found.file][0]
            walk(found, found.schema, schema["$defs"] if "$defs" in schema else {}, ())
    return dict(sorted(out.items()))


@cache
def _rename_rows() -> list[dict[str, Any]]:
    return _read_contract(values.SETTINGS_RENAMES_TABLE.removesuffix(".json"))["rows"]


def gone_keys() -> dict[str, GoneKey]:
    """外したキーの名前 → 外したキー（改名表の、理由 `reason` を持つ行。#7719）。

    hook も読むので、`jsonschema` に依存する `ndf.contracts.settings_renames` を通さない。どのスコープに書いてあっても見つける。"""
    out = {}
    for row in _rename_rows():
        if "reason" not in row:
            continue
        file, at = place_paths.name_in_place(row["file"]), tuple(row["old"].removeprefix("/").split("/"))
        key = ".".join((*key_prefix(file), *at))
        rules = Rules(scopes=(*HOST_SCOPES, REPO, LOCAL))
        found = Definition(key, file, at, at[0] in _declared()[file][1], {}, rules)
        out[key] = GoneKey(found, row["reason"], row.get("then"))
    return out


def choice_name(value: Any) -> str:
    """値 `value` の、注釈 `choices` での名前（真偽の値は `true`・`false`）。"""
    return value if isinstance(value, str) else json.dumps(value)


def choices_of(key: str) -> Mapping[str, str]:
    """キー `key`（専用のコマンドが書くキーの下の項目も）の、値ごとの意味。説明の無いキーなら `SettingsError`。"""
    found = _sub_keys()[key] if key in _sub_keys() else definition(key)
    if found.rules.choices is None:
        raise SettingsError(f"{key} に、値ごとの意味（x-ndf の choices）が無い")
    return found.rules.choices


def _in_section(section: str) -> list[Definition]:
    """区分（キーの名前の最初の `.` の前）が `section` のキー。"""
    return [d for key, d in definitions().items() if key.partition(".")[0] == section]


def _unknown_key(name: str) -> SettingsError:
    """知らないキーの誤り。名前の近い順に数件（同じ区分があればその中から）と、絞った定義を読むコマンドを示す。"""
    import difflib  # noqa: PLC0415 hook も読む部品なので、誤りのときだけ読む

    names = [d.key for d in _in_section(name.partition(".")[0])] or list(definitions())
    near = difflib.get_close_matches(name, names, n=NEAR_KEYS, cutoff=0)
    return SettingsError(
        f"知らないキー: {name}。近いキーは {'・'.join(near)}。"
        f"キーの定義は `ndf settings schema {near[0]}`、同じ区分の全部は `ndf settings schema {near[0].partition('.')[0]}` が返す"
    )


def definition(key: str) -> Definition:
    found = definitions().get(key)
    if found is None:
        raise _unknown_key(key)
    return found


def definitions_of(name: str) -> list[Definition]:
    """キーの名前ならその 1 件、区分ならその区分のキーの全部。専用のコマンドが書くキーなら、その下の項目も続ける（#7649）。"""
    parts = [d for key, d in _sub_keys().items() if key == name or key.startswith((f"{name}.", f"{name}{EACH}."))]
    if name in _sub_keys():
        return parts
    return _in_section(name) or [definition(name), *parts]


def default_of(found: Definition) -> Any:
    """既定の値。`default_from`（`<contracts の表>#<位置>`）があればその値、無ければスキーマの `default`。どちらも無ければ None。

    表が `machine-capacity` なら、この作業マシンの CPU とメモリから決めた値（`COMPUTED`）。"""
    source = found.rules.default_from
    if source is None:
        return found.schema.get("default")
    table, _, at = source.partition("#")
    if table == "workflow/run":
        return _workflow_value(at.format(parent=found.pointer[-2]).split("."))
    if table == MACHINE:
        return COMPUTED[table]()[at] if table in COMPUTED else None
    return _read_contract(table)[at]


@cache
def _modes() -> tuple[dict[str, Any], ...]:
    """`ndf run` の工程の定義（モードごと）。`steps` は直す工程（`repair`）も含めた、工程の名前 → 定義にする。"""
    folder = place_paths.CONTRACTS_DIR / "workflow" / "run"
    found = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]
    return tuple({**m, "steps": {**{s["id"]: s for s in m["steps"]}, **m["repair"]}} for m in found if "steps" in m)


def _workflow_value(at: list[str]) -> Any:
    """工程の定義の値。どのモードも同じ値なので（テストが確かめる）、その位置を持つ最初のモードから読む。"""
    for mode in _modes():
        present, value = value_at(mode, at)
        if present:
            return value
    raise KeyError(".".join(at))


# --- 値の形 ---


def shape_error(value: Any, schema: Mapping[str, Any]) -> Optional[str]:
    """型・選べる値・範囲・形（`pattern`）・配列の要素に合わなければその説明。スキーマの全体では確かめない（書くときに確かめる）。"""
    if (wrong := _type_error(value, schema.get("type"))) is not None:
        return wrong
    if "enum" in schema and value not in schema["enum"]:
        return f"選べる値は {'・'.join(map(str, schema['enum']))}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _range_error(value, schema)
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        return f"形が {schema['pattern']} に合わない"
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return next((e for e in (shape_error(v, schema["items"]) for v in value) if e is not None), None)
    return None


def value_errors(value: Any, found: Definition) -> list[str]:
    """値がキーのスキーマの全体に合わない所（`<場所>: <理由>`）。空なら合う。hook は jsonschema を読めないので、ここで読む。"""
    from jsonschema import Draft202012Validator

    from ndf import contracts

    schema = file_schema(found.file)
    node = {**found.schema, "$defs": schema["$defs"]} if "$defs" in schema else found.schema
    errors = contracts.validator_errors(Draft202012Validator(node), value)
    wrong = shape_error(value, found.schema)
    return errors if wrong is None or errors else [wrong]


def _type_error(value: Any, kind: Any) -> Optional[str]:
    """型が合わなければその説明。型を 1 つに決めていないキーは確かめない。真偽値は boolean の型にだけ合う。"""
    if not isinstance(kind, str):
        return None
    fits = isinstance(value, _TYPES[kind]) and (kind == "boolean" or not isinstance(value, bool))
    return None if fits else f"型が {kind} でない"


def _range_error(value: float, schema: Mapping[str, Any]) -> Optional[str]:
    low, above = schema.get("minimum"), schema.get("exclusiveMinimum")
    high, below = schema.get("maximum"), schema.get("exclusiveMaximum")
    if (low is not None and value < low) or (above is not None and value <= above):
        return f"{low} 以上でない" if low is not None else f"{above} より大きくない"
    if (high is not None and value > high) or (below is not None and value >= below):
        return f"{high} 以下でない" if high is not None else f"{below} より小さくない"
    return None


# --- 値を解く ---


def scope_dir(env: Mapping[str, str]) -> Path:
    """ユーザー・所有PC の設定の保存先（`${XDG_CONFIG_HOME:-~/.config}/ndf/settings`）。"""
    base = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else Path.home() / ".config"
    return base / f"{identity.FINAL_NAME}/settings"


def in_container(env: Mapping[str, str]) -> bool:
    """コンテナの中か（目印のファイルがあるか、`NDF_IN_CONTAINER=1`）。"""
    return env.get(CONTAINER_ENV) == "1" or any(marker.exists() for marker in CONTAINER_MARKERS)


def retired_path(env: Mapping[str, str]) -> Path:
    """廃止したコンテナのスコープのファイル。"""
    return scope_dir(env) / f"{CONTAINER}.json"


def revision_of(raw: bytes) -> str:
    """ファイルの中身のハッシュ（SHA-256）。`list` が返し、書くときの `--if-revision` と比べる。"""
    return hashlib.sha256(raw).hexdigest()


def file_schema(file: str) -> dict[str, Any]:
    """リポジトリの設定のファイル `file`（`settings.json` など）のスキーマ。"""
    return _declared()[file][0]


def value_at(data: Any, at: Sequence[str]) -> tuple[bool, Any]:
    """`data` の位置 `at` の（有無, 値）。途中がオブジェクトでなければ `SettingsError`。"""
    for depth, name in enumerate(at):
        if not isinstance(data, dict):
            raise SettingsError(f"{'.'.join(at[:depth])} がオブジェクトでない")
        if name not in data:
            return False, None
        data = data[name]
    return True, data


def _deep(base: Any, over: Any) -> Any:
    """オブジェクトは下のキーごとに重ね、ほかの値（配列を含む）は置き換える。"""
    if not (isinstance(base, dict) and isinstance(over, dict)):
        return over
    return {**base, **{k: _deep(base[k], v) if k in base else v for k, v in over.items()}}


def _settle_deep(found: Definition, usable: list[Written], base: list[Written]) -> Resolved:
    """オブジェクトをキーごとに重ねた値。重ねたスコープは 2 つ以上のときだけ並べる。"""
    value = usable[0].value
    for one in usable[1:]:
        value = _deep(value, one.value)
    top = usable[-1]
    scopes = tuple(w.scope for w in usable) if len(usable) > 1 else ()
    return Resolved(found, value, top.scope, top.path, tuple(Unused(w, OVERRIDDEN) for w in base), scopes)


def _winner(found: Definition, usable: list[Written]) -> tuple[Written, str]:
    """重ね方で 1 つを選んだ値と、ほかの値が比べて負けた理由。"""
    how = found.rules.merge
    if how == PC_FIRST:
        return next((w for w in usable if w.scope == PC), usable[-1]), OVERRIDDEN
    if how in (MIN, MAX):
        pick, lost = (min, LARGER) if how == MIN else (max, SMALLER)
        order = found.schema.get("enum")  # 選べる値を並べたキーは、並びの前ほど小さい
        return pick(reversed(usable), key=lambda w: w.value if order is None else order.index(w.value)), lost
    return usable[-1], OVERRIDDEN


def settle(found: Definition, usable: list[Written]) -> Resolved:
    """置けるスコープに書かれた値（優先の低い順）を、重ね方で 1 つの値にする。既定は、どこにも書いていないときだけ使う。"""
    default = default_of(found)
    base = [] if default is None else [Written(DEFAULT, default, None)]
    if not usable:
        return Resolved(found, default, DEFAULT, None)
    if found.rules.merge == DEEP:
        return _settle_deep(found, usable, base)
    top, lost = _winner(found, usable)
    # 効いた値と同じ値は、比べてではなく優先の順で負けている
    rest = [Unused(w, OVERRIDDEN if w.value == top.value else lost) for w in reversed(usable) if w is not top]
    return Resolved(found, top.value, top.scope, top.path, (*rest, *(Unused(w, OVERRIDDEN) for w in base)))


def own_value(data: Mapping[str, Any], found: Definition, at: Sequence[str]) -> tuple[bool, Any]:
    """ファイルの中身 `data` の位置 `at` にある、キー `found` の（有無, 値）。別のキーとして扱う下の位置（`apart`）は除く。"""
    present, value = value_at(data, at)
    if present and isinstance(value, dict) and found.apart:
        value = {k: v for k, v in value.items() if k not in found.apart}
        present = bool(value)
    return present, value


@dataclass
class Settings:
    """1 つの場所から見た設定。`top` は作業場所の根、`main` はメインディレクトリ（リポジトリの外ではどちらも None）。

    読んだファイルは覚えるので、書き換えを読むには作り直す。
    """

    top: Optional[Path]
    main: Optional[Path]
    env: Mapping[str, str]
    _files: dict[Path, Optional[dict[str, Any]]] = field(default_factory=dict)
    # スコープ → 読んだファイルの表示のパス → 中身の SHA-256
    revisions: dict[str, dict[str, str]] = field(default_factory=dict)

    def resolve(self, key: str) -> Resolved:
        """キーの値・決めたスコープ・使わなかった値。"""
        found = definition(key)
        usable, unused = [], []
        for one in self.written(found):
            reason = None
            if one.scope not in found.rules.scopes:
                reason = NOT_ALLOWED
            elif (wrong := shape_error(one.value, found.schema)) is not None:
                if one.scope != LAUNCH:
                    raise SettingsError(f"{one.path} の {key} は形が違う（{wrong}）")
                reason = INVALID  # 環境変数は、今の読み手も形の違う値を無視する
            if reason is None:
                usable.append(one)
            else:
                unused.append(Unused(one, reason))
        removed = found.rules.removed_env
        if removed is not None and self.env.get(removed):
            unused.append(Unused(Written(LAUNCH, self.env[removed], removed), REMOVED))
        got = settle(found, usable)
        return Resolved(found, got.value, got.scope, got.path, (*got.unused, *unused), got.merged)

    def feature(self, name: str, *, in_hook: bool = False) -> bool:
        """フィーチャートグル `features.<name>` が On か。知らない名前は `SettingsError`（外したフラグを読み残したコードの誤り）。

        設定のファイルを読めなければ `SettingsError` で止まる。`in_hook` なら、操作を止めないよう既定の値を返し、理由を計測の記録へ渡す（`read_leniently`）。"""
        found = definition(f"{FEATURES}.{name}")
        if in_hook:
            return read_leniently(lambda: self.resolve(found.key).value, default_of(found))
        return self.resolve(found.key).value

    def written(self, found: Definition) -> list[Written]:
        """キーがファイルと環境変数に書いてある値（優先の低い順）。置けないスコープの値と、形の違う値も含む。"""
        out = []
        for scope in (*HOST_SCOPES, REPO, LOCAL):
            path = self._path(scope, found)
            if path is None:
                continue
            data = self._load(scope, path, SHARED_FILE if scope in HOST_SCOPES else found.file)
            if data is None:
                continue
            at = tuple(found.key.split(".")) if scope in HOST_SCOPES else found.pointer
            try:
                present, value = own_value(data, found, at)
            except SettingsError as exc:
                raise SettingsError(f"{self.shown(path)} の {exc}") from None
            if present:
                out.append(Written(scope, value, self.shown(path)))
        name = found.env
        if name is not None and self.env.get(name):
            out.append(Written(LAUNCH, _from_env(self.env[name], found.schema), name))
        return out

    def gone(self) -> list[GoneValue]:
        """書いてある、公開の設定から外したキー（優先の低いスコープから。#7719）。

        読めないファイルは飛ばす。読めないことは、そのファイルを読むコマンドが今までどおり知らせる。"""
        out = []
        rows = gone_keys().values()
        for scope in (*HOST_SCOPES, REPO, LOCAL):
            for row in rows:
                found = row.definition
                path = self._path(scope, found)
                present, value = (False, None) if path is None else self._if_readable(scope, path, found)
                if path is not None and present:
                    root = None if scope in HOST_SCOPES else path.parent.parent
                    out.append(GoneValue(row, Written(scope, value, self.shown(path)), root))
        return out

    def _if_readable(self, scope: str, path: Path, found: Definition) -> tuple[bool, Any]:
        """ファイル `path` に書いてあるキー `found` の（有無, 値）。ファイルを読めなければ、無いとする。"""
        host = scope in HOST_SCOPES
        try:
            data = self._load(scope, path, SHARED_FILE if host else found.file)
            return (False, None) if data is None else value_at(data, found.key.split(".") if host else found.pointer)
        except SettingsError:  # 読めないファイルは、それを読むコマンドが知らせる
            return False, None

    def unknown(self) -> list[Unused]:
        """ユーザー・所有PC のファイルにある、この NDF が知らないキー（`value` はキーの名前）。"""
        out = []
        for scope in HOST_SCOPES:
            path = scope_dir(self.env) / f"{scope}.json"
            data = self._load(scope, path, SHARED_FILE)
            if data is None:
                continue
            out += [Unused(Written(scope, name, self.shown(path)), UNKNOWN) for name in unknown_names(data)]
        return out

    def retired(self) -> list[Unused]:
        """廃止したコンテナのスコープのファイル（`container.json`）に残っている値のキー（`value` はキーの名前）。値は使わない。"""
        path = retired_path(self.env)
        data = self._load(CONTAINER, path, SHARED_FILE)
        if data is None:
            return []
        names = [key for key in definitions() if value_at(data, key.split("."))[0]] + unknown_names(data)
        return [Unused(Written(CONTAINER, name, self.shown(path)), RETIRED) for name in sorted(names)]

    def copied(self) -> dict[str, Any]:
        """ユーザーと所有PC のコピーの出どころ（`receive` が書く）。"""
        files = {s: self._load(s, scope_dir(self.env) / f"{s}.json", SHARED_FILE) for s in HOST_SCOPES}
        return {s: data[COPIED] for s, data in files.items() if data and COPIED in data}

    def shown(self, path: Path) -> str:
        """表示のパス。作業場所の中は根からの相対パス、ほか（worktree から見たメインディレクトリを含む）は絶対パス。"""
        if self.top is not None and path.is_relative_to(self.top):
            return path.relative_to(self.top).as_posix()
        return str(path)

    def _path(self, scope: str, found: Definition) -> Optional[Path]:
        if scope in HOST_SCOPES:
            return scope_dir(self.env) / f"{scope}.json"
        if self.top is None or self.main is None:
            return None
        if scope == LOCAL:
            return self.main / SETTINGS_DIR / f"{found.file.removesuffix('.json')}.local.json"
        return (self.main if found.from_main else self.top) / SETTINGS_DIR / found.file

    def _load(self, scope: str, path: Path, file: str) -> Optional[dict[str, Any]]:
        """ファイルの中身。無ければ None（そのスコープに値が無い）。読めない・バージョンを知らなければ `SettingsError`。"""
        if path in self._files:
            return self._files[path]
        data = None
        try:
            raw: Optional[bytes] = path.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError as exc:
            raise SettingsError(f"{self.shown(path)} が読めない（{exc}）") from exc
        if raw is not None:
            data = self._parse(raw, path, file, required=scope != LOCAL)
            self.revisions.setdefault(scope, {})[self.shown(path)] = revision_of(raw)
        self._files[path] = data
        return data

    def _parse(self, raw: bytes, path: Path, file: str, *, required: bool) -> dict[str, Any]:
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise SettingsError(f"{self.shown(path)} を JSON として読めない: {exc}") from exc
        if not isinstance(data, dict):
            raise SettingsError(f"{self.shown(path)} の最上位がオブジェクトでない")
        schema = file_schema(file)
        rule = schema["properties"].get("version")
        need = "version" in data or (required and "required" in schema and "version" in schema["required"])
        if rule is not None and need and data.get("version") not in rule["enum"]:
            raise SettingsError(f"{self.shown(path)} の version {data.get('version')!r} を知らない（読めるのは {rule['enum']}）")
        return data


def read_leniently(read: Callable[[], _T], fallback: _T) -> _T:
    """hook の読み方: `read` が設定のファイルを読めなければ（`SettingsError`）止めずに `fallback` を返し、読めなかったファイルと
    理由を覚える（docs/ndf/detail/settings.md の異常系の表）。覚えた理由は hook が計測の記録へ渡す（`take_unread`）。"""
    try:
        return read()
    except SettingsError as exc:
        _UNREAD[str(exc)] = None
        return fallback


def take_unread() -> list[str]:
    """`read_leniently` が覚えた、読めなかった設定の理由（覚えた順）。返した理由は忘れる。"""
    got = list(_UNREAD)
    _UNREAD.clear()
    return got


def _checkout_of(cwd: Optional[Path]) -> Optional[Path]:
    """`cwd` を含む作業場所の根（`.git` のある所）。リポジトリの外なら None。"""
    here = None if cwd is None else Path(os.path.realpath(cwd))
    return next((b for b in ((here, *here.parents) if here is not None else ()) if (b / ".git").exists()), None)


def gone_from(cwd: Optional[Path], env: Mapping[str, str]) -> list[GoneValue]:
    """`cwd` を含む作業場所・そのメインディレクトリの個人設定・ユーザー・所有PC に書いてある、外したキー（git を起動しない。#7719）。"""
    if not gone_keys():
        return []
    base = _checkout_of(cwd)
    main = None if base is None else git_layout.main_of(base) or base
    return Settings(base, main, env).gone()


def opened_from(cwd: Optional[Path], env: Mapping[str, str]) -> Settings:
    """`cwd` を含むリポジトリのメインディレクトリから見た設定（git を起動しない）。

    リポジトリと個人設定はメインディレクトリから読むので、リポジトリだけに置けるキーを作業場所ごとに変える読み手には使わない。
    `cwd` が None・リポジトリの外・メインディレクトリを求められなければ、ユーザー・所有PC と環境変数だけの設定。"""
    base = _checkout_of(cwd)
    main = git_layout.main_of(base) if base is not None else None
    return Settings(main, main, env) if main is not None else Settings(None, None, env)


def notify_env(cwd: Optional[Path], env: Mapping[str, str]) -> dict[str, str]:
    """`env` の写しに、`cwd` から見た設定の通知の宛て先とメンション（`notify.*`）を、そのキーの環境変数の名前で重ねる。

    宛て先を環境変数（`SLACK_CHANNEL_ID` など）で受け渡す読み手が、ほかのスコープに書いた値も同じ名前で読めるようにする。
    環境変数はスコープの中で最も優先するので、`env` にある値はそのまま残る。値の無いキーは重ねない。設定のファイルが読めなければ `SettingsError`。"""
    opened = opened_from(cwd, env)
    out = dict(env)
    for key, found in definitions().items():
        name = found.env
        if key.startswith(NOTIFY_KEYS) and name is not None:
            value = opened.resolve(key).value
            if value is not None:
                out[name] = str(value)
    return out


def _from_env(raw: str, schema: Mapping[str, Any]) -> Any:
    """環境変数の値。文字列のキーならそのまま、真偽のキーなら 0 と 1 も、ほかは JSON として読む。読めなければ文字列のまま返し、形の確かめで落とす。"""
    if schema.get("type") == "string":
        return raw
    if schema.get("type") == "boolean" and raw in ("0", "1"):
        return raw == "1"
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def unknown_names(data: Mapping[str, Any]) -> list[str]:
    """ユーザー・所有PC の形のファイルの中身にある、この NDF が知らないキーの名前。"""
    known = [tuple(key.split(".")) for key in definitions()]
    return _names_unknown({k: v for k, v in data.items() if k not in META}, (), known)


def _names_unknown(data: Mapping[str, Any], at: tuple[str, ...], known: list[tuple[str, ...]]) -> list[str]:
    out = []
    for name, value in data.items():
        here = (*at, name)
        if here in known:
            continue
        below = [k for k in known if k[: len(here)] == here]
        # フィーチャートグルは、この NDF に 1 つも無くても、フラグごとに並べる
        if isinstance(value, dict) and (below or here == (FEATURES,)):
            out += _names_unknown(value, here, below)
        elif not below:
            out.append(".".join(here))
    return out
