"""ルートの選び方: リクエストの種類からプランのテンプレートを選んで埋め、止まった後の CI の落ちが同じ原因で続くかを数える。

テンプレートは `contracts/templates/` にある。

- `<名前>.json`: テンプレート 1 本。`purpose`（リクエストの種類。テンプレートどうしで重ならない）・`params`（使う差し込みの名前）・`plan`
  （プランの形。`ndf.core.plan.model` が読む形に `{{名前}}` と `{"use": ...}` を足したもの）を持つ
- `params.json`: 差し込みの名前ごとの意味・既定・並びか（`list`）。意味と既定はここだけが持つ
- `parts/steps.json`: テンプレートどうしで共有するステップ。テンプレートのステップは `{"use": "<名前>", ...}` で 1 つを引き、
  並べたキーでキーごとに上書きする。値が null のキーは消す。`pr_source` は PR の番号の取り方を持つキーで、
  展開の時点で run へ差し込む。共有の `ci` は番号の取り方だけをこれで差し替える

差し込み `{{名前}}` はここで埋める。実行のときの差し込み `{名前}`（`{state_dir}` など）はプランの実行（`runner`）が
埋めるので触らない。並びの名前は引数の要素ごとに展開する: 要素がその名前だけなら並びを差し込み、ほかの字を含めば
値ごとに要素を作る（空の並びなら要素ごと消える）。1 つの要素に並びの名前を 2 つ置くと誤り。

サブコマンド `ndf route`:

    ndf route templates
        テンプレートの一覧（名前・リクエストの種類・使う差し込み）
    ndf route render <リクエストの種類> --out <plan.json> [--set <名前>=<値>]... [--add <名前>=<値>]...
        テンプレートを選んで埋め、プランのファイルを書く。`--add` は並びの名前へ値を 1 つ足す。`repo` を省けば打った場所の
        git の根、`worktree` を省けばメインディレクトリの `.worktrees/<branch>` にする（サブモジュールではその
        メインディレクトリの下。#2054）。
        省いた作業場所が使えなければ書かずに止まる。`base` を省けば根のブランチ戦略の設定（`.ndf/project.json` の
        `branch_strategy`）のスプリントの PR のマージ先（`Strategy.pr_target`）にし、設定が無い・旧いキーが残る・スキーマに
        落ちるときは既定ブランチへ倒さずに止まる。`merge_method` を省けば `base` のブランチで許された方式
        （ruleset とリポジトリの設定）の先頭にし、読めなければ無い差し込みとして止まる。`repo` の設定
        （`.ndf/project.json`）がテストを CI に寄せる（`test.ci.only`）なら、手元のテストのステップを外す
    ndf route run <リクエストの種類> --out <plan.json> [--set ...] [--add ...]
        render の後に同じプランを `ndf plan next` で流す（即時修正をテスト → PR → merge-when-green の 1 つの
        エントリポイントで流す）
    ndf route repeat --result <結果 JSON のファイル> --log <記録の JSONL>
        止まった結果の同じ原因のキー（種類と落ちたテストの集まり）を記録へ足し、続いた回数が
        `supervise.step-rerun` の `same_cause` を超えたら `fix_limit` で止まる（人へ戻す）
    ndf route test [--result <結果 JSON のファイル>] [--causes-log <同じ原因の記録>] -- <コマンド>
        手元のテストのコマンドを `ndf test-slot run` で打つ。シグナル（128 以上）を除く 0 以外の終了コードは
        どれも `test_failed` の止まった結果にし（`--result` があればそこへも書く。`ndf route repeat` が数える）、
        `test-slot` 自身が止まった結果はそのまま返す。`--causes-log` には `ndf route repeat` が書いた同じ原因の記録を渡し、
        テストが通ればその記録を消す（落ちの続きを通った所で区切る）。`--failed-from` とは組めない
    ndf route test --failed-from <CI の結果 JSON のファイル> [--result <結果 JSON のファイル>]
        CI の修正の後の確かめ（#3188）。CI で落ちたテストのファイルだけを、打った場所の設定（`.ndf/project.json`）の
        テストの suite の `scope_command` の `{paths}` へ入れて打つ。落ちたテストを持つ suite だけを打ち、全体テストは
        打たない。落ちたテストが無い・どの suite にも当たらないファイルがあれば打たずに `precondition`、
        CI の結果や設定を読めなければ `invalid`。通ったときも落ちたときも、打ったコマンドと合否を結果 JSON の
        `items` に並べる（`--result` があればそこへも書く）
    ndf route lint --result <結果 JSON のファイル> --log-dir <回のディレクトリの保存先> --causes-log <同じ原因の記録>
        設定（`.ndf/project.json`）の `kind: lint` の suite を push の前に手元で打つ（#5007）。落ちは `check_failed`、
        上限（suite 1 本ごとか、ステップ全体）を打ち直しても超えれば `check_timeout`。通れば `--causes-log` を消す。
        打ち方・記録・同じ内容の合格の使い方は `ndf.core.route.lint` にある

結果 JSON を標準出力へ 1 行で出す。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import tempfile
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional, Union

from ndf import cli, contracts
from ndf.adapters import git, github, github_merge
from ndf.contracts import causes, exit_codes, limits, result, worker_kinds
from ndf.contracts.exit_codes import OK
from ndf.contracts.routing import END
from ndf.core import branch_strategy, places
from ndf.core.plan import cli as plan_cli
from ndf.core.plan import model, steps
from ndf.core.requirements_decide import needs_requirements
from ndf.core.route import acceptance_args, launch_scripts, lint, local_tests
from ndf.core.route.lint_steps import LINT_STEPS, LINT_TEST_STEPS, plan_switches, plan_workdir
from ndf.core.route.lint_steps import declares_lint, has_lint_steps  # noqa: F401  呼び手は route の名前で受ける
from ndf.core.route.repeat import append_key, cause_key, read_keys, repeated, streak
from ndf.testing import declared
from ndf.values import REQUIRE_METHOD_FLAG as REQUIRE_METHOD_FLAG

TOOL = cli.tool_of(__name__)
# テンプレートの保存先（contracts/ の下）と、テンプレートでない決まった名前のファイル
TEMPLATE_DIR = "templates"
PARAMS_FILE = "params.json"
PARTS_FILE = "parts/steps.json"
# テンプレートのステップで共有のステップを引くキー
USE = "use"
# 共有のステップの PR の番号の取り方のキー: `command`（番号を出力するコマンド。引数は `$1` で読む）を run の要素の中の
# `@pr_command` へ、`arg` を run の要素 `@pr_arg` へ差し込む。展開の時点で組み込み、実行時にシェルを増やさない
PR_SOURCE = "pr_source"
# PR を作るステップの run の前に置くコマンド（要求仕様書から PR の本文を作り直す。`_by_body_from` が付け外す。#4735 の決定 9）
BODY_FROM = "body_from"
# 手元でテストを打つステップの id。CI テストの設定（`test.ci.only`）があるリポジトリのプランからは外す（#3473）
LOCAL_TEST_STEPS = ("test", "test-all", "ci-local", "ci-local-before-review", *LINT_TEST_STEPS)
# ステップのルートのキー: 1 つのルートを持つキーと、場合 → ルートの対応表を持つキー（ステップを外すときに付け替える）
# CI を待つステップ（レビューの前と後。#4850 の決定 14）
CI_WAIT_STEPS = ("ci-before-review", "ci")
TARGET_KEYS = ("next", "on_fail", "resume")
TARGET_TABLE_KEYS = ("on_cause", "on_answer")
# 同じ原因の続きの上限の設定
REPEAT_LIMIT = "supervise.step-rerun"
_PARAM = re.compile(r"\{\{([a-z_][a-z0-9_]*)\}\}")
# 受け入れ条件の確かめ（`ndf loop acceptance check`）の引数の旗（`acceptance_args` が持つ。行数の上限のため移した）
ACCEPTANCE_ISSUE = acceptance_args.ISSUE
ACCEPTANCE_CRITERIA = acceptance_args.CRITERIA
# 補いの元（`acceptance_args.LAUNCH_SOURCES`。`ndf.progress.invoke` がこの名前で読む）
LAUNCH_SOURCES = acceptance_args.LAUNCH_SOURCES
# テンプレート → そのテンプレートの既定の `{{review}}` と省いた `{{base}}` だけが読む差し込み（扱いは `LAUNCH_SOURCES` と同じ）。
# 設計 PR のレビューは、PR の番号から既定のレビューの起動を組み、設計の検査の起点（`base`）を PR の今のマージ先にする
REVIEW_SOURCES = {"design-pr-review": ("design_pr",)}
# 比較の起点の差し込みの名前。cross-review のラウンドの記録も、その回の比較基点を同じ名前のキーで持つ
BASE = "base"
# `REVIEW_SOURCES` のテンプレートで、補いが元の差し込みを読む差し込み
REVIEW_FILLED = frozenset({"review", BASE})

Value = Union[str, list[str]]


class RouteError(contracts.ContractError):
    """テンプレートが読めない・形が違う・差し込みの値が欠ける。"""


@dataclass(frozen=True)
class Param:
    name: str
    summary: str
    is_list: bool
    default: Optional[Value]


@dataclass(frozen=True)
class Template:
    name: str
    purpose: str
    summary: str
    params: tuple[str, ...]
    plan: Mapping[str, Any]


# --- テンプレートの読み込み ---------------------------------------------------------------------


def _load(rel: str) -> Any:
    return contracts.load_as(f"{TEMPLATE_DIR}/{rel}", RouteError)


@contracts.cached_reader
def params() -> dict[str, Param]:
    """差し込みの定義（`params.json`）。"""
    raw = _load(PARAMS_FILE)["params"]
    return {n: Param(n, p["summary"], bool(p.get("list")), p.get("default")) for n, p in raw.items()}


@contracts.cached_reader
def parts() -> dict[str, dict[str, Any]]:
    """共有のステップ（`parts/steps.json`）。"""
    return dict(_load(PARTS_FILE)["steps"])


def _template_files() -> list[str]:
    root = contracts.contracts_dir() / TEMPLATE_DIR
    return sorted(p.name for p in root.glob("*.json") if p.name != PARAMS_FILE)


@contracts.cached_reader
def templates() -> dict[str, Template]:
    """テンプレートの一覧（名前 → テンプレート）。形の誤りは `RouteError`。"""
    found: dict[str, Template] = {}
    for rel in _template_files():
        raw = _load(rel)
        t = Template(raw["template"], raw["purpose"], raw["summary"], tuple(raw["params"]), raw["plan"])
        found[t.name] = t
    errs = template_errors(found.values())
    if errs:
        raise RouteError(f"テンプレートの形が違う: {'; '.join(errs)}")
    return found


def choose(purpose: str) -> Template:
    """リクエストの種類からテンプレートを 1 つ選ぶ。無ければ `RouteError`。"""
    for t in templates().values():
        if t.purpose == purpose:
            return t
    known = ", ".join(sorted(t.purpose for t in templates().values()))
    raise RouteError(f"リクエストの種類 {purpose} のテンプレートが無い（{known}）")


# --- 埋める ---------------------------------------------------------------------------


def _expand_step(raw: Mapping[str, Any]) -> dict[str, Any]:
    """`use` の共有のステップに上書きを重ね、値が null のキーを消し、`pr_source` を run へ差し込む。"""
    if USE not in raw:
        return dict(raw)
    shared = parts()
    if raw[USE] not in shared:
        raise RouteError(f"共有のステップに {raw[USE]} が無い")
    merged = {**copy.deepcopy(shared[raw[USE]]), **{k: v for k, v in raw.items() if k != USE}}
    return _splice({k: v for k, v in merged.items() if v is not None})


def _splice(step: dict[str, Any]) -> dict[str, Any]:
    """`pr_source` を run の `@pr_command`・`@pr_arg` へ差し込み、キーを消す。無いステップはそのまま。"""
    if PR_SOURCE not in step:
        return step
    source = step.pop(PR_SOURCE)
    step["run"] = [source["arg"] if x == "@pr_arg" else x.replace("@pr_command", source["command"]) for x in step["run"]]
    return step


def expanded(t: Template, *, local_tests: bool = True, lint: bool = True) -> dict[str, Any]:
    """`use` を開いたプランの形（差し込みは埋めない）。`local_tests` が偽なら手元のテストのステップを、`lint` が偽なら静的解析のステップを外す。"""
    plan = copy.deepcopy(dict(t.plan))
    plan["steps"] = [_expand_step(s) for s in plan["steps"]]
    drop = [*([] if local_tests else LOCAL_TEST_STEPS), *([] if lint else LINT_STEPS)]
    return without_steps(plan, drop) if drop else plan


def _plain_next(found: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """ステップの id → 通常の遷移先（そのステップの `next`、無ければ並びの次。末尾は終了）。"""
    ids = [str(s["id"]) for s in found]
    return {i: str(s["next"]) if "next" in s else after for i, s, after in zip(ids, found, [*ids[1:], END])}


def _successors(found: Sequence[Mapping[str, Any]], drop: frozenset[str]) -> dict[str, str]:
    """外すステップの id → 代わりのルート（そのステップの `next`、無ければ並びの次。外すステップが続けば辿る）。"""
    plain = _plain_next(found)
    out: dict[str, str] = {}
    for i in (x for x in plain if x in drop):
        target = plain[i]
        while target in drop and target != i:
            target = plain[target]
        out[i] = target
    return out


def _moved(target: Any, moved: Mapping[str, str]) -> Any:
    """ルート `target` が外したステップなら代わりのルート、そうでなければそのまま。"""
    return moved[target] if target in moved else target


def _retarget(step: Mapping[str, Any], moved: Mapping[str, str]) -> dict[str, Any]:
    """ステップのルート（`next`・`on_fail`・`on_cause`・`on_answer`）のうち外したステップを代わりのルートへ置き換える。"""
    out = dict(step)
    for key in TARGET_KEYS:
        if key in out:
            out[key] = _moved(out[key], moved)
    for key in TARGET_TABLE_KEYS:
        if isinstance(out.get(key), Mapping):
            out[key] = {k: _moved(v, moved) for k, v in out[key].items()}
    return out


def without_steps(plan: Mapping[str, Any], ids: Iterable[str]) -> dict[str, Any]:
    """プランから `ids` のステップを外し、そこへ向かうルートを外したステップの続きへ付け替える。"""
    drop = frozenset(ids)
    found = list(plan["steps"])
    moved = _successors(found, drop)
    return {**plan, "steps": [_retarget(s, moved) for s in found if s["id"] not in drop]}


def may_read_pr_number(plan: Mapping[str, Any], start: str, writer: str) -> bool:
    """`start` から流すと、番号を保存する `writer` のステップを通らずに、PR の番号を読むステップへ進みうるか。

    番号を読むのは、引数が `launch_scripts.PR_NUMBER_FILE` を持つステップと、レビュー（`{{review}}`）のステップである。プランに無い
    `start` は、読みうるとみなす。
    """
    steps = {str(s["id"]): s for s in plan["steps"]}
    if start not in steps:
        return True
    plain = _plain_next(plan["steps"])
    seen, todo = {writer}, [start]
    while todo:
        sid = todo.pop()
        if sid in seen or sid not in steps:
            continue
        seen.add(sid)
        step = steps[sid]
        text = json.dumps(step, ensure_ascii=False)
        if launch_scripts.PR_NUMBER_FILE in text or "{{review}}" in text:
            return True
        todo.append(plain[sid])
        if "on_fail" in step:
            todo.append(step["on_fail"])
        for key in TARGET_TABLE_KEYS:
            if key in step:
                todo.extend(step[key].values())
    return False


def unit_template(t: Template, repo: str, drop: Collection[str]) -> Template:
    """単位の経路のテンプレート（#4369）: `use` を開いて `drop` のステップを外し、残る CI の待ちの引数の末尾に `--repo` を足す。

    外した後のプランが使わない差し込みと作業は、`needed`・`kinds_of` がこのテンプレートから求めるので要らなくなる。
    """
    plan = without_steps(expanded(t), drop)
    found = [{**s, "run": [*s["run"], "--repo", repo]} if s["id"] in CI_WAIT_STEPS else s for s in plan["steps"]]
    return replace(t, plan={**plan, "steps": found})


def used_names(value: Any) -> set[str]:
    """値の中の `{{名前}}` の名前。"""
    if isinstance(value, str):
        return set(_PARAM.findall(value))
    if isinstance(value, (Mapping, list)):
        children = value.values() if isinstance(value, Mapping) else value
        return set().union(*(used_names(v) for v in children))
    return set()


def _fill_text(text: str, values: Mapping[str, Value]) -> str:
    def one(m: re.Match) -> str:
        value = values[m.group(1)]
        if isinstance(value, list):
            raise RouteError(f"並びの差し込み {m.group(1)} は引数の並びの中にだけ置ける: {text}")
        return value

    return _PARAM.sub(one, text)


def _expand_list_item(item: str, name: str, values: Mapping[str, Value]) -> list[str]:
    """並びの名前 `name` を含む要素を展開する。要素がその名前だけなら並びを差し込み、ほかの字を含めば値ごとに作る。"""
    if item == "{{" + name + "}}":
        return list(values[name])
    return [_fill_text(item.replace("{{" + name + "}}", v), values) for v in values[name]]


def _fill_item(item: Any, values: Mapping[str, Value]) -> list[Any]:
    """並びの要素 1 つを埋め、展開した要素の並びを返す。"""
    if not isinstance(item, str):
        return [_fill(item, values)]
    lists = [n for n in dict.fromkeys(_PARAM.findall(item)) if isinstance(values[n], list)]
    if not lists:
        return [_fill_text(item, values)]
    if len(lists) > 1:
        raise RouteError(f"1 つの要素に並びの差し込みが 2 つある: {item}")
    return _expand_list_item(item, lists[0], values)


def _fill(value: Any, values: Mapping[str, Value]) -> Any:
    if isinstance(value, str):
        return _fill_text(value, values)
    if isinstance(value, Mapping):
        return {k: _fill(v, values) for k, v in value.items()}
    if isinstance(value, list):
        return [x for item in value for x in _fill_item(item, values)]
    return value


def _check_unknown(t: Template, given: Mapping[str, Value]) -> None:
    unknown = sorted(set(given) - set(t.params))
    if unknown:
        raise RouteError(f"テンプレート {t.name} に無い差し込み: {', '.join(unknown)}")


def _value_of(name: str, given: Mapping[str, Value], defs: Mapping[str, Param]) -> Optional[Value]:
    """差し込み 1 つの値（与えた値 → 既定）。欠けていれば None、並びかの食い違いは `RouteError`。"""
    p = defs[name]
    value = given[name] if name in given else p.default
    if value is not None and isinstance(value, list) != p.is_list:
        raise RouteError(f"差し込み {name} は{'並び' if p.is_list else '文字列'}で渡す")
    return value


def _used_by(t: Template, *, local_tests: bool = True, lint: bool = True, given: Collection[str] = ()) -> set[str]:
    """テンプレートのプランが使う差し込みと、補いの元（`LAUNCH_SOURCES`・`REVIEW_SOURCES`）。"""
    used = acceptance_args.with_sources(used_names(expanded(t, local_tests=local_tests, lint=lint)), given)
    if t.name not in REVIEW_SOURCES or (REVIEW_FILLED & used) <= set(given):
        return used
    return used.union(REVIEW_SOURCES[t.name])


def needed(t: Template, *, local_tests: bool = True, lint: bool = True, given: Collection[str] = ()) -> tuple[str, ...]:
    """組むプランが使う差し込みの名前と補いの元（手元のテストのステップを外せば、そこだけが使う名前は要らない）。

    補いの元は、補う差し込みの値を `given` に持たないときだけ求める（`acceptance` を渡した課題を束ねた単位は、単独の
    `issue` を持たなくても組める。PR 3888 の指摘）。
    """
    used = _used_by(t, local_tests=local_tests, lint=lint, given=given)
    return tuple(n for n in t.params if n in used)


def resolve(t: Template, given: Mapping[str, Value], *, local_tests: bool = True, lint: bool = True) -> dict[str, Value]:
    """差し込みの値を決める（与えた値 → 既定）。テンプレートに無い名前・欠けた値・並びかの食い違いは `RouteError`。"""
    defs = params()
    _check_unknown(t, given)
    found = {name: _value_of(name, given, defs) for name in needed(t, local_tests=local_tests, lint=lint, given=given)}
    values = {name: value for name, value in found.items() if value is not None}
    missing = [name for name, value in found.items() if value is None]
    if missing:
        raise RouteError(f"テンプレート {t.name} の差し込みの値が無い: {', '.join(missing)}")
    return values


# `ndf refactor run` の手元の経路の引数と、手元の経路のプランが `refactor` の後に足す引数（#4566）
LOCAL_TEST_FLAG = "--local-test"
# テンプレートの名前はファイル名の本体（同じ綴りの保存先の表の行とは別のもの）
REFACTOR_TEMPLATE = Path("cross-refactoring.json").stem
PUSHED_OUT = ["--pushed-out", "{state_dir}/pushed-sha"]


class RouteUnsupported(RouteError):
    """この変更では対応しない組み合わせ（手元の経路の `check` のプラン。#4472 で扱う）。停止理由は `precondition`。"""


