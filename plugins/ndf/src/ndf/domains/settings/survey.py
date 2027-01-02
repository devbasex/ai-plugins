"""設定の調べ（#7909。設計は issues/7718/design.md の「見つけること」）: 設定の不備・開発の状況との食い違い・前提の変化を見つける。

定義はコントラクトから読み、設定の値・決定の記録・リポジトリの事実は呼び手が `Given` で渡す。ここは設定のファイルも git も GitHub も読まず、
AI も呼ばない。事実の名前と食い違いの規則は `contracts/data/setting-mismatches.json` が持つ。読んで渡すのは
`ndf.domains.settings.findings` である。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from jsonschema import Draft202012Validator, ValidationError

from ndf import contracts
from ndf.adapters import paths
from ndf.contracts import settings_renames
from ndf.core import setting_decisions as core
from ndf.core import settings, upgrades

TABLE = "data/setting-mismatches.json"
# 見つけたことの種類。`survey_settings` が返す順
MISMATCH = "state_mismatch"  # 開発の状況との食い違い
OLD_KEY, GONE_KEY, UNKNOWN_KEY = "old_key", "gone_key", settings.UNKNOWN  # 改名した旧いキー・公開の設定から外したキー・知らないキー
INVALID = settings.INVALID  # 値の誤り
UNRECORDED = "unrecorded_value"  # 今の値が、記録の値と違う
REVIEW = "changed_premise"  # 決めたときの前提か定義が変わった
UNFINISHED = "unfinished"  # 途中で終わった設定
UNDECIDED = core.UNDECIDED  # 決定の記録が無い（新しいキーと決め忘れ）
# 残っている対応の項目（`UNFINISHED`）の、根拠の名前。値は項目の ID
OPEN_ITEM = "残っている対応の項目"
KINDS = (MISMATCH, OLD_KEY, GONE_KEY, UNKNOWN_KEY, INVALID, UNRECORDED, REVIEW, UNFINISHED, UNDECIDED)
# 前提に残す値: 跡が無い・ある
NONE, SOME = "none", "some"
_PRESENCE = "presence"
# まだ無いファイルの名前に先回りして当てるパターンの始まり（`**/.env*` など）。当たるファイルが無くても誤りとしない
_ANYWHERE = "**/"


class Fact(Protocol):
    """リポジトリの事実 1 つ（`ndf.domains.project.phase_facts.Fact`）。`read` が偽なら読めなかった。"""

    @property
    def value(self) -> Any: ...
    @property
    def read(self) -> bool: ...


class Evidence(NamedTuple):
    """根拠 1 つ: 見たものの名前・その値・見つけた場所。"""

    name: str
    value: Any
    where: str


class Finding(NamedTuple):
    """見つけたこと 1 件。`keys` は当たったキー（知らないキーと旧いキーでは、書いてある名前）。`facts` は、食い違いで設定と比べた事実の、前提の名前 → 今の値。"""

    kind: str
    keys: tuple[str, ...]
    text: str
    evidence: tuple[Evidence, ...] = ()
    facts: Mapping[str, Any] = {}


@dataclass(frozen=True)
class Given:
    """調べる材料。どれも呼び手が読んで渡す。

    `now` は調べるキーと今の値（`decisions.Survey.now`）、`rows` は決定の記録、`elsewhere` は記録の外に残る決定、`files` は `.ndf/` のファイルの
    名前 → 中身、`gone`・`unknown` はユーザー・所有PC・個人設定に残るキー（`settings.Settings` の同じ名前の関数）、`open_items` は残っている対応の
    項目、`questions` は質問 → 属するキー、`tracked` はリポジトリのファイル（読めなければ None）、`repo_exists` はリポジトリがあるか（分からなければ None）。"""

    now: Mapping[str, core.Now]
    rows: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    elsewhere: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    files: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    facts: Mapping[str, Fact] = field(default_factory=dict)
    gone: Sequence[settings.GoneValue] = ()
    unknown: Sequence[settings.Unused] = ()
    open_items: Sequence[upgrades.Item] = ()
    questions: Mapping[str, Collection[str]] = field(default_factory=dict)
    tracked: Optional[Collection[str]] = None
    repo_exists: Callable[[str], Optional[bool]] = lambda name: None


def survey_settings(given: Given) -> list[Finding]:
    """見つけたことの全部（種類の順）。"""
    recorded = [name for row in given.rows.values() for name in row[core.PREMISES]]
    values = {**premise_values(given.facts), **_setting_values(given), **path_premises(recorded, given.tracked)}
    judged = _states_of_keys(given, values)
    looked = {one.key for one in judged}
    old = list(_old_keys(given))
    found = [
        *_state_mismatches(given, values, looked),
        *old,
        *_file_errors(given, {key for one in old for key in one.keys}),
        *_wrong_names(given, looked),
        *_changed_decisions(judged, values),
        *_half_done(given, judged),
    ]
    seen = {key for one in found if one.kind in (INVALID, UNFINISHED) for key in one.keys}
    found += [_broken_value(key, given.now[key]) for key in given.now if given.now[key].broken and key not in seen]
    return sorted(found, key=lambda one: KINDS.index(one.kind))


# --- 事実と前提 ---


def premise_values(facts: Mapping[str, Fact]) -> dict[str, Any]:
    """事実から作る、設定の前提の名前 → 今の値。読めない事実があって値の決まらないものは入れない。"""
    values = {name: _coarse_value(source, facts) for name, source in _survey_table()["facts"].items()}
    return {name: value for name, value in values.items() if value is not None}


def presence_sources() -> list[Collection[str]]:
    """有無だけを前提に残す事実ごとの、材料の事実の ID。"""
    return [source["from"] for source in _survey_table()["facts"].values() if source["keep"] == _PRESENCE]


def _survey_table() -> dict[str, Any]:
    return contracts.load_json(TABLE)


def _coarse_value(source: Mapping[str, Any], facts: Mapping[str, Fact]) -> Any:
    """粗い段階の値。跡は 1 つでもあれば `some` と決まり、無いことと種類の一覧は、材料の全部を読めたときだけ決まる。"""
    read = [facts[fact].value for fact in source["from"] if fact in facts and facts[fact].read]
    if source["keep"] == _PRESENCE and any(read):
        return SOME
    if len(read) < len(source["from"]):
        return None
    return NONE if source["keep"] == _PRESENCE else sorted({kind for value in read for kind in value})


def _setting_values(given: Given) -> dict[str, Any]:
    """前提に使う、ほかの設定の今の値。"""
    return {f"{core.SETTING_PREMISE}{key}": now.value.value for key, now in given.now.items()}


def path_premise_names(key: str, value: core.Value) -> list[str]:
    """キー `key` を `value` に決めるときの、値のパスごとの前提の名前。ファイルに当てるキーでないか、書いていなければ空。"""
    if not value.set or key not in _survey_table()["matched_paths"]:
        return []
    return [f"{core.FILES_PREMISE}{pattern}" for pattern in _names_in({key: value.value}, key) if not pattern.startswith("!")]


def path_premises(names: Iterable[str], tracked: Optional[Collection[str]]) -> dict[str, str]:
    """前提 `names` のうちパスのものの、今の値（当たるファイルがあれば `some`）。ファイルを読めなければ（`tracked` が None）空。"""
    if tracked is None:
        return {}
    patterns = {name: name.removeprefix(core.FILES_PREMISE) for name in names if name.startswith(core.FILES_PREMISE)}
    return {name: SOME if paths.matching(tracked, [pattern]) else NONE for name, pattern in patterns.items()}


def _states_of_keys(given: Given, values: Mapping[str, Any]) -> list[core.Judged]:
    """決めなくてよいキーを除く、キーごとの状態。`values` は前提の今の値。"""
    known = settings.definitions()
    states = [core.state_of_key(known[key], now, given.rows.get(key), values, given.elsewhere.get(key)) for key, now in given.now.items()]
    return [one for one in states if one.state != core.NOT_NEEDED]


# --- 開発の状況との食い違い ---


def _state_mismatches(given: Given, values: Mapping[str, Any], looked: Collection[str]) -> Iterator[Finding]:
    """規則ごとの食い違い。今の跡を前提にして今の値に決めてあるキーは、人か AI が知ったうえで決めたので出さない。"""
    table = _survey_table()
    for rule in table["mismatches"]:
        if _applies(rule, given, looked):
            yield from _mismatch(rule, table["facts"], given, values)


def _mismatch(rule: Mapping[str, Any], sources: Mapping[str, Any], given: Given, values: Mapping[str, Any]) -> Iterator[Finding]:
    """値の条件に当たる規則 `rule` の食い違い。`sources` は事実の名前 → 読む元。知らずに決めた跡が無ければ、何も出さない。"""
    hits = {name: found for name in rule["facts"] if (found := tuple(_traces(sources[name], given.facts)))}
    open_facts = {key: [name for name in hits if not _known_when_decided(given, key, name, values)] for key in rule["keys"]}
    keys = tuple(key for key, names in open_facts.items() if names)
    if keys:
        shown = set().union(*open_facts.values())
        traces = tuple(trace for name in hits if name in shown for trace in hits[name])
        # もう前提にある事実も渡す。決め直すと、決定の行ごと置き換わるため
        yield Finding(MISMATCH, keys, rule["text"], traces, {name: values[name] for name in hits if name in values})


def _applies(rule: Mapping[str, Any], given: Given, looked: Collection[str]) -> bool:
    """規則のキーがすべて `looked` にあり、今の値がすべて規則の条件に当たるか。"""
    return looked >= set(rule["keys"]) and all(_meets(rule["when"], given.now[key].value) for key in rule["keys"])


def _meets(when: Mapping[str, Any], now: core.Value) -> bool:
    return now.value == when["value"] if "value" in when else not now.set or now.value is None


def _traces(source: Mapping[str, Any], facts: Mapping[str, Fact]) -> Iterator[Evidence]:
    """読めた事実にある跡。種類ごとのファイルなら、その始めのファイルを場所にする。GitHub の事実は、途中までしか読まないので有無だけを示す。"""
    for fact, where in source["from"].items():
        if fact not in facts or not facts[fact].read or not facts[fact].value:
            continue
        value = facts[fact].value
        if isinstance(value, Mapping):
            yield from (Evidence(source["name"], kind, path) for kind, path in value.items())
        else:
            yield Evidence(source["name"], SOME, where)


def _known_when_decided(given: Given, key: str, name: str, values: Mapping[str, Any]) -> bool:
    """キーの決定が、事実 `name` の今の値を前提に、今の値に決めたものか。"""
    row = given.rows.get(key)
    if row is None or core.value_in(row) != given.now[key].value or name not in row[core.PREMISES]:
        return False
    return name in values and row[core.PREMISES][name] == values[name]


# --- 古いキー ---


def _old_keys(given: Given) -> Iterator[Finding]:
    """改名表の旧いキー・外したキーと、ユーザー・所有PC・個人設定に残る外したキーと知らないキー。"""
    for file in sorted({row.file for row in settings_renames.load()}):
        name = Path(settings_renames.relpath(file)).name
        for old in settings_renames.old_keys(file, given.files[name]) if name in given.files else ():
            key = _name_at(name, settings_renames.tokens(old.old))
            kind = GONE_KEY if key in settings.gone_keys() else OLD_KEY
            text = (
                f"{key} は使わなくなった" if old.new is None else f"{key} は {_name_at(name, settings_renames.tokens(old.new))} に変わった"
            )
            yield Finding(kind, (key,), text, (Evidence(key, None, f"{settings.SETTINGS_DIR}/{name}"),))
    for gone in given.gone:
        if gone.written.scope != settings.REPO:  # リポジトリの分は、上で `files` から見つける
            key = gone.gone.definition.key
            yield Finding(GONE_KEY, (key,), f"{key} は使わなくなった", (Evidence(key, gone.written.value, str(gone.written.path)),))
    for one in given.unknown:
        key = str(one.written.value)
        yield Finding(UNKNOWN_KEY, (key,), f"{key} を、この NDF は使わない", (Evidence(key, None, str(one.written.path)),))


def _name_at(file: str, at: Iterable[Any]) -> str:
    return ".".join((*settings.key_prefix(file), *map(str, at)))


# --- 値の誤りと、欠けた必須の項目 ---


def _file_errors(given: Given, old: Collection[str]) -> Iterator[Finding]:
    """設定のファイルがスキーマに合わない所。必須の項目の欠けは途中で終わった設定、知らない項目は知らないキーとする。`old` は、もう見つけた旧いキー。"""
    known = {found.file for found in settings.definitions().values()}
    for name, data in given.files.items():
        if name not in known:
            continue
        for error in Draft202012Validator(settings.file_schema(name)).iter_errors(data):
            yield from _of_error(name, error, old)


def _of_error(file: str, error: ValidationError, old: Collection[str]) -> Iterator[Finding]:
    at, where = tuple(error.absolute_path), f"{settings.SETTINGS_DIR}/{file}"
    if error.validator == "required":
        for name in error.validator_value:
            if name not in error.instance:
                missing = _name_at(file, (*at, name))
                yield Finding(UNFINISHED, (_key_at(file, (*at, name)),), f"必須の {missing} が無い", (Evidence(missing, None, where),))
    elif error.validator == "additionalProperties" and error.validator_value is False:
        known = error.schema["properties"] if "properties" in error.schema else {}
        for name in error.instance:
            unknown = _name_at(file, (*at, name))
            if name not in known and unknown not in old:
                yield Finding(UNKNOWN_KEY, (unknown,), f"{unknown} を、この NDF は使わない", (Evidence(unknown, None, where),))
    else:
        wrong = _name_at(file, at)
        text = f"{wrong} の値がスキーマに合わない: {error.message}"
        yield Finding(INVALID, (_key_at(file, at),), text, (Evidence(wrong, error.instance, where),))


def _key_at(file: str, at: Sequence[Any]) -> str:
    """ファイル `file` の位置 `at` を含むキー。どのキーの中でもなければ、位置の名前。"""
    inside = [d for d in settings.definitions().values() if d.file == file and d.pointer == tuple(at[: len(d.pointer)])]
    return max(inside, key=lambda d: len(d.pointer)).key if inside else _name_at(file, at)


def _broken_value(key: str, now: core.Now) -> Finding:
    """ファイルの検査に出ない所（ユーザー・所有PC・個人設定など）の、スキーマに合わない値。"""
    errors = core.value_errors(now.value.value, settings.definition(key))
    return Finding(INVALID, (key,), "; ".join([f"{key} の値がスキーマに合わない", *errors]), (Evidence(key, now.value.value, "今の設定"),))


def _wrong_names(given: Given, looked: Collection[str]) -> Iterator[Finding]:
    """当たるファイルの無いパスと、無いリポジトリの名前。"""
    table = _survey_table()
    written = {key: given.now[key].value.value for key in looked if given.now[key].value.set and not given.now[key].broken}
    tracked = given.tracked
    for key in table["matched_paths"] if tracked is not None else ():
        for pattern in _names_in(written, key):
            if not pattern.startswith(("!", _ANYWHERE)) and not paths.matching(tracked, [pattern]):
                yield Finding(
                    INVALID, (key,), f"{key} の {pattern} に当たるファイルが無い", (Evidence(key, pattern, "リポジトリのファイル"),)
                )
    for key in table["repos"]:
        for name in _names_in(written, key):
            if given.repo_exists(name) is False:
                yield Finding(
                    INVALID, (key,), f"{key} のリポジトリ {name} が無いか、この認証では見えない", (Evidence(key, name, "GitHub"),)
                )


def _names_in(written: Mapping[str, Any], key: str) -> list[str]:
    """書いてある値の名前の並び（文字列 1 つ・一覧・object のキー）。"""
    if key not in written:
        return []
    return [written[key]] if isinstance(written[key], str) else list(written[key])


# --- 決定の記録 ---


def _changed_decisions(judged: Iterable[core.Judged], values: Mapping[str, Any]) -> Iterator[Finding]:
    """記録の値と違う今の値と、前提か定義の変わった決定。"""
    for one in judged:
        if one.row is None or not one.review:
            continue
        if core.VALUE in one.review:
            before = Evidence("記録の値", core.value_in(one.row).value, "決定の記録")
            text = f"{one.key} の今の値が、決めたときの値と違う"
            yield Finding(UNRECORDED, (one.key,), text, (before, Evidence("今の値", one.now.value, "今の設定")))
        names = [reason.removeprefix(core.PREMISE) for reason in one.review if reason.startswith(core.PREMISE)]
        changes = [f"前提の {_premise_name(n)} が {one.row[core.PREMISES][n]} から {values[n]} に変わった" for n in names]
        changes += ["キーの定義が変わった"] if core.DEFINITION in one.review else []
        if changes:
            traces = [Evidence(n, values[n], "今の事実") for n in names]
            if core.DEFINITION in one.review:
                traces.append(Evidence("決めたときの定義のダイジェスト", one.row[core.DEFINITION], "決定の記録"))
            yield Finding(REVIEW, (one.key,), f"{one.key}: {'・'.join(changes)}", tuple(traces))


def _premise_name(name: str) -> str:
    if name.startswith(core.FILES_PREMISE):
        return f"{name.removeprefix(core.FILES_PREMISE)} に当たるファイル"
    facts = _survey_table()["facts"]
    return facts[name]["name"] if name in facts else name.removeprefix(core.SETTING_PREMISE)


def _half_done(given: Given, judged: Iterable[core.Judged]) -> Iterator[Finding]:
    """残っている対応の項目・一部のキーだけを決めた質問と、ほかの決めていないキー。"""
    for item in given.open_items:
        yield Finding(
            UNFINISHED,
            tuple(item.keys),
            f"対応の項目 {item.id} が残っている: {item.gain}",
            (Evidence(OPEN_ITEM, item.id, "対応の記録"),),
        )
    left = [one.key for one in judged if one.state == core.UNDECIDED and one.row is None]
    partly = {name: keys for name, keys in given.questions.items() if not given.rows.keys().isdisjoint(keys)}
    for name, keys in partly.items():
        rest = tuple(key for key in left if key in keys)
        if rest:
            done = [key for key in keys if key in given.rows]
            trace = Evidence("決めてあるキー", done, "決定の記録")
            yield Finding(UNFINISHED, rest, f"同じ質問（{name}）のキーの一部だけを決めてある", (trace,))
    told = set().union(*partly.values())
    yield from (Finding(UNDECIDED, (key,), f"{key} をまだ決めていない") for key in left if key not in told)
