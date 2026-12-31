"""起動のモデルと effort を選ぶ（#2944 の「値を選ぶ処理」）。

起動する所は、層（`worker`・`skill`・`judge`・`seat`）・作業の名前・ランタイムを渡し、値と出所（`Choice`）を受け取る。
工程ごとの基準の組は同梱の表（`contracts/domains/launch-experiments.json`）が持つ（`bases`）。

モデルと effort は別々に、上から最初に値があるものを使う。

1. 起動の引数（`argument`）
2. 一時的な上書きの環境変数（`NDF_LAUNCH_*`。どの変数を読むかは表 launch-experiments の order の行が表 env のキーで持つ）
3. ランタイム自身の effort の環境変数（claude の `CLAUDE_CODE_EFFORT_LEVEL`。値は検証せず、子へ引き継ぐ）
4. 工程の基準の組（出所 `base`）
5. 指定なし（CLI の既定。出所 `default`）

`retry`（同じ失敗への 2 回目以降の起動の理由）があれば、1〜3 の指定が無い起動の値に `raised` を 1 回だけ当てる。
"""

from __future__ import annotations

import enum
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from ndf import contracts, identity
from ndf.adapters import launch_safety
from ndf.contracts import facts, internal

# 同梱の表
TABLE = "launch-experiments"
# 値の引数の形の列（表 runtimes）
ARGS_COLUMN = "choice_args"
# 引数の形の値に入れる位置（`{model}`・`{effort}`）
_PLACE = re.compile(r"\{(model|effort)\}")
# 改行（モデル名に含むと引数の 1 行 1 語の形が壊れる）
_NEWLINE = re.compile(r"[\r\n]")


class Source(enum.StrEnum):
    """値の出所（使用量ログの model_source・effort_source）。"""

    ARGUMENT = "argument"
    ENVIRONMENT = "environment"
    BASE = "base"
    DEFAULT = "default"


def _fail(detail: str) -> internal.InternalError:
    return internal.InternalError("precondition", detail)


def _env_names() -> dict[str, str]:
    """表 launch-experiments の order の行が持つ環境変数のキー → 名前（`identity.env_name` はキーを文字列リテラルで受ける）。"""
    return {
        "launch-model": identity.env_name("launch-model"),
        "launch-effort": identity.env_name("launch-effort"),
        "launch-codex-model": identity.env_name("launch-codex-model"),
        "launch-codex-effort": identity.env_name("launch-codex-effort"),
        "claude-effort-level": identity.env_name("claude-effort-level"),
    }


def _order_env(order: Mapping[str, Any], column: str) -> Optional[str]:  # 順位の行の列 `column` が指す環境変数の名前。列が無ければ None
    return _env_names()[order[column]] if column in order else None


@dataclass(frozen=True)
class Choice:
    """1 回の起動の値と出所。

    `inherited_effort` は、ランタイム自身の effort の環境変数を子へ引き継ぐときの値（そのとき `effort` は None で、
    `--effort` を足さない）。`raised` は、引き上げで値が実際に変わったか。
    """

    layer: str
    name: str
    runtime: str
    stage: Optional[str]
    mode: Optional[str]
    model: Optional[str]
    effort: Optional[str]
    model_source: Source
    effort_source: Source
    raised: bool = False
    inherited_effort: Optional[str] = None

    def cli_args(self) -> list[str]:
        """CLI に渡す引数（表 runtimes の `choice_args` の形。値の無い側は足さない）。"""
        row = facts.row(launch_safety.RUNTIMES, self.runtime)
        words = row[ARGS_COLUMN] if ARGS_COLUMN in row else []
        values = {"model": self.model, "effort": self.effort}
        out: list[str] = []
        for flag, form in zip(words[::2], words[1::2]):
            place = _PLACE.search(form)
            value = values[place.group(1)] if place is not None else None
            if value is not None:
                out += [flag, _PLACE.sub(lambda _: value, form)]  # 置換の文字列として解釈させず、値を文字どおり入れる
        return out

    def env_changes(self) -> dict[str, Optional[str]]:
        """子の環境の変更。ランタイム自身の effort の変数を、引き継ぐなら値、外すなら None にする。変えなければ空。"""
        name = _order_env(_order_row(self.runtime), "inherited_effort_env")
        if name is None:
            return {}
        if self.inherited_effort is not None:
            return {name: self.inherited_effort}
        if self.effort_source in (Source.ARGUMENT, Source.ENVIRONMENT):
            return {name: None}
        return {}

    def row_fields(self) -> dict[str, Any]:
        """使用量ログの行に足す欄（値の無い欄は置かない）。"""
        fields: dict[str, Any] = {
            "layer": self.layer,
            "name": self.name,
            "runtime": self.runtime,
            "mode": self.mode,
            "requested_model": self.model,
            "effort": self.effort,
            "model_source": self.model_source.value,
            "effort_source": self.effort_source.value,
            "raised": self.raised,
        }
        return {k: v for k, v in fields.items() if v is not None}