def _by_refactor_gate(name: str, plan: Mapping[str, Any], values: Mapping[str, Value]) -> dict[str, Any]:
    """`{{refactor}}` の起動に `--local-test` があるかで、プランのステップを組み替える（#4566 の決定 6）。

    `cross-refactoring` は、CI の経路なら `follow` を外し、手元の経路なら `push`・`fix-push` を外して `refactor` に
    `--pushed-out` を足し `on_cause.incomplete` を消す（残すと `follow` を通らずに成功で終わる）。`check` の手元の経路は組まない。
    """
    launch = values["refactor"] if "refactor" in values else None
    local = isinstance(launch, list) and LOCAL_TEST_FLAG in launch
    if name == "check" and local:
        raise RouteUnsupported(
            "手元の経路（--local-test）の検査のプランは組まない。必須のチェックの無いリポジトリの検査のプランは #4472 で扱う"
        )
    if name != REFACTOR_TEMPLATE:
        return dict(plan)
    if not local:
        return without_steps(plan, ["follow"])
    return _local_refactor_plan(plan)


def _local_refactor_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    """`cross-refactoring` の手元の経路のプラン。`push`・`fix-push` を外し、`refactor` のステップを組み替える。

    `refactor` には `--pushed-out` を足し `on_cause.incomplete` を消す（残すと `follow` を通らずに成功で終わる）。
    """
    steps = []
    for step in without_steps(plan, ["push", "fix-push"])["steps"]:
        if step["id"] == "refactor":
            causes_ = {k: v for k, v in step["on_cause"].items() if k != "incomplete"} if "on_cause" in step else {}
            step = {k: v for k, v in step.items() if k != "on_cause"} | ({"on_cause": causes_} if causes_ else {})
            step["run"] = [*step["run"], *PUSHED_OUT]
        steps.append(step)
    return {**plan, "steps": steps}


def _by_body_from(plan: Mapping[str, Any], values: Mapping[str, Value]) -> dict[str, Any]:
    """`refs` が 1 件以上で `mode` が要求仕様書を持つなら、`body_from` を持つステップの run の先頭にそのコマンドを付ける。
    そうでなければ `body_from` を取り除くだけにする（共有の run のまま）。埋めた後のプランに `body_from` は残らない。"""
    mode = values.get("mode")
    use = bool(values.get("refs")) and needs_requirements(mode if isinstance(mode, str) else "")
    bare = [{k: v for k, v in step.items() if k != BODY_FROM} for step in plan["steps"]]
    found = zip(plan["steps"], bare)
    return {**plan, "steps": [{**b, "run": [*s[BODY_FROM], *b["run"]]} if use and BODY_FROM in s else b for s, b in found]}


def render(t: Template, given: Mapping[str, Value], *, local_tests: bool = True, lint: bool = True) -> dict[str, Any]:
    """テンプレートを埋めたプラン（`model.parse` を通る形）。誤りは `RouteError`。

    `local_tests` が偽（CI テストの設定 `test.ci.only` があるリポジトリ）なら、手元でテストを打つステップ
    （`LOCAL_TEST_STEPS`）を外して組む。テストは CI の結果で確かめる。`lint` が偽（設定に静的解析の suite が無い）なら、
    静的解析のステップ（`LINT_STEPS`）を外して組む。`{{refactor}}` の起動で経路を組み替える（`_by_refactor_gate`）。
    """
    return rendered(t, given, local_tests=local_tests, lint=lint)[0]