def _bundled_path() -> Path:
    return contracts.contracts_dir() / facts.location(TABLE)


def _stage_rows() -> tuple[dict[str, Any], ...]:
    return facts.rows(TABLE, kind="stage")


def _order_row(runtime: str) -> dict[str, Any]:
    """ランタイムの順位の行。無いランタイムは `precondition`。"""
    found = {r["id"]: r for r in facts.rows(TABLE, kind="order")}
    if runtime not in found:
        raise _fail(f"ランタイム {runtime} は値を選べない（選べるのは {'・'.join(found)}。{_bundled_path()}）")
    return found[runtime]


def _launch_stages() -> dict[tuple[str, str], str]:  # (層, 作業の名前) → 工程
    return {(layer, name): r["id"] for r in _stage_rows() for layer, names in r["launches"].items() for name in names}


def stage_of(layer: str, name: str) -> Optional[str]:
    """層と作業の名前から工程を引く。表に無い組は None（基準の組を持たない）。どの工程にも無い層は `precondition`。"""
    launches = _launch_stages()
    layers = sorted({lay for lay, _ in launches})
    if layer not in layers:
        raise _fail(f"層 {layer} は無い（層は {'・'.join(layers)}）")
    return launches[(layer, name)] if (layer, name) in launches else None


def _retries() -> set[str]:
    return {reason for r in _stage_rows() if "retries" in r for reason in r["retries"]}


def bases() -> dict[str, dict[str, dict[str, str]]]:
    """同梱の表の、工程 → ランタイム → 基準の組（`model` と `effort`。どちらも省ける）。"""
    return {r["id"]: r["base"] for r in _stage_rows()}


def records_rule() -> dict[str, Any]:
    """表 launch-experiments の records の行（`ndf models report` が使用量ログの行を成功・やり直しに数える規則）。"""
    return facts.rows(TABLE, kind="records")[0]