def rendered(t: Template, given: Mapping[str, Value], *, local_tests: bool = True, lint: bool = True) -> tuple[dict[str, Any], list[str]]:
    """`render` と同じプランと、埋める前の形（`_by_refactor_gate` で組み替えたもの）から取った作業の名前（現れた順。#4513）。"""
    values = resolve(t, given, local_tests=local_tests, lint=lint)
    shape = _by_body_from(_by_refactor_gate(t.name, expanded(t, local_tests=local_tests, lint=lint), values), values)
    plan = _fill(shape, values)
    _drop_empty_touches(plan)
    try:
        model.parse(plan)
    except model.PlanError as exc:
        raise RouteError(f"テンプレート {t.name} から組んだプランが誤り: {exc}") from None
    return plan, list(dict.fromkeys(work_names(shape)))


def _drop_empty_touches(plan: dict[str, Any]) -> None:
    """プランの `touches` から空の文字列を除き、残りが無ければキーを外す。

    キューはキーの無いプランをすべてと重なるとみなし、空の並びはどれとも重ならないとみなすので、空の並びは残さない（#2037）。
    """
    if "touches" not in plan:
        return
    left = [t for t in plan["touches"] if t]
    if left:
        plan["touches"] = left
    else:
        del plan["touches"]


# テンプレートの中で、作業の名前を後ろに置く worker の起動の差し込み
WORKER_SLOT = "{{worker}}"


def work_names(plan: Any) -> list[str]:
    """プランの形（`expanded` の戻り値）の中で `{{worker}}` の後ろに置かれた作業の名前（現れた順。重なりを含む）。"""
    if isinstance(plan, dict):
        return [n for v in plan.values() for n in work_names(v)]
    if not isinstance(plan, list):
        return []
    named = [str(plan[i + 1]) for i, v in enumerate(plan[:-1]) if v == WORKER_SLOT]
    return named + [n for v in plan for n in work_names(v)]


def _default_worker(t: Template, given: Collection[str], local_tests: bool, lint: bool = True) -> bool:
    """プランが既定の worker（`ndf answer work`）で作業を起動するか（`worker` を渡さず、プランが `{{worker}}` を使う）。"""
    return "worker" not in given and "worker" in needed(t, local_tests=local_tests, lint=lint, given=given)


def kinds_of(t: Template, local_tests: bool, *, lint: bool = True) -> list[str]:
    """組むプランの作業の名前（現れた順。重なりを除く）。"""
    return list(dict.fromkeys(work_names(expanded(t, local_tests=local_tests, lint=lint))))


def worker_only_names(t: Template, *, local_tests: bool = True, lint: bool = True) -> set[str]:
    """プランの作業が読む値の名前（作業の定義の `inputs` と `cwd`）のうち、テンプレートの差し込みに無いもの。

    要求・設計などの単発のプランは、描画に使わない `issues`・`mode` を worker にだけ渡す（PR 4319 の指摘 r2-1）。
    """
    kinds = worker_kinds.work_kinds()
    return {n for k in kinds_of(t, local_tests, lint=lint) for n in (*kinds[k]["inputs"], kinds[k]["cwd"])} - set(t.params)


def _split_worker_only(t: Template, pairs: Mapping[str, Value]) -> tuple[dict[str, Value], dict[str, Value]]:
    """`--set`・`--add` の値を、テンプレートの差し込みと、それ以外（worker にだけ渡す入力の候補）に分ける。"""
    return {n: v for n, v in pairs.items() if n in t.params}, {n: v for n, v in pairs.items() if n not in t.params}


def _check_worker_only(t: Template, given: Collection[str], held: Mapping[str, Value], local_tests: bool, lint: bool) -> None:
    """worker にだけ渡す値が、既定の worker の作業が読む名前に無ければ、テンプレートに無い差し込みとして `RouteError`。"""
    accepted = worker_only_names(t, local_tests=local_tests, lint=lint) if _default_worker(t, given, local_tests, lint) else set()
    unknown = sorted(set(held) - accepted)
    if unknown:
        raise RouteError(f"テンプレート {t.name} に無い差し込み: {', '.join(unknown)}")


def work_values(
    t: Template, given: Collection[str], values: Mapping[str, Value], local_tests: bool, lint: bool
) -> Optional[dict[str, Any]]:
    """単発のプランが既定の worker を使うなら、その入力（プランの `worker_kinds.PLAN_KEY` に持たせる値）。使わなければ None。

    `values` は差し込みの値に worker にだけ渡す値を足したもの。作業が読む値か作業場所が欠ければ `RouteError`（実行の
    途中の worker で止まらず、組む時点で `--set`・`--add` を求める）。値はプラン本体に持たせ、`ndf plan next` が実行の
    選んだ保存先の `values.json` へ回ごとに書く（`worker_kinds.hand_plan_values`。PR 4319 の指摘 r2-2・r2-3）。
    """
    if not _default_worker(t, given, local_tests, lint):
        return None
    gaps: dict[str, str] = {}
    for kind in kinds_of(t, local_tests, lint=lint):
        found = worker_kinds.kind_gaps(kind, values, {}, covers=LAUNCH_SOURCES)
        gaps.update({n: f"差し込み {n}（--set か --add で渡す）" for n in found})
    if gaps:
        raise RouteError(f"テンプレート {t.name} の worker が読む値が無い: {', '.join(f'{n}: {s}' for n, s in gaps.items())}")
    return worker_kinds.plan_values(t.name, values, local_tests, lint)