def raised(runtime: str, model: Optional[str], effort: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """設計書の「引き上げる起動」の上げ方を 1 行だけ当てた (モデル, effort)。当たらなければ元の値。

    境の effort（順位の行の `raise_at`。`high`）より低い effort は 1 つ上げる。モデルの順位を持つランタイムで、最上位でない
    順位のモデルは、effort が境以上か指定なしならモデルを 1 つ上げる。ほかは effort が境なら 1 つ上げ、それ以外は変えない。
    """
    order = _order_row(runtime)
    efforts: list[str] = order["efforts"]
    models: list[str] = order["models"] if "models" in order else []
    edge = efforts.index(order["raise_at"])
    at = efforts.index(effort) if effort in efforts else None
    if at is not None and at < edge:
        return model, efforts[at + 1]
    if model in models[:-1]:
        return models[models.index(model) + 1], effort
    if at == edge:
        return model, efforts[at + 1]
    return model, effort


def _check_effort(value: str, runtime: str, where: str) -> None:
    efforts = _order_row(runtime)["efforts"]
    if value not in efforts:  # 値は載せない（誤って入れた秘密を標準エラーへ漏らさない）
        raise _fail(f"{where} の effort は {runtime} の順位に無い値（使える値は {'・'.join(efforts)}）")


def _check_model(value: str, where: str) -> None:
    if _NEWLINE.search(value):
        raise _fail(f"{where} のモデル名が改行を含む")


def _first_given(*found: tuple[Optional[str], Source, str]) -> Optional[tuple[str, Source, str]]:
    """値のある最初の (値, 出所, 読んだ場所)。どれも無ければ None。下位の値は使わないので確かめない。"""
    for value, source, where in found:
        if value:
            return value, source, where
    return None


@dataclass(frozen=True)
class _Manual:
    """引数と環境変数の指定。`inherited` はランタイム自身の effort の変数を引き継ぐ値。"""

    model: Optional[tuple[str, Source]]
    effort: Optional[tuple[str, Source]]
    inherited: Optional[str]

    @property
    def given(self) -> bool:
        return self.model is not None or self.effort is not None or self.inherited is not None

    def over(self, base: Optional[Mapping[str, str]]) -> tuple[tuple[Optional[str], Source], tuple[Optional[str], Source]]:
        """モデルと effort の値と出所。指定があればそれ、無ければ基準の組 `base` の値。effort を引き継ぐなら effort は None。"""
        model = self.model if self.model is not None else _from_arm(base, "model", Source.BASE)
        effort = self.effort if self.effort is not None else _from_arm(base, "effort", Source.BASE)
        if self.inherited is not None:
            effort = (None, Source.ENVIRONMENT)
        return model, effort


def _manual(
    runtime: str, argument: tuple[Optional[str], Optional[str]], environ: Mapping[str, str], argument_at: tuple[str, str]
) -> _Manual:
    """引数と環境変数の指定を読む。モデルと effort それぞれで優先の順に値を決めてから、使う値だけを確かめる。誤りは `precondition`。

    `argument_at` は起動の引数を誤りの文で指す言い方（モデル・effort の順）。"""
    order = _order_row(runtime)
    model_env, effort_env = _order_env(order, "model_env"), _order_env(order, "effort_env")
    model = _first_given(
        (argument[0], Source.ARGUMENT, argument_at[0]),
        (environ[model_env] if model_env in environ else None, Source.ENVIRONMENT, f"環境変数 {model_env}"),
    )
    effort = _first_given(
        (argument[1], Source.ARGUMENT, argument_at[1]),
        (environ[effort_env] if effort_env in environ else None, Source.ENVIRONMENT, f"環境変数 {effort_env}"),
    )
    if model is not None:
        _check_model(model[0], model[2])
    if effort is not None:
        _check_effort(effort[0], runtime, effort[2])
    inherited_env = _order_env(order, "inherited_effort_env")
    inherited = None
    if effort is None and inherited_env is not None and inherited_env in environ and environ[inherited_env]:
        inherited = environ[inherited_env]
    return _Manual(
        model[:2] if model is not None else None,
        effort[:2] if effort is not None else None,
        inherited,
    )


def _from_arm(arm: Optional[Mapping[str, str]], key: str, source: Source) -> tuple[Optional[str], Source]:
    """組 `arm` の `key` の値と出所。値があれば出所は `source`、組か値が無ければ `default`。"""
    value = arm[key] if arm is not None and key in arm else None
    return value, (source if value is not None else Source.DEFAULT)


@dataclass(frozen=True)
class Request:
    """`launch_choice` に渡す起動の手がかり。"""

    retry: Optional[str] = None
    mode: Optional[str] = None
    argument: tuple[Optional[str], Optional[str]] = (None, None)
    # 起動の引数を誤りの文で指す言い方（モデル・effort の順）。CLI ごとに引数の名前が違う起動（codex の委譲は `-c`）が変える
    argument_at: tuple[str, str] = ("引数 --model", "引数 --effort")


def _raised_once(choice: Choice) -> Choice:
    up = raised(choice.runtime, choice.model, choice.effort)
    return replace(choice, model=up[0], effort=up[1], raised=True) if up != (choice.model, choice.effort) else choice


def _check_retry(retry: Optional[str]) -> None:
    """表に無い引き上げの理由で止める。誤りの文に値を出さない（環境変数から秘密が入りうる）。"""
    if retry is not None and retry not in _retries():
        name, reasons = identity.env_name("retry-cause"), "・".join(sorted(_retries()))
        raise _fail(f"引き上げの理由（{name}）が表 {TABLE} の retries に無い（値は出さない。使える理由: {reasons}）")


def _held_mode(req: Request, env: Mapping[str, str]) -> Request:
    """`mode` が無ければ、プランの実行が渡す環境変数の工程のモードを入れる（空の値は読まない）。"""
    held = identity.env_name("workflow-mode")
    if req.mode is None and held in env and env[held] != "":
        return replace(req, mode=env[held])
    return req


def launch_choice(layer: str, name: str, runtime: str = "claude", *, environ: Optional[Mapping[str, str]] = None, **request: Any) -> Choice:
    """優先の順で値を決め、`retry` があれば引き上げる。値の誤りは `precondition`。

    `mode`（工程のモード。記録に残すだけで値は変えない）が無ければ、プランの実行が渡す環境変数から読む。
    `request` は `Request` の欄（`retry`・`mode`・`argument`・`argument_at`）。
    """
    env = os.environ if environ is None else environ
    req = _held_mode(Request(**request), env)
    stage = stage_of(layer, name)
    _check_retry(req.retry)
    manual = _manual(runtime, req.argument, env, req.argument_at)
    base = bases()[stage].get(runtime) if stage is not None else None
    (model, model_source), (effort, effort_source) = manual.over(base)
    choice = Choice(layer, name, runtime, stage, req.mode, model, effort, model_source, effort_source, inherited_effort=manual.inherited)
    return choice if manual.given or req.retry is None or stage is None else _raised_once(choice)