def _publish(out: Path, plan: Mapping[str, Any]) -> None:
    """プランを同じディレクトリの一時ファイルへ書いてから置き換える（書きかけや、前のプランの一部を読ませない）。

    一時ファイルは一意な名前で排他的に作る（`tempfile.mkstemp`）。既存の同名のファイルやシンボリックリンクの先を
    書き換えない。プランは worker の入力（`work_values`）を含むので、置き換える前のアクセス権をコピーせず、常に
    所有者だけが読み書きできる 0600 の新しいファイルとして公開する（PR 4319 の指摘 r3-1・r3-2）。
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=out.parent, prefix=f".{out.name}.", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


# --- テンプレートの検査 -----------------------------------------------------------------------


def _sample(names: Sequence[str]) -> dict[str, Value]:
    defs = params()
    return {n: ([f"<{n}>"] if defs[n].is_list else f"<{n}>") for n in names}


def _param_name_errors(t: Template, used: set[str]) -> list[str]:
    errs = [f"テンプレート {t.name} が params に無い差し込みを使う: {n}" for n in sorted(used - set(t.params))]
    errs += [f"テンプレート {t.name} が使わない差し込みを params に持つ: {n}" for n in sorted(set(t.params) - used)]
    return errs


def _sample_render_errors(t: Template) -> list[str]:
    """試しの値で、手元のテストのステップを持つ形と外した形の両方を組む。"""
    try:
        render(t, _sample(t.params))
        render(t, _sample(t.params), local_tests=False)
    except RouteError as exc:
        return [str(exc)]
    return []


def _one_template_errors(t: Template, defs: Mapping[str, Param]) -> list[str]:
    errs = [f"テンプレート {t.name} の params に定義の無い名前: {n}" for n in t.params if n not in defs]
    if errs:
        return errs
    try:
        used = _used_by(t)
    except RouteError as exc:
        return [f"テンプレート {t.name}: {exc}"]
    errs = _param_name_errors(t, used)
    if errs:
        return errs
    return _sample_render_errors(t)


def template_errors(found: Iterable[Template]) -> list[str]:
    """テンプレートの誤り: 定義の無い差し込み・使わない差し込み・リクエストの種類の重なり・組んだプランの誤り。"""
    found = list(found)
    defs = params()
    purposes = [t.purpose for t in found]
    errs = [f"リクエストの種類が重なる: {p}" for p in contracts.duplicates(purposes)]
    for t in found:
        errs += _one_template_errors(t, defs)
    return errs


# --- サブコマンド ---------------------------------------------------------------------------


def repo_root(cwd: Path) -> str:
    """打った場所の git のworktreeの根（サブモジュールならそのworktree。共通の git ディレクトリから求めない）。"""
    return str(git.Git(cwd).toplevel())


def default_base(repo: Path) -> str:
    """マージ先のブランチの既定: ブランチ戦略の設定（`repo` の `.ndf/project.json` の `branch_strategy`）のスプリントの PR のマージ先。

    設定が無い・旧いキーが残る・スキーマに落ちるときは `RouteError`（理由に設定の位置と打つコマンドを載せる）。
    """
    try:
        return branch_strategy.load(repo).pr_target("sprint")
    except branch_strategy.StrategyError as exc:
        raise RouteError(f"base を決められない: {exc.reason}") from None


def default_merge_method(
    repo: Path, base: str, remote: Optional[str] = None, *, raise_passing: bool = False, slug: Optional[str] = None
) -> Optional[str]:
    """マージの方式の既定: 基底のブランチ `base` で許された方式の先頭（`github_merge.pick_merge_method`）。読めなければ None。

    `remote` はリポジトリを読むリモート名（`--set remote=`。省けばこの作業場所の名前）。`slug`（`<所有者>/<リポジトリ>`）は直接問う先。
    `raise_passing` が真なら、打ち直せば通りうる GitHub の失敗（`GitHubError.passing`。上限・不達・5xx）は None にせず
    そのまま上げる（呼び手が待ち時間付きの一時的な停止にし、方式が無い場合と分ける）。
    """
    try:
        hub = github.GitHub(slug or git.Git(repo).remote_repo(remote), github.client())
        allowed = hub.allowed_merge_methods(base)
    except github.GitHubError as exc:
        if raise_passing and exc.passing:
            raise
        return None
    except git.GitError:  # noqa: NDF401 外部コマンド: リモートを読めない
        return None
    return github_merge.pick_merge_method(None, allowed)


def _given_remote(out: Mapping[str, Value]) -> Optional[str]:
    """決めた（渡したか求めた）リモート名。base と merge_method もこのリモートから決める（push 先とそろえる）。"""
    remote = out.get("remote")
    return remote if isinstance(remote, str) and remote else None


def _remote_of_repo(repo: Path) -> str:
    """省いた `remote` の値（I7: 設定の `remote`、無ければスキーマの既定）。誤りは `RouteError`。

    git の作業場所では、linked worktree から打ってもメインディレクトリの設定を読む（`Git.remote`。取得・レビューの経路と
    同じリモート）。git の作業場所でない場所（`.git` が無い）にはメインディレクトリが無いため、git を起動せず `repo` の設定を読む。
    """
    try:
        if not (repo / ".git").exists():
            return git.remote_of(repo)
        return git.Git(repo).remote()
    except git.GitError as exc:
        raise RouteError(str(exc)) from None


def stopped_after_test(step: str) -> bool:
    """止まったステップが手元のテストより後か。実装のプランの確かめ・作業・受け入れ条件・テスト・テストの修正は後でない。"""
    return step not in {"guard", "work", "acceptance", "test", "test-repeat", "fix"}


def _review_value(t: Template, values: Mapping[str, Value]) -> Optional[list[str]]:
    """設定が無いときの `{{review}}` の値（ブランチとマージ先が決まらなければ None）。

    テンプレートが `base` を持たない（`cross-review` など）ときは、マージ先を `default_base` から決める（設定を読めなければ
    `RouteError`）。`derived` はテンプレートの params にある値しか補わないため（PR 3537 の指摘）。実装のテンプレートは単位の
    PR をレビューするので、起点を取得し直したリモートのマージ先（`<remote>/<base>`）にする（#3879 決定 2）。
    """
    branch, base, repo = values.get("branch"), values.get("base"), values.get("repo")
    if base is None and isinstance(repo, str) and repo:
        base = default_base(Path(repo))
    if not isinstance(branch, str) or not isinstance(base, str) or not branch or not base:
        return None
    if t.name == "impl":
        base = f"{_given_remote(values) or git.default_remote()}/{base}"
    target = _design_pr(values) if t.name in REVIEW_SOURCES else branch
    return launch_scripts.review_launch(t.name, target, base)


def _design_pr(values: Mapping[str, Value]) -> str:
    """設計 PR のレビュー（`REVIEW_SOURCES`）の PR の番号。無ければ `RouteError`。"""
    number = values.get("design_pr")
    if not (isinstance(number, str) and number.isdigit()):
        raise RouteError("レビューする設計 PR の番号が無い: 工程の入力 design_pr か --set design_pr=<番号> で渡す")
    return number


def design_pr_base(values: Mapping[str, Value]) -> str:
    """設計 PR の今のマージ先のブランチ（GitHub から読む）。設計の検査の起点で、レビューの `--follow-base` が読む先と同じ。

    リポジトリは `remote` のリモート（省けばこの作業場所の名前）。リモートを読めなければ `RouteError`、GitHub の失敗は
    `github.GitHubError` のまま上げる（打ち直せば通りうるものを呼び手が一時的な停止に分ける）。
    """
    number, repo = _design_pr(values), values.get("repo")
    if not isinstance(repo, str) or not repo:
        raise RouteError(f"設計 PR #{number} のマージ先を読むリポジトリが決まらない")
    try:
        slug = git.Git(Path(repo)).remote_repo(_given_remote(values))
    except git.GitError as exc:
        raise RouteError(f"設計 PR #{number} のマージ先を読むリポジトリが決まらない: {exc}") from None
    return github.GitHub(slug, github.client()).pull(int(number)).base_ref


def launch_values(t: Template, values: Mapping[str, Value], *, issues: Sequence[str] = ()) -> dict[str, Value]:
    """テンプレートが使う差し込みのうち値の無い `review`・`acceptance`・`issue` と、設計 PR のレビュー（`REVIEW_SOURCES`）の
    `base`（`design_pr_base`）の補い（単発の経路と工程から組む経路で共有する。`base` は GitHub を読む）。

    実装のテンプレートで `issue` が無く `acceptance` があれば、その `--issue` の最小の番号にする（代表の課題。実装前の確かめの
    `guard` が読む。課題を束ねた単位は `acceptance` だけで組める）。

    `review` は `review_launch` で組み、`acceptance` は `issue` があれば `--issue <issue>`（課題の条件をすべて照らす）に、値
    `run`・`mode` の `--run`・`--mode` を足す（`acceptance_args.default_args`）。課題をまとめた単位（`issues` が 2 つ以上）は、
    課題ごとの `--issue` を番号の順に並べる（#3908 の決定 7）。決まらない差し込みは含めない。
    """
    out: dict[str, Value] = {}
    if t.name in REVIEW_SOURCES and _omitted(t, values, "base"):
        out["base"] = design_pr_base(values)
    if _omitted(t, values, "review"):
        review = _review_value(t, {**values, **out})
        if review is not None:
            out["review"] = review
    issue = values.get("issue")
    if t.name == "impl" and _omitted(t, values, "issue"):
        named_issues = acceptance_issues(values.get(acceptance_args.PARAM))
        if named_issues:
            out["issue"] = min(named_issues, key=int)
    if _omitted(t, values, acceptance_args.PARAM) and isinstance(issue, str) and issue:
        out[acceptance_args.PARAM] = acceptance_args.default_args(issue, issues, values)
    return out


def acceptance_issues(acceptance: Optional[Value]) -> list[str]:
    """`acceptance` の並びの `--issue` の番号。"""
    if not isinstance(acceptance, list):
        return []
    return [value for flag, value in zip(acceptance, acceptance[1:]) if flag == ACCEPTANCE_ISSUE and value.isdigit()]


def check_acceptance(values: Mapping[str, Value]) -> None:
    """渡した `acceptance` の並びに `--issue`・`--run` が無いか、旗の後に値が無ければ `RouteError`（`acceptance_args.lack`）。

    既定の補いは値を渡さなかったときだけ働くため、欠けた並びはプランを組む時点に断る（#3879 決定 6）。
    """
    reason = acceptance_args.lack(values.get(acceptance_args.PARAM))
    if reason is not None:
        raise RouteError(reason)


def launched(t: Template, values: Mapping[str, Value], *, issues: Sequence[str] = ()) -> tuple[dict[str, Value], dict[str, Value]]:
    """`values` に起動の補い（`launch_values`）を足して `acceptance` を検査（`check_acceptance`）した値と、補った値。

    単発の経路（`_write_plan`）と工程から組む経路（`ndf.progress.invoke.template_values`）で共有する。`issues` は工程の
    入力の課題の並びで、まとめた単位の `acceptance` を課題ごとの `--issue` にする（#3908 の決定 7）。補った値は、
    `{{review}}` が既定の起動かを呼び手が見分けるために返す。検査に通らなければ `RouteError`。
    """
    filled = launch_values(t, values, issues=issues)
    out = {**values, **filled}
    check_acceptance(out)
    return out, filled


def _omitted(t: Template, out: Mapping[str, Value], name: str) -> bool:
    """テンプレートが差し込み `name` を使い、まだ値が無いか。"""
    return name in t.params and name not in out


def derived(t: Template, given: Mapping[str, Value], cwd: Path) -> dict[str, Value]:
    """省いた `repo`・`worktree`・`remote`・`base`・`merge_method` を打った場所から決めて足す（決まらなければ足さない。
    `base` はブランチ戦略の設定から決め、決まらなければ `RouteError`）。"""
    return derived_merge_method(t, derived_locally(t, given, cwd))


def derived_locally(t: Template, given: Mapping[str, Value], cwd: Path) -> dict[str, Value]:
    """`derived` のうち手元（git と設定ファイル）だけで決まる `repo`・`remote`・`worktree`・`base` を足す。GitHub を呼ばない。

    設計 PR のレビュー（`REVIEW_SOURCES`）の `base` は設計 PR の今のマージ先なので、ここでは決めない（`launch_values` が読む）。
    """
    out = dict(given)
    if _omitted(t, out, "repo"):
        out["repo"] = repo_root(cwd)
    if _omitted(t, out, "remote") and "repo" in out:
        out["remote"] = _remote_of_repo(Path(str(out["repo"])))
    if _omitted(t, out, "worktree") and isinstance(out.get("branch"), str):
        out["worktree"] = str(_worktrees_dir(Path(str(out["repo"]))) / out["branch"])
    if _omitted(t, out, "base") and "repo" in out and t.name not in REVIEW_SOURCES:
        out["base"] = default_base(Path(str(out["repo"])))
    return out


def _worktrees_dir(repo: Path) -> Path:
    """開発の worktree の親（保存先の表の行 `worktrees`。linked worktree の `repo` でもメインディレクトリの下）。"""
    try:
        return places.resolve("worktrees", repo)
    except places.PlaceError as exc:
        raise RouteError(f"作業場所の保存先を求められない: {exc}") from None


def merge_base(values: Mapping[str, Value]) -> Optional[str]:
    """マージの方式を決めるマージ先。`base`、承認した PR をマージするテンプレートは承認した `approved_base`。"""
    held = values["base"] if "base" in values else values.get("approved_base")
    return held if isinstance(held, str) and held else None


# `ndf ci merge` に足す、merge queue でも渡した方式でのマージを求めるフラグ（`REQUIRE_METHOD_FLAG`）を入れる差し込みの名前
METHOD_REQUIRE = "merge_method_require"


def derived_merge_method(t: Template, given: Mapping[str, Value], *, raise_passing: bool = False) -> dict[str, Value]:
    """省いた `merge_method` を `base` のブランチで許された方式から決めて足す（GitHub を呼ぶ。読めなければ足さない）。
    渡された `merge_method` には、`merge_method_require` を省いていれば `--require-method` を入れる（利用者が選んだ方式）。

    `raise_passing` は `default_merge_method` へ渡す（真なら打ち直せば通りうる GitHub の失敗を上げる）。
    """
    out = dict(given)
    if "merge_method" in out and _omitted(t, out, METHOD_REQUIRE):
        # 利用者が渡した方式は、merge queue でもその方式でのマージを求める（補った方式はキューの方式に従う。既定の空の並び）
        out[METHOD_REQUIRE] = [REQUIRE_METHOD_FLAG]
    base = merge_base(out)
    if _omitted(t, out, "merge_method") and "repo" in out and base:
        asked: dict[str, Any] = {"slug": str(out["approved_repo"])} if out.get("approved_repo") else {}
        method = default_merge_method(Path(str(out["repo"])), base, _given_remote(out), raise_passing=raise_passing, **asked)
        if method is not None:
            out["merge_method"] = method
    return out


def _check_worktree(t: Template, given: Mapping[str, Value], values: Mapping[str, Value]) -> None:
    """省いて決めた作業場所が使えなければ `RouteError`（ランナーがリポジトリの根へ倒れて別のチェックアウトを変えないため）。"""
    if "worktree" in t.params and "worktree" not in given and "worktree" in values:
        location = str(values["worktree"])
        if not steps.usable_worktree(location):
            raise RouteError(f"省いた作業場所 {location} が使える worktree でない。作るか --set worktree=<path> で渡す")


def _split(flag: str, pair: str) -> tuple[str, str]:
    name, sep, value = pair.partition("=")
    if not sep or not name:
        raise RouteError(f"{flag} は <名前>=<値> で渡す: {pair}")
    return name, value


def _pairs(sets: Optional[list[str]], adds: Optional[list[str]]) -> dict[str, Value]:
    """`--set`（文字列）と `--add`（並びへ 1 つ足す）の値。同じ名前を両方で渡せば `RouteError`。"""
    values: dict[str, Value] = dict(_split("--set", pair) for pair in (sets if sets is not None else []))
    lists: dict[str, list[str]] = {}
    for pair in adds if adds is not None else []:
        name, value = _split("--add", pair)
        lists.setdefault(name, []).append(value)
    both = sorted(set(values) & set(lists))
    if both:
        raise RouteError(f"--set と --add の両方で渡した: {', '.join(both)}")
    return {**values, **lists}


def _declared_settings(values: Mapping[str, Value]) -> Optional[tuple[Path, object]]:
    """埋める先のリポジトリ（`repo`、無ければ打った場所）の設定の（パス, 値）。無い・読めなければ None。

    工程から組むプラン（`ndf.progress.invoke.plan_path`）と同じく、設定がテストを CI に寄せれば手元のテストのステップを外す
    （PR 3590 の指摘）。読んだ値は、静的解析の判定が同じファイルに行き着けば使い回す（PR 5191 の指摘 r2-7）。
    """
    repo = values.get("repo")
    location = Path(repo) if isinstance(repo, str) and repo else Path.cwd()
    try:
        return declared.read_ndf_settings(location)
    except declared.NdfSettingsError:  # noqa: NDF401 ファイル: 読めない設定はセクションが無いとして扱う（declared.test_section と同じ）
        return None


def _write_plan(a: argparse.Namespace) -> tuple[Template, Path]:
    t = choose(a.purpose)
    given, held = _split_worker_only(t, _pairs(a.sets, a.adds))
    values, _ = launched(t, derived(t, given, Path.cwd()))
    _check_worktree(t, given, values)
    found = _declared_settings(values)
    local, lint_on = plan_switches(t.plan, found[1] if found is not None else None, plan_workdir(values), known=found)
    _check_worker_only(t, given, held, local, lint_on)
    plan = render(t, values, local_tests=local, lint=lint_on)
    work = work_values(t, given, {**values, **held}, local, lint_on)
    if work is not None:
        plan[worker_kinds.PLAN_KEY] = work
    out = Path(a.out)
    _publish(out, plan)
    return t, out


def _cmd_render(a: argparse.Namespace) -> int:
    t, out = _write_plan(a)
    item = {"kind": "path", "path": str(out)}
    nxt = result.command("plan", "next", str(out))
    return result.emit(result.result(TOOL, OK, f"テンプレート {t.name} からプラン {out} を書いた", [item], next=nxt))


def _cmd_run(a: argparse.Namespace) -> int:
    _, out = _write_plan(a)
    return plan_cli.main(["next", str(out)])


def _cmd_templates(_: argparse.Namespace) -> int:
    found = templates().values()
    items = [{"kind": "template", "name": t.name, "purpose": t.purpose, "params": list(t.params)} for t in found]
    return result.emit(result.result(TOOL, OK, f"テンプレートが {len(items)} 本ある", items, {"templates": len(items)}))


def _invalid(detail: str) -> int:
    return result.emit(result.stopped(TOOL, "invalid", detail))


def _stopped_key(a: argparse.Namespace) -> str:
    """結果ファイルの同じ原因のキー。読めない・止まった結果でなければ `RouteError`。"""
    found = local_tests.read_result(a.result, "結果", RouteError)
    key = cause_key(found) if found is not None else None
    if key is None:
        raise RouteError(f"結果 {a.result} は止まった結果でない")
    return key


def _cmd_repeat(a: argparse.Namespace) -> int:
    try:
        key = _stopped_key(a)
    except RouteError as exc:
        return _invalid(str(exc))
    log = Path(a.log)
    history = read_keys(log)
    same_cause = int(limits.value(REPEAT_LIMIT, "same_cause"))
    count = streak(history, key) + 1
    append_key(log, key)
    metrics = {"streak": count, "same_cause": same_cause}
    if repeated(history, key, same_cause):
        detail = f"同じ原因が {count} 回続いた（上限 {same_cause}）: {key}"
        return result.emit(result.stopped(TOOL, "fix_limit", detail, instance=key, metrics=metrics))
    return result.emit(result.result(TOOL, OK, f"同じ原因は {count} 回目（上限 {same_cause}）", metrics=metrics))


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ndf route", description="プランのテンプレートを選んで埋める・同じ原因の続きを数える")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("templates", help="テンプレートの一覧").set_defaults(fn=_cmd_templates)
    for name, fn, text in (("render", _cmd_render, "テンプレートを選んで埋める"), ("run", _cmd_run, "埋めたプランを流す")):
        r = sub.add_parser(name, help=text)
        r.add_argument("purpose")
        r.add_argument("--out", required=True)
        r.add_argument("--set", dest="sets", action="append")
        r.add_argument("--add", dest="adds", action="append")
        r.set_defaults(fn=fn)
    rp = sub.add_parser("repeat", help="同じ原因の続きを数える")
    rp.add_argument("--result", required=True)
    rp.add_argument("--log", required=True)
    rp.set_defaults(fn=_cmd_repeat)
    tp = sub.add_parser("test", help="手元のテストを打ち、落ちを test_failed にする")
    tp.add_argument("--result")
    tp.add_argument("--failed-from")
    tp.add_argument("--causes-log", help=local_tests.CAUSES_LOG_HELP)
    tp.add_argument("command", nargs="?")
    tp.set_defaults(fn=local_tests.cmd_test)
    lp = sub.add_parser("lint", help="設定の静的解析の suite を push の前に打ち、落ちを check_failed にする")
    lp.add_argument("--result", required=True)
    lp.add_argument("--log-dir", required=True)
    lp.add_argument("--causes-log", required=True)
    lp.set_defaults(fn=lint.cmd_lint)
    return p


def main(argv: list[str]) -> int:
    try:
        a = _parser().parse_args(argv)
    except SystemExit as exc:
        return causes.exit_code("invalid") if exc.code else exit_codes.code_of("ok")
    try:
        return a.fn(a)
    except RouteError as exc:
        return _invalid(str(exc))
    except git.GitError as exc:
        return result.emit(result.stopped(TOOL, "precondition", str(exc)))
    except github.GitHubError as exc:
        return result.emit(result.stopped(TOOL, "transient" if exc.passing else "precondition", str(exc)))
