"""`ndf ci queue-setup`: merge queue の検査を使える構成（照らせる構成）を整える変更を読み、提示し、許可の回答を記録する（#5099 の決定 4）。

足せる変更は、規則の保存先で 2 つに分ける。それぞれ別の識別子を持ち、別々に提示・許可する（A の許可で B は適用できない）。

- 変更 A: リポジトリのルールセットの `merge_queue` の規則のグループの方式を `ALLGREEN` にする（条件 1）
- 変更 B: 組織のルールセット（`--org`）へ、固定先のコピーを SHA で固定する `workflows` の規則と、必須のチェック `ndf-release-config`
  （発行元は GitHub Actions）を足す（条件 2・3）。B1〜B6 の適用条件を全部満たすときだけ出す

引数なしは読み取りだけを行う。`--permit --present` は提示のコメントを、`--permit --answer` は利用者の回答（設計承認ゲート・
リリース承認ゲート・会話）を記録した許可のコメントを書く。`--apply`（許可を確かめて書き換える）は `ci_setup_apply` が持つ。
記録の書式・識別子・信用の判定は `core.ruleset_permission` が持つ。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import ci_queue_check, identity
from ndf.adapters import github_queue, github_rules
from ndf.adapters.github import GitHub, GitHubError
from ndf.adapters.github_pulls import account_id_of
from ndf.adapters.github_rules import REQUIRED_RULE
from ndf.adapters.publish import Publisher
from ndf.ci_queue import TOOL
from ndf.contracts import result
from ndf.core import branch_strategy, merge_approval, places, production_merge
from ndf.core import ruleset_permission as rp
from ndf.core.merge_method import ALLGREEN, MERGE_QUEUE_RULE, QUEUE_CHECK, QUEUE_TEMPLATE, QUEUE_TEMPLATE_NAME, WORKFLOWS_RULE
from ndf.core.merge_method import queue_checkable, queue_workflow

SUBCOMMAND = ("ci", "queue-setup")
# 状態の語（`outputs.missing` の `state`）。blocked は利用者が直せない、pending は手順を踏めば足せる
BLOCKED, PENDING = "blocked", "pending"
# テンプレートの中で、NDF のリリースタグ名を入れる場所を示す文字列
NDF_TAG = "NDF_TAG"
_TAG = re.compile(r"ndf--v\d+\.\d+\.\d+")
# テンプレートが呼ぶコマンドのソース（リポジトリの根から）と、そのソースにあるはずの引数
_QUEUE_CHECK_SOURCE = Path(ci_queue_check.__file__).resolve().relative_to(identity.ROOT.parents[1]).as_posix()
_QUEUE_CHECK_ARGS = ('"queue-check"', '"--repo"', '"--group-head"', '"--group-base"', '"--head-ref"')
_WORKFLOWS_DIR = ".github/workflows"
# `--on` に受ける、提示・回答のコメントか PR・Issue の URL。コメントの URL は末尾の `#issuecomment-<ID>` でコメントを指す
_ON_URL = re.compile(r"^https://[^/]+/(?P<repo>[^/]+/[^/]+)/(?:pull|issues)/(?P<number>\d+)(?:[/?#].*)?$")
_ON_COMMENT = re.compile(r"#issuecomment-(?P<comment>\d+)$")
# 非公開・社内の固定先を、組織のほかのリポジトリが実行できる共有設定
_SHARED = ("organization", "enterprise")


Applier = Callable[[GitHub, argparse.Namespace], dict]


class Stop(Exception):
    """`kind`（停止理由の表の語）で止める。`nxt` は止まった後に打つコマンド（`result.command` の値。無ければ None）。"""

    def __init__(self, kind: str, detail: str, nxt: Optional[dict] = None) -> None:
        super().__init__(detail)
        self.kind, self.detail, self.nxt = kind, detail, nxt


class Target(NamedTuple):
    """変更の対象。`ruleset` は本番ブランチに当たるリポジトリのルールセット（変更 A。無ければ None）、`org_scope` は組織の
    ルールセット（変更 B。`--org` が無ければ None）。固定先（`workflow_*`）は B のときだけ使う。"""

    repo: str
    base: str
    ruleset: Optional[rp.Scope]
    org_scope: Optional[rp.Scope]
    workflow_repo: str = ""
    workflow_path: str = ""
    workflow_sha: str = ""
    # 本番ブランチに当たる規則の一覧（`rules/branches/<base>`）。対象を決めるときに 1 回だけ読み、読み取りでも使い回す
    rules: tuple[dict, ...] = ()


class Change(NamedTuple):
    """足せる変更。`id` は `rp.change_id` の識別子、`reach` はその計算に使った実際の適用範囲（提示に同じ値を渡す）。
    `added` は更新に使う規則の全体（B では組織のルールセットの既存の項目を含む）。`shown` は提示のコメントに載せる、今回足す差分だけ
    （空なら `added` を載せる）。既存の項目は公開先のコメントに載せず、`added` の全体は識別子（`rp.change_id`）が縛る。"""

    id: str
    kind: str
    added: tuple[dict, ...]
    removed: tuple[dict, ...] = ()
    scope: Optional[rp.Scope] = None
    impact: str = ""
    reach: Any = None
    shown: tuple[dict, ...] = ()
    # ルールセットの最終更新の時刻（`updated_at`）。同じ提示はこれより後にしか書かれないので、打ち直しの確かめはこれより後の
    # コメントだけを読む（`_own_same`）。読めなければ空で、全部を読む
    since: str = ""
    # 変更 B の固定先（名前・パス・SHA）を提示に載せてよいか（`_disclose_pin`）。偽なら `shown` の固定先の項目も伏せてある
    disclose_pin: bool = False
    # 識別子を計算したときに読んだルールセットの本体。適用はこの値を基準にして書き込みの本体を組み、書き込みの後の値と比べる
    base: Optional[dict] = None


class Unmet(NamedTuple):
    """満たさない条件。`code` は `B1`〜`B6`・条件の番号（`1`・`2・3`）・`reach`（適用範囲を読み切れない）。"""

    code: str
    reason: str
    fix: str
    blocked: bool


class TemplateFacts(NamedTuple):
    """固定先のコピー。`same` は `NDF_TAG` の置換を除いて配ったテンプレートと同一か、`tag_ok` は置換した値が NDF のリリースタグとして
    解決でき、そのバージョンのソースにテンプレートが呼ぶコマンドと引数があるか。`problem` は満たさない理由（満たせば空）。"""

    repo: str
    path: str
    sha: str
    repo_id: int
    same: bool
    tag: str
    tag_ok: bool
    problem: str
    # 固定先の公開範囲（`GET /repos/{repo}` の `visibility`）。読めなければ空で、提示は固定先の名前を伏せる
    visibility: str = ""


class Survey(NamedTuple):
    changes: list[Change]
    missing: list[Unmet]
    template: Optional[TemplateFacts]


# --- 引数 ----------------------------------------------------------------------------------------------------------------


def add_queue_setup(sub: Any, hub_of: Callable[[argparse.Namespace], GitHub], apply_change: Applier) -> None:
    """サブコマンド `queue-setup` の引数。`hub_of` は引数から GitHub の読み書きを作り、`apply_change` は `--apply` を行う（`ci_setup_apply.apply`）。"""
    q = sub.add_parser(
        "queue-setup",
        help="merge queue の検査を使える構成へ整える変更（A・B）を読み、提示し、利用者の許可を記録する（#5099）",
    )
    q.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin（--on が URL なら、その URL のリポジトリ）")
    q.add_argument("--base", help=f"本番ブランチ。省けば対象のリポジトリの既定ブランチの {production_merge.PROJECT_FILE} から読む")
    q.add_argument("--ruleset", type=int, help="ルールセットの ID（対象が 1 つに決まらないとき。--org があれば組織のルールセット）")
    q.add_argument("--org", help="組織のルールセットを持てる組織の名前（変更 B の対象）")
    q.add_argument(
        "--workflow-repo", default="", help="組織のルールセットで使うワークフローのファイルを置くリポジトリ（<所有者>/<リポジトリ>）"
    )
    q.add_argument(
        "--workflow-path",
        default="",
        help=(
            "組織のルールセットで使うワークフローのファイル。--workflow-repo で指定したリポジトリのルートからの相対パスを指定する。"
            f"ファイル名は {QUEUE_TEMPLATE_NAME}"
        ),
    )
    q.add_argument("--permit", action="store_true", help="許可の記録（--present か --answer のどちらか一方と使う）")
    q.add_argument("--present", action="store_true", help="--permit と使う。変更の提示のコメントを --on に書く")
    q.add_argument("--answer", action="store_true", help="--permit と使う。利用者の回答を許可のコメントとして --on に書く")
    q.add_argument("--apply", action="store_true", help="許可した変更をルールセットへ書き込む（許可の next）")
    q.add_argument(
        "--on",
        help=(
            "提示・許可を書く PR か Issue の番号（--repo のもの）か URL。--answer は提示のコメントの URL（提示の outputs.presentation.url）"
            "を渡せば、コメントの数によらずその提示を直接読む"
        ),
    )
    q.add_argument("--change", help="変更の識別子（読み取りの outputs.changes の change）")
    q.add_argument("--presentation", help="--answer: 提示のハッシュ（提示の outputs.presentation.hash）")
    q.add_argument("--by", help="--answer: 承認した人のアカウント")
    q.add_argument("--route", choices=rp.ROUTES, help="--answer: 承認の経路")
    q.add_argument("--evidence", default="", help="--answer: design_gate・release_gate の人の承認の記録の URL（chat では渡さない）")
    q.add_argument(
        "--quote",
        default="",
        help="--answer: chat の回答の原文（承認の文だけ。空白の違いは受ける）。コメントには承認の文と日時とハッシュだけを載せる",
    )
    q.add_argument("--answered-at", default="", help="--answer: chat の回答の日時（時差付きの ISO 8601）")
    q.set_defaults(run=lambda args: run_setup(hub_of, args, apply_change))


def _on_ref(value: str) -> Optional[tuple[Optional[str], int, Optional[int]]]:
    """`--on` の値を（リポジトリ、番号、コメントの ID）にする。番号だけならリポジトリは None、コメントの URL でなければコメントの ID は
    None。読めなければ None。"""
    text = value.strip().removeprefix("#")
    if text.isascii() and text.isdigit():
        return None, int(text), None
    m = _ON_URL.match(value.strip())
    if m is None:
        return None
    comment = _ON_COMMENT.search(value.strip())
    return m["repo"], int(m["number"]), (int(comment["comment"]) if comment else None)


def _bad_args(args: argparse.Namespace) -> Optional[str]:
    """引数の組み合わせの誤り（無ければ None）。"""
    gate = args.route in (rp.DESIGN_GATE, rp.RELEASE_GATE)
    wrong = [
        (args.present and args.answer, "--present と --answer は同時に付けない"),
        (args.apply and (args.permit or not (args.on and args.change)), "--apply には --on と --change を付け、--permit は付けない"),
        (args.permit != (args.present or args.answer), "--permit には --present か --answer のどちらか一方を付ける"),
        (args.permit and not (args.on and args.change), "--permit には --on と --change が要る"),
        (args.answer and not (args.presentation and args.by and args.route), "--answer には --presentation・--by・--route が要る"),
        (args.answer and gate and not args.evidence, f"--route {args.route} には --evidence（人の承認の記録の URL）が要る"),
        (
            args.answer and args.route == rp.CHAT and not (args.quote and args.answered_at),
            "--route chat には --quote（回答の原文）と --answered-at（回答の日時）が要る",
        ),
    ]
    return next((why for bad, why in wrong if bad), None)


def run_setup(hub_of: Callable[[argparse.Namespace], GitHub], args: argparse.Namespace, apply_change: Applier) -> dict:
    """`--on` の URL からリポジトリを決めて GitHub の読み書きを作り、`queue_setup`（`--apply` は `apply_change`）を打つ。止める理由は結果 JSON にする。"""
    bad = _bad_args(args)
    if bad is not None:
        return result.stopped(TOOL, "invalid", bad)
    args.on_number = args.on_comment = None
    try:
        if args.on is not None:
            got = _on_ref(args.on)
            if got is None:
                return result.stopped(TOOL, "invalid", f"--on {args.on} は番号か、PR・Issue（のコメント）の URL でない")
            repo, args.on_number, args.on_comment = got
            if repo is not None and args.repo is not None and repo.lower() != args.repo.lower():
                raise Stop("precondition", f"--on のリポジトリ {repo} と --repo {args.repo} が違う")
            if repo is not None:
                args.repo = repo
        return (apply_change if args.apply else queue_setup)(hub_of(args), args)
    except Stop as stop:
        return result.stopped(TOOL, stop.kind, stop.detail, **({"next": stop.nxt} if stop.nxt is not None else {}))


def queue_setup(hub: GitHub, args: argparse.Namespace) -> dict:
    """引数の組み合わせで、読み取り・提示・回答に振り分ける。足せる変更が無いのに `--permit` を打てば何も書かずに止まる。"""
    if args.answer and args.route == rp.CHAT and args.evidence:
        raise Stop("precondition", "--route chat では --evidence を渡さない（回答のコメントの URL が証跡になる）")
    shown, presented = _presentation_of(hub, args) if args.answer else (None, None)
    target = resolve_target(hub, args, shown)
    found = survey_setup(hub, target)
    if not args.permit:
        return _survey_result(target, found)
    change = _wanted(target, found, args.change)
    if shown is None:
        return present(hub, target, change, int(args.on_number))
    return answer(hub, args, shown, presented)


def _wanted(target: Target, found: Survey, wanted: str) -> Change:
    """今のルールセットから計算した変更のうち、識別子が `wanted` のもの。無ければ `precondition`（変更が 0 件なら `nothing_to_change`）。
    今の読み取りで満たさない条件（B1〜B6 など）があれば、その理由と直し方を停止理由に書き、`next` に準備の後の読み取りを返す。"""
    for c in found.changes:
        if c.id == wanted:
            return c
    pending = [u for u in found.missing if not u.blocked]
    lacks = "".join(f" {u.code}: {u.reason}（直し方: {u.fix}）。" for u in found.missing)
    nxt = result.command(*SUBCOMMAND, *target_argv(target, "")) if pending else None
    if not found.changes:
        raise Stop("precondition", f"nothing_to_change: 足せる変更が無い（提示・許可・更新のどれも作らない）。{lacks}".rstrip(), nxt)
    ids = "、".join(f"{c.kind}={c.id}" for c in found.changes)
    detail = f"変更の識別子 {wanted} が今のルールセットから計算した変更（{ids}）と違う。読み取りから打ち直す。{lacks}"
    raise Stop("precondition", detail.rstrip(), nxt if nxt is not None else result.command(*SUBCOMMAND, *target_argv(target, "")))


# --- 対象 ----------------------------------------------------------------------------------------------------------------


def _same_name(a: Optional[str], b: Optional[str]) -> bool:
    return str(a).lower() == str(b).lower()


def _from_shown(args: argparse.Namespace, shown: rp.Record) -> tuple[dict, Optional[int], Optional[int]]:
    """提示の記録の対象を、渡された引数と照らす。違えば `precondition`。返すのは対象の値と、リポジトリ・組織のルールセットの ID の指定。"""
    scope = rp.record_scope(shown)
    if scope is None:
        raise Stop("precondition", "提示の記録の対象を読めない")
    pinned = bool(shown.raw(rp.PIN_REPO))
    pin = (shown.lossless(rp.PIN_REPO), shown.lossless(rp.PIN_PATH), shown.lossless(rp.PIN_SHA)) if pinned else ("", "", "")
    if pinned and rp.pin_repo_hidden(pin[0]):
        # 提示が固定先（名前・パス・SHA）を伏せている: 提示の next が渡す --workflow-repo と --workflow-path を使い、SHA は今の値を
        # 読む。突き合わせは変更の識別子で行う（固定先が提示の時と違えば、計算し直した識別子が --change と合わず `_wanted` で止まる）
        if not (args.workflow_repo and args.workflow_path):
            raise Stop("precondition", "提示は固定先を伏せている。提示の next の --workflow-repo と --workflow-path を付けて打ち直す")
        pin = (args.workflow_repo, args.workflow_path, "")
    got = {
        "repo": scope.repo,
        "base": shown.lossless(rp.BASE),
        "org": scope.org,
        "workflow_repo": pin[0],
        "workflow_path": pin[1],
        "workflow_sha": pin[2],
    }
    differ = [
        f"--{name.replace('_', '-')}"
        for name in ("repo", "base", "org", "workflow_repo", "workflow_path")
        if getattr(args, name) not in (None, "") and not _same_name(getattr(args, name), got[name])
    ]
    if args.ruleset is not None and args.ruleset != scope.ruleset_id:
        differ.append("--ruleset")
    if differ:
        raise Stop("precondition", f"渡した対象（{'・'.join(differ)}）が提示の対象と違う。提示の next の引数で打ち直す")
    kind = shown.raw(rp.KIND)
    return got, (scope.ruleset_id if kind == "A" else None), (scope.ruleset_id if kind == "B" else None)


def _production_of(hub: GitHub, repo: str) -> str:
    """対象のリポジトリの既定ブランチの設定の本番ブランチ。読めなければ `precondition`（`--base` を求める）。"""
    name = production_merge.PROJECT_FILE
    try:
        default = github_rules.default_branch_of(hub.rest("GET", f"/repos/{repo}"))
        text = github_queue.repo_file_text(hub, repo, name, default) if default else None
        if text is None:
            raise ValueError("ファイルが無い")
        return branch_strategy.of_project(json.loads(text)).production
    except (GitHubError, TypeError, ValueError, branch_strategy.StrategyError) as exc:
        raise Stop("precondition", f"{repo} の本番ブランチを {name} から読めない（{exc}）。--base で渡す") from None


def _single(found: list[dict], hint: Optional[int], what: str) -> Optional[int]:
    if hint is not None:
        found = [r for r in found if r["id"] == hint]
    if len(found) > 1:
        ids = "、".join(str(r["id"]) for r in found)
        raise Stop("precondition", f"本番ブランチに当たる{what}が 1 つに決まらない（{ids}）。--ruleset で指す")
    if hint is not None and not found:
        raise Stop("precondition", f"--ruleset {hint} は本番ブランチに当たる{what}でない")
    return found[0]["id"] if found else None


def resolve_target(hub: GitHub, args: argparse.Namespace, shown: Optional[rp.Record]) -> Target:
    """対象（リポジトリ・本番ブランチ・ルールセット・組織・固定先）を決める。提示の記録があればそれを使い、渡された引数と違えば `precondition`。"""
    if shown is not None:
        got, hint_repo, hint_org = _from_shown(args, shown)
    else:
        got = {k: getattr(args, k) for k in ("repo", "base", "org", "workflow_repo", "workflow_path")} | {"workflow_sha": ""}
        hint_repo, hint_org = (None, args.ruleset) if args.org else (args.ruleset, None)
    repo = got["repo"] if got["repo"] else hub.repo
    base = got["base"] if got["base"] else _production_of(hub, repo)
    org = got["org"]
    try:
        rules = _sibling(hub, repo).branch_rules(base)
        candidates = github_rules.find_rulesets(hub, repo, None, base, rules)
        with_queue = [r for r in candidates if MERGE_QUEUE_RULE in r["types"]]
        rid = _single(with_queue if with_queue else candidates, hint_repo, "リポジトリのルールセット")
        oid = _single(github_rules.find_rulesets(hub, repo, org, base, rules), hint_org, f"組織 {org} のルールセット") if org else None
    except GitHubError as exc:
        raise Stop("github", f"{repo} の {base} に当たる規則を読めない（{exc}）") from None
    if org and oid is None:
        raise Stop("precondition", f"{repo} の {base} に当たる組織 {org} のルールセットが無い（組織のルールセットを作ってから打ち直す）")
    wrepo, wpath = got["workflow_repo"], got["workflow_path"]
    sha = got["workflow_sha"] if got["workflow_sha"] else _latest_sha(hub, wrepo, wpath)
    return Target(
        repo,
        base,
        rp.Scope(repo, None, rid) if rid is not None else None,
        rp.Scope(repo, org, oid) if org and oid is not None else None,
        wrepo,
        wpath,
        sha,
        tuple(rules),
    )


def _latest_sha(hub: GitHub, repo: str, path: str) -> str:
    """固定先のパスを最後に変えたコミット（既定ブランチ）。指されていない・読めなければ空。"""
    if not (repo and path):
        return ""
    try:
        got = hub.rest("GET", f"/repos/{repo}/commits", params={"path": path, "per_page": 1})
    except GitHubError:  # noqa: NDF401 ネットワーク: 読めなければ固定先が無いとして B2・B3 で止まる
        return ""
    sha = got[0].get("sha") if isinstance(got, list) and got and isinstance(got[0], dict) else None
    return sha if isinstance(sha, str) else ""


def target_argv(target: Target, kind: str) -> list[str]:
    """次に打つコマンドに付ける対象の引数。A はリポジトリのルールセット、B は組織のルールセットと固定先、空は読み取りの打ち直し。"""
    argv = ["--repo", target.repo, "--base", target.base]
    org = target.org_scope
    if kind == "B" and org is not None:
        argv += ["--org", str(org.org), "--ruleset", str(org.ruleset_id)]
    elif kind == "A" and target.ruleset is not None:
        argv += ["--ruleset", str(target.ruleset.ruleset_id)]
    elif kind == "" and org is not None:
        argv += ["--org", str(org.org), "--ruleset", str(org.ruleset_id)]
    if kind != "A" and org is not None and target.workflow_repo and target.workflow_path:
        argv += ["--workflow-repo", target.workflow_repo, "--workflow-path", target.workflow_path]
    return argv


# --- 読み取り ------------------------------------------------------------------------------------------------------------


def _read_scope(hub: GitHub, scope: rp.Scope) -> dict:
    """ルールセットを読む。権限が無い（401・403・404）なら、要る権限を停止理由に書いて `github` で止まる。"""
    try:
        return github_rules.read_ruleset(hub, scope)
    except GitHubError as exc:
        if exc.status in (401, 403, 404):
            path, need = github_rules.ruleset_path(scope), github_rules.need_of(scope)
            raise Stop("github", f"ルールセット {path} を読めない（{exc.status}）。トークンに {need} の権限が要る") from None
        raise


def _rules_of(ruleset: dict) -> list[dict]:
    got = ruleset["rules"] if "rules" in ruleset else None
    return [r for r in got if isinstance(r, dict)] if isinstance(got, list) else []


def _updated_at(ruleset: dict) -> str:
    """ルールセットの最終更新の時刻（`updated_at`）。無ければ空。"""
    got = ruleset["updated_at"] if "updated_at" in ruleset else None
    return got if isinstance(got, str) else ""


def _reach(hub: GitHub, scope: rp.Scope, ruleset: dict) -> rp.RulesetReach:
    conditions = ruleset[rp.CONDITIONS] if rp.CONDITIONS in ruleset else {}
    return rp.RulesetReach(*github_rules.ruleset_reach(hub, scope, conditions))


def _allgreen(rules: Sequence[dict]) -> Optional[bool]:
    """規則の一覧の merge queue のグループの方式が ALLGREEN か。merge queue の規則が無ければ None。"""
    queues = [r.get("parameters") for r in rules if r.get("type") == MERGE_QUEUE_RULE]
    if not queues:
        return None
    return any(isinstance(p, dict) and p.get("grouping_strategy") == ALLGREEN for p in queues)


def change_a(rules: Sequence[dict], ruleset: dict) -> Optional[Change]:
    """本番ブランチの規則 `rules` のグループの方式が ALLGREEN でなく、リポジトリのルールセット `ruleset` が merge queue の規則を
    持つとき、その規則のグループの方式を ALLGREEN にする変更 A（識別子と対象は呼び手が足す）。"""
    if _allgreen(rules) is not False:
        return None
    own = [r for r in _rules_of(ruleset) if r.get("type") == MERGE_QUEUE_RULE]
    if not own or _allgreen(own):
        return None
    params = dict(own[0]["parameters"]) if isinstance(own[0].get("parameters"), dict) else {}
    params["grouping_strategy"] = ALLGREEN
    return Change("", "A", ({"type": MERGE_QUEUE_RULE, "parameters": params},))


def change_b(target: Target, ruleset: Optional[dict], unmet: Sequence[Unmet], added: Sequence[dict] = ()) -> Optional[Change]:
    """組織のルールセットを持てて、B1〜B6 を全部満たすときだけ、変更 B（足す規則は `added`。識別子は呼び手が足す）。"""
    if target.org_scope is None or ruleset is None or unmet or not added:
        return None
    return Change("", "B", tuple(added), scope=target.org_scope)


def _with_item(current: Sequence[dict], kind: str, defaults: dict, item: dict) -> dict:
    """組織のルールセットの今の規則 `current` のうち種類 `kind` の規則に、項目 `item` を足した規則。今の規則の項目と設定は
    そのまま保つ（同じ種類の規則を置き換えて書くので、NDF の項目だけにすると既存の必須 CI や固定したワークフローが外れる）。
    同じ項目が既にあれば足さない。その種類の規則が無ければ `defaults` の設定で作る。"""
    own = next((r for r in current if r.get("type") == kind), None)
    params = dict(own["parameters"]) if own is not None and isinstance(own.get("parameters"), dict) else dict(defaults)
    items = [i for i in params[kind] if isinstance(i, dict)] if isinstance(params.get(kind), list) else []
    params[kind] = items if item in items else [*items, item]
    return {"type": kind, "parameters": params}


def _b_items(template: TemplateFacts, app_id: int) -> tuple[dict, dict]:
    """変更 B で足す項目: 固定先のコピーを SHA で固定するワークフローと、発行元を GitHub Actions にした必須のチェック。"""
    return {"repository_id": template.repo_id, "path": template.path, "sha": template.sha}, {
        "context": QUEUE_CHECK,
        "integration_id": app_id,
    }


def _b_shown(template: TemplateFacts, app_id: int, disclose: bool) -> tuple[dict, ...]:
    """変更 B の提示に載せる差分: 足す項目だけの `workflows` と必須のチェックの規則（既存の項目と設定は載せない）。
    `workflows` の項目は固定先のリポジトリの ID（`repository_id`）を除き、`disclose`（`_disclose_pin`）が真ならパスと SHA を載せる。
    偽なら項目を伏せた形（`rp.HIDDEN_PIN`）にし、パスと SHA も載せない。提示は公開のリポジトリにも書くので、開示できない固定先の値と
    資源の ID を置かない（Value 17）。固定先を含む更新の全体は識別子（`rp.change_id`）が縛る。"""
    pinned, required = _b_items(template, app_id)
    pinned = {k: v for k, v in pinned.items() if k != "repository_id"} if disclose else rp.HIDDEN_PIN
    return (
        {"type": WORKFLOWS_RULE, "parameters": {WORKFLOWS_RULE: [pinned]}},
        {"type": REQUIRED_RULE, "parameters": {REQUIRED_RULE: [required]}},
    )


def _b_rules(template: TemplateFacts, app_id: int, current: Sequence[dict] = ()) -> list[dict]:
    """変更 B で更新に使う規則: `_b_items` の項目を、組織のルールセットの今の同じ種類の規則（`current`）の項目と設定を保って
    足した形にする（`_with_item`）。"""
    pinned, required = _b_items(template, app_id)
    return [
        _with_item(current, WORKFLOWS_RULE, {"do_not_enforce_on_create": False}, pinned),
        _with_item(current, REQUIRED_RULE, {"do_not_enforce_on_create": False, "strict_required_status_checks_policy": False}, required),
    ]


def _tag_supports(hub: GitHub, ndf_repo: str, tag: str) -> bool:
    """タグ `tag` が NDF のリリースタグとして解決でき、そのバージョンのソースにテンプレートが呼ぶコマンドと引数があるか。"""
    try:
        hub.rest("GET", f"/repos/{ndf_repo}/git/ref/tags/{tag}")
    except GitHubError:  # noqa: NDF401 ネットワーク: 解決できないタグは B3 を満たさない
        return False
    source = github_queue.repo_file_text(hub, ndf_repo, _QUEUE_CHECK_SOURCE, tag)
    return source is not None and all(a in source for a in _QUEUE_CHECK_ARGS)


def template_facts(hub: GitHub, target: Target) -> Optional[TemplateFacts]:
    """固定先のコピーを読み、配ったテンプレートと照らす（B2・B3 の材料）。固定先が指されていなければ None。"""
    if not (target.workflow_repo and target.workflow_path):
        return None
    facts = TemplateFacts(target.workflow_repo, target.workflow_path, target.workflow_sha, 0, False, "", False, "")
    try:
        info = hub.rest("GET", f"/repos/{target.workflow_repo}")
    except GitHubError as exc:
        return facts._replace(problem=f"固定先 {target.workflow_repo} を読めない（{exc}）")
    facts = facts._replace(
        repo_id=info["id"] if isinstance(info, dict) and isinstance(info.get("id"), int) else 0,
        visibility=info["visibility"] if isinstance(info, dict) and isinstance(info.get("visibility"), str) else "",
    )
    text = (
        github_queue.repo_file_text(hub, target.workflow_repo, target.workflow_path, target.workflow_sha) if target.workflow_sha else None
    )
    if text is None:
        return facts._replace(problem="固定先にコピーが無い")
    template = (identity.ROOT / QUEUE_TEMPLATE).read_text(encoding="utf-8")
    ref = re.search(r"^\s*ref:\s*(\S+)\s*$", text, re.M)
    tag = ref.group(1) if ref else ""
    if not tag or NDF_TAG in text or text != template.replace(NDF_TAG, tag):
        return facts._replace(tag=tag, problem="コピーが配ったテンプレートと違う（NDF_TAG の置換のほかに差がある、または NDF_TAG が残る）")
    ndf = re.search(r"^\s*repository:\s*(\S+)\s*$", template, re.M)
    ok = bool(_TAG.fullmatch(tag)) and ndf is not None and _tag_supports(hub, ndf.group(1), tag)
    problem = "" if ok else f"置換したタグ {tag} を、ndf ci queue-check を持つ NDF のリリースタグとして解決できない"
    return facts._replace(same=True, tag=tag, tag_ok=ok, problem=problem)


def _sibling(hub: GitHub, repo: str) -> GitHub:
    """同じ接続で、別のリポジトリを読み書きする GitHub。"""
    return hub if _same_name(repo, hub.repo) else type(hub)(repo, hub.api)


def _live_approval(hub: GitHub, number: int, base: str, head: str) -> bool:
    """PR が今の HEAD への有効な承認を持つか（`ndf ci merge` と同じ判定）。実行アカウントを読めなければ、安全側に真とする。"""
    viewer = hub.viewer()
    if viewer.account_id <= 0:
        return True
    target = merge_approval.MergeTarget(hub.repo, number, base, head)
    comments = hub.comments(number)
    rows = merge_approval.counted_rows(comments, viewer)
    return merge_approval.merge_judgment(rows, target, merge_approval.origin_states(comments, viewer, target, hub.trusts)) is not None


def _job_checks(text: Optional[str]) -> Optional[set[str]]:
    """workflow の定義が発行するチェックの名前（ジョブの `name`。無ければジョブ ID）。読めない・形が違えば None。"""
    if text is None:
        return None
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError

    try:
        doc = YAML(typ="safe").load(text)
    except YAMLError:  # noqa: NDF401 ファイル: 読めない定義は既存のコピーの有無を確かめられないとして呼び手が B を出さない
        return None
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(jobs, dict):
        return None
    return {j["name"] if isinstance(j, dict) and isinstance(j.get("name"), str) else str(k) for k, j in jobs.items()}


def _workflow_paths(hub: GitHub, repo: str) -> Optional[list[str]]:
    """`repo` の既定ブランチの `.github/workflows/` にある定義のパス。読めなければ None。GitHub は、ディレクトリが無いときも
    Contents を読む権限が無いときも 404 を返し、`repo_listing` はどちらも空にするので、空ならリポジトリの根を読み、
    読めたときだけディレクトリが無い（空）とする。"""
    try:
        files = github_queue.repo_listing(hub, repo, _WORKFLOWS_DIR)
        if not files and not isinstance(hub.rest("GET", f"/repos/{repo}/contents"), list):
            return None
    except GitHubError:  # noqa: NDF401 ネットワーク: 一覧か根を読めなければ権限が無いとして B5 を満たさない
        return None
    return [p for p in files if p.endswith((".yml", ".yaml"))]


def _has_copy(hub: GitHub, repo: str) -> Optional[bool]:
    """`repo` の既定ブランチの `.github/workflows/` に、チェック `ndf-release-config` を発行する定義があるか。見つけた時点で
    残りの定義は読まない。一覧か定義のどれかを読み切れず、見つからなければ None（既存のコピーが無いとは言えない）。"""
    paths = _workflow_paths(hub, repo)
    if paths is None:
        return None
    unread = False
    for path in paths:
        names = _job_checks(github_queue.repo_file_text(hub, repo, path))
        if names is None:
            unread = True
        elif QUEUE_CHECK in names:
            return True
    return None if unread else False


def _pending(code: str, reason: str, fix: str) -> Unmet:
    return Unmet(code, reason, fix, False)


def _per_repo(hub: GitHub, target: Target, repos: dict[str, list[str]]) -> tuple[list[str], list[str], list[str], list[str]]:
    """B1・B5・B6 の材料: ALLGREEN でないブランチ、既存のコピーを持つリポジトリ、既存のコピーの有無を読めないリポジトリ、
    承認済みで開いている PR。対象のリポジトリの本番ブランチは、対象を決めるときに読んだ規則（`target.rules`）を使い回す。"""
    not_green, copies, unread, approved = [], [], [], []
    for repo, branches in sorted(repos.items()):
        sib = _sibling(hub, repo)
        for branch in branches:
            try:
                known = _same_name(repo, target.repo) and branch == target.base
                green = _allgreen(list(target.rules) if known else sib.branch_rules(branch))
            except GitHubError:  # 読めないブランチは満たさないとして B を出さない
                green = False
            if green is False:
                not_green.append(f"{repo}:{branch}")
            approved += [f"{repo}#{n}" for n, head in sib.open_heads(branch) if _live_approval(sib, n, branch, head)]
        has = _has_copy(_sibling(hub, repo), repo)
        if has is None:
            unread.append(repo)
        elif has:
            copies.append(repo)
    return not_green, copies, unread, approved


def _template_unmet(template: Optional[TemplateFacts]) -> list[Unmet]:
    """B2・B3: 固定先の名前と、コピーの中身とタグ（読み済みの `template` だけで決まる）。"""
    if template is None or template.path.rsplit("/", 1)[-1] != QUEUE_TEMPLATE_NAME:
        fix = f"--workflow-repo と --workflow-path（ファイル名は {QUEUE_TEMPLATE_NAME}）で固定先を指す"
        return [_pending("B2", "固定先のコピーが指されていない、またはファイル名が違う", fix)]
    if template.problem:
        fix = f"NDF_TAG を NDF のリリースタグに書き換えたコピーを {template.repo} の {template.path} に置く PR を ndf ci merge で出す"
        return [_pending("B3", template.problem, fix)]
    return []


def _pinned_unmet(hub: GitHub, template: Optional[TemplateFacts], repos: list[str]) -> list[Unmet]:
    """B2・B3・B4: 固定先の名前、コピーの中身とタグ、適用対象のリポジトリから実行できるか。"""
    out = _template_unmet(template)
    if template is None or any(u.code == "B2" for u in out):
        return out
    try:
        reach = github_rules.workflow_reach(hub, template.repo)
        seen = hub.visibilities(repos) if reach.visibility != "public" else {}
    except GitHubError as exc:
        return [*out, _pending("B4", f"固定先の公開範囲か共有設定を読めない（{exc}）", "読める状態で読み取りを打ち直す")]
    owner = template.repo.split("/", 1)[0].lower()
    # 非公開（private）の固定先のワークフローを実行できるのは非公開のリポジトリだけで、社内（internal）の固定先は非公開と社内の
    # リポジトリが実行できる（GitHub のルールセットの workflows の規則の仕様）
    runnable = ("PRIVATE",) if reach.visibility == "private" else ("PRIVATE", "INTERNAL")
    # 共有設定 organization は同じ組織の、enterprise は同じ Enterprise のリポジトリだけが使える。Enterprise の所属は読めないので、
    # どちらも固定先と同じ組織のリポジトリだけを実行できるものとして数える
    bad = [
        r for r in repos
        if reach.visibility != "public"
        and (reach.access not in _SHARED or seen.get(r) not in runnable or r.split("/", 1)[0].lower() != owner)
    ]  # fmt: skip
    if bad:
        out.append(
            _pending(
                "B4",
                f"固定先 {template.repo} を実行できないリポジトリがある（{'、'.join(bad)}）",
                "固定先を適用先と同じ組織に置き、固定先の Actions のアクセス設定か公開範囲を直す",
            )
        )
    return out


def b_unmet(hub: GitHub, target: Target, template: Optional[TemplateFacts], reach: Optional[rp.RulesetReach] = None) -> list[Unmet]:
    """変更 B の適用条件 B1〜B6 のうち満たさないものを、直し方つきで返す。B1・B4・B5・B6 は、組織のルールセットが当たる
    リポジトリとブランチのすべて（`reach`）で確かめる（`--repo` だけを調べない）。"""
    out: list[Unmet] = []
    if reach is None or not reach.complete:
        # 適用範囲を確定できなければ B は出せないので、リポジトリごとの読み取り（B1・B4〜B6）はせず、固定先の確かめだけを返す
        out.append(_pending("reach", "組織のルールセットの適用範囲を全部は読めない", "読める状態で読み取りを打ち直す"))
        return out + _template_unmet(template)
    repos = {r: b for r, b in (reach.branches.items() if reach is not None else ()) if b is not None}
    not_green, copies, unread, approved = _per_repo(hub, target, repos)
    if not_green:
        out.append(
            _pending("B1", f"グループの方式が ALLGREEN でない（{'、'.join(not_green)}）", "それぞれのリポジトリで変更 A を先に適用する")
        )
    out += _pinned_unmet(hub, template, sorted(repos))
    if copies:
        fix = "固定先へコピーを置いた後、既存のコピーを削除する PR を ndf ci merge で出す"
        out.append(_pending("B5", f"既存のコピーが残る（{'、'.join(copies)}）", fix))
    if unread:
        why = f"既存のコピーがあるかを読み切れない（{'、'.join(unread)} の .github/workflows の一覧か定義）"
        out.append(_pending("B5", why, "定義を読める状態にして読み取りを打ち直す"))
    if approved:
        out.append(
            _pending("B6", f"承認済みで開いている PR がある（{'、'.join(approved)}）", "先に ndf ci merge で出してから読み取りを打ち直す")
        )
    return out


def _survey_a(hub: GitHub, target: Target, rules: Sequence[dict]) -> tuple[list[Change], list[Unmet]]:
    """変更 A と、条件 1 の満たさない理由。"""
    changes: list[Change] = []
    missing: list[Unmet] = []
    if target.ruleset is not None:
        own = _read_scope(hub, target.ruleset)
        a = change_a(rules, own)
        if a is not None:
            reach = _reach(hub, target.ruleset, own)
            try:
                cid = rp.change_id(target.ruleset, _rules_of(own), a.added, reach)
            except rp.UnresolvedReach as exc:
                missing.append(_pending("reach", f"変更 A の適用範囲を読めない（{exc}）", "読める状態で読み取りを打ち直す"))
            else:
                found = a._replace(id=cid, scope=target.ruleset, impact=_impact(reach), reach=reach, since=_updated_at(own), base=own)
                changes.append(found)
    if _allgreen(rules) is not True and not changes and not missing:
        why = "グループの方式を ALLGREEN にできる merge queue の規則が、リポジトリのルールセットに無い"
        missing.append(Unmet("1", why, "--ruleset で merge queue の規則を持つルールセットを指す", True))
    return changes, missing


def _survey_b(hub: GitHub, target: Target, app_id: Optional[int]) -> tuple[Optional[Change], list[Unmet], Optional[TemplateFacts]]:
    """変更 B と、B1〜B6 の満たさない条件と、固定先の状態。組織のルールセットを指していなければ、足せない理由（blocked）だけ。"""
    if target.org_scope is None:
        why = "workflows の規則と必須のチェック ndf-release-config は、組織のルールセットにしか足せない（リポジトリのルールセットへは足さない）"
        fix = "組織のルールセットを持てるなら --org で読み直す。持てなければ ndf ci merge は NDF だけで照らす経路で出す"
        return None, [Unmet("2・3", why, fix, True)], None
    org = _read_scope(hub, target.org_scope)
    reach = _reach(hub, target.org_scope, org)
    template = template_facts(hub, target)
    unmet = b_unmet(hub, target, template, reach)
    if app_id is None:
        unmet.append(_pending("2", "GitHub Actions のアプリの ID を読めない", "読める状態で読み取りを打ち直す"))
    b = change_b(target, org, unmet, _b_rules(template, app_id, _rules_of(org)) if template is not None and app_id is not None else ())
    if b is None:
        return None, unmet, template
    assert template is not None and app_id is not None
    cid = rp.change_id(target.org_scope, _rules_of(org), b.added, reach)
    disclose = _disclose_pin(hub, target, template)
    shown = _b_shown(template, app_id, disclose)
    b = b._replace(id=cid, impact=_impact(reach), reach=reach, shown=shown, since=_updated_at(org), disclose_pin=disclose, base=org)
    return b, [], template


def _impact(reach: rp.RulesetReach) -> str:
    """提示のコメントに載せる影響の要約（件数だけ）。一覧は結果の `outputs` の `reach` に返す（`_reach_out`）。"""
    branches = sum(len(b) for b in reach.branches.values() if b is not None)
    return f"マージの条件が変わるのはリポジトリ {len(reach.branches)} 件のブランチ {branches} 件"


def survey_setup(hub: GitHub, target: Target) -> Survey:
    """足せる変更（A・B）と、満たさない条件（blocked・pending）と、固定先の状態を読む。条件 2・3 が満たされていれば B を見ない。"""
    rules = list(target.rules)
    changes, missing = _survey_a(hub, target, rules)
    flow = queue_workflow(rules)
    text = github_queue.rule_workflow_text(hub, flow.repository_id, flow.path, flow.sha) if flow is not None else None
    app_id = github_queue.actions_app_id(hub)
    if not [m for m in queue_checkable(rules, app_id, text) if ALLGREEN not in m]:
        return Survey(changes, missing, None)
    b, unmet, template = _survey_b(hub, target, app_id)
    return Survey(changes + ([b] if b is not None else []), missing + unmet, template)


def _reach_out(c: Change) -> dict:
    """承認する人へ返す、変更が当たるリポジトリとブランチの一覧。`digest` は提示のコメントの適用範囲のハッシュと同じ値。"""
    assert c.scope is not None and isinstance(c.reach, rp.RulesetReach)
    branches = {r: sorted(b) for r, b in sorted(c.reach.branches.items()) if b is not None}
    return {"digest": rp.reach_digest(c.scope, c.reach), "branches": branches}


def _change_out(c: Change) -> dict:
    assert c.scope is not None
    return {
        "change": c.id,
        "kind": c.kind,
        "owner": "organization" if c.scope.org else "repository",
        "org": c.scope.org,
        "ruleset": c.scope.ruleset_id,
        "added": list(c.added),
        "impact": c.impact,
        "repos": len(c.reach.branches) if isinstance(c.reach, rp.RulesetReach) else 0,
        "reach": _reach_out(c),
    }


def _survey_result(target: Target, found: Survey) -> dict:
    """読み取りの結果。足せる変更があれば最初の変更の提示を、準備待ちだけなら打ち直しを `next` に返す。blocked だけか空なら返さない。"""
    outputs: dict[str, Any] = {
        "changes": [_change_out(c) for c in found.changes],
        "missing": [{"code": u.code, "reason": u.reason, "fix": u.fix, "state": BLOCKED if u.blocked else PENDING} for u in found.missing],
    }
    if found.template is not None:
        t = found.template
        outputs["template"] = {"repo": t.repo, "path": t.path, "sha": t.sha, "same": t.same and t.tag_ok}
    if found.changes:
        c = found.changes[0]
        nxt = result.command(*SUBCOMMAND, "--permit", "--present", "--change", c.id, *target_argv(target, c.kind), ask=("on",))
        summary = f"足せる変更が {len(found.changes)} 件ある（{'、'.join(x.kind for x in found.changes)}）。提示して許可を取る"
        return result.result(TOOL, result.OK, summary, outputs=outputs, next=nxt)
    if any(not u.blocked for u in found.missing):
        steps = "、".join(f"{u.code}: {u.fix}" for u in found.missing if not u.blocked)
        nxt = result.command(*SUBCOMMAND, *target_argv(target, ""))
        return result.result(TOOL, result.OK, f"足せる変更は 0 件。準備の後に読み取りを打ち直す（{steps}）", outputs=outputs, next=nxt)
    return result.result(TOOL, result.OK, "足せる変更は 0 件（許可を求めない）", outputs=outputs)


# --- 提示と回答 ----------------------------------------------------------------------------------------------------------


def _same_comment(comments: Sequence[rp.CommentEdit], viewer_id: int, body: str) -> Optional[rp.CommentEdit]:
    """実行アカウントが書いた、編集されていない同じ本文のコメント（打ち直しで同じ記録を 2 つ書かないため）。無ければ None。"""
    if viewer_id <= 0:
        return None
    same = [c for c in comments if c.author_id == viewer_id and c.last_edited_at is None and not c.includes_created_edit and c.body == body]
    return same[-1] if same else None


def _post_unchanged(hub: GitHub, number: int, body: str, what: str, pub: Optional[Publisher] = None) -> Any:
    """本文を変えずにコメントで書く。書く前の検査で本文が変わるなら `precondition`（`comment_unchanged`）で書かない。
    `pub` を渡せば、その書き手が一度読んだ書き先の公開範囲を使い回す（同じ処理の中で何度も書くときに照会を 1 回にする）。"""
    made = (pub if pub is not None else Publisher(hub)).comment_unchanged(number, body)
    if made is None:
        raise Stop(
            "precondition", f"comment_unchanged: {what}の本文が書く前の検査で変わるので書かない（内容を確かめて読み取りから打ち直す）"
        )
    return made


def _own_same(hub: GitHub, on: int, body: str, since: str, what: str) -> Optional[rp.CommentEdit]:
    """実行アカウントが `on` に書いた、編集されていない同じ本文のコメント（回答の側が提示として受け付ける条件と同じ。`_same_comment`）。
    読むのは `since` より後に作成か更新されたコメントだけで（GitHub が絞る）、本文と書き手が同じものだけ編集の情報を読む。
    GitHub のコメントだけを正とするので、別の作業場所や端末から打ち直しても見つかる。無ければ None。
    読む件数が `github.list-pages` ページを超えるか読めなければ、見つからないとは言えないので、何も書かずに `github` で止まる。"""
    viewer = hub.viewer().account_id
    if viewer <= 0:
        return None
    try:
        rows = github_rules.comments_since(hub, on, since)
        same = [c for c in rows if account_id_of(c.get("user")) == viewer and c.get("body") == body]
        edits = [rp.CommentEdit(**raw) for raw in github_rules.comment_edits_of(hub, same)]
    except GitHubError as exc:
        detail = f"{hub.repo}#{on} に前に書いた同じ{what}があるかを確かめきれないので、{what}を書かない（{exc}）"
        raise Stop("github", detail) from None
    return _same_comment(edits, viewer, body)


def _disclose_pin(hub: GitHub, target: Target, template: Optional[TemplateFacts]) -> bool:
    """固定先の完全名を提示に載せてよいか。固定先が公開と読めたか、書き先（`hub.repo`）と同じリポジトリのときだけ真。
    非公開・社内・公開範囲を読めないときは偽で、提示は名前を伏せる（公開先のコメントへ組織の非公開のリポジトリ名を出さない）。"""
    if _same_name(target.workflow_repo, hub.repo):
        return True
    return template is not None and _same_name(template.repo, target.workflow_repo) and template.visibility == "public"


def present(hub: GitHub, target: Target, change: Change, on: int) -> dict:
    """提示のコメントを `on` に書き、提示のハッシュとリポジトリ付きの URL を返す。B の条件は呼び手（`survey_setup`）が確かめ直している。
    固定先を載せるかは、読み取りが決めた `change.disclose_pin`（`_disclose_pin`）に従う。"""
    assert change.scope is not None
    pin = (target.workflow_repo, target.workflow_path, target.workflow_sha) if change.kind == "B" else ("", "", "")
    shown = rp.Shown(
        change.scope, change.id, change.kind, change.shown if change.shown else change.added, change.impact, target.base,
        change.reach, change.removed, *pin, disclose_pin=change.kind == "B" and change.disclose_pin,
    )  # fmt: skip
    body = rp.render_presentation(shown)
    digest = rp.presentation_hash(body)
    before = _own_same(hub, on, body, change.since, "提示")
    if before is not None:  # 同じ入力の打ち直し: 書き足さずに、前に書いた提示を返す
        url = before.url
    else:
        made = _post_unchanged(hub, on, body, "提示")
        posted = hub.comment(made.comment_id) if made.comment_id else None
        if not isinstance(posted, dict) or posted.get("body") != body:
            raise Stop("precondition", f"書いた提示 {made.url} の本文が、ハッシュを計算した本文と違う。読み取りから打ち直す")
        url = made.url
    argv = ("--permit", "--answer", "--on", url, "--change", change.id, "--presentation", digest)
    nxt = result.command(*SUBCOMMAND, *argv, *target_argv(target, change.kind), ask=("by", "route"))
    summary = (
        f"変更 {change.kind}（{change.id}）を {url} に提示した。利用者の回答の後に、経路ごとの証跡"
        "（design_gate・release_gate は --evidence、chat は --quote と --answered-at）を付けて next を打つ"
    )
    outputs = {"presentation": {"hash": digest, "url": url, "reach": _reach_out(change)}}
    return result.result(TOOL, result.OK, summary, outputs=outputs, next=nxt)


def _presented_rows(hub: GitHub, args: argparse.Namespace, missing: Stop) -> list[dict]:
    """提示の候補（REST の形のコメント）。`--on` がコメントの URL なら、そのコメントだけを直接読む（履歴の長さによらず 1 回）。
    番号なら一覧を読み、実行アカウントが書いた提示のハッシュの合うものに絞る。一覧が `github.list-pages` ページを超えれば、
    提示のコメントの URL を求めて `github` で止まる。"""
    if args.on_comment is not None:
        try:
            raw = hub.comment(int(args.on_comment))
        except GitHubError as exc:
            if exc.status == 404:
                raise missing from None
            raise Stop("github", f"提示のコメント {args.on} を読めない（{exc}）") from None
        issue = raw["issue_url"] if isinstance(raw, dict) and isinstance(raw.get("issue_url"), str) else ""
        # 別の PR・Issue のコメントを指す URL は、その番号の提示として読まない
        return [raw] if issue.lower().endswith(f"/repos/{hub.repo.lower()}/issues/{int(args.on_number)}") else []
    try:
        rows = github_rules.comments_since(hub, int(args.on_number))
    except GitHubError as exc:
        why = f"{hub.repo}#{args.on_number} のコメントを読み切れない（{exc}）。--on に提示のコメントの URL（提示の outputs.presentation.url）を渡す"
        raise Stop("github", why) from None
    viewer = hub.viewer().account_id
    return [c for c in rows if account_id_of(c.get("user")) == viewer and _wanted_presentation(args, str(c.get("body")))]


def _wanted_presentation(args: argparse.Namespace, body: str) -> bool:
    """回答は提示のハッシュで、適用（`--presentation` を渡さない）は記録の形で絞る（識別子は `_presentation_of` が照らす）。"""
    return rp.presentation_hash(body) == args.presentation if args.presentation else body.startswith(rp.PRESENTATION_MARK)


def _presentation_of(hub: GitHub, args: argparse.Namespace) -> tuple[rp.Record, rp.CommentEdit]:
    """`--on`・`--change`・`--presentation`（適用では渡さない）に合う、実行アカウントが書いた編集されていない提示の記録とそのコメント（複数あれば最新）。
    候補は `_presented_rows` が読み、編集の情報は候補だけを GraphQL で読む。無ければ `precondition`。"""
    digest = f"の提示のハッシュ {args.presentation} を持つ" if args.presentation else "の"
    missing = Stop("precondition", f"{args.on} に、{hub.repo}#{args.on_number} の変更 {args.change} {digest}提示が無い")
    viewer = hub.viewer()
    if viewer.account_id <= 0:
        raise missing
    rows = _presented_rows(hub, args, missing)
    try:
        edits = [rp.CommentEdit(**e) for e in github_rules.comment_edits_of(hub, rows)]
    except GitHubError as exc:
        raise Stop("github", f"提示のコメントの編集の情報を読めない（{exc}）") from None
    found = []
    for c in edits:
        unedited = c.last_edited_at is None and not c.includes_created_edit
        if c.author_id != viewer.account_id or not unedited or not _wanted_presentation(args, c.body):
            continue
        if args.on_comment is not None and c.comment_id != int(args.on_comment):
            continue
        rec = rp.parse_ruleset_record(c.body, rp.PRESENTATION_MARK)
        if rec is not None and rec.raw(rp.CHANGE) == args.change:
            found.append((c, rec))
    if not found:
        raise missing
    c, rec = max(found, key=lambda pair: pair[0].comment_id)
    return rp.Record(rec.fields, c.comment_id, c.author, c.url), c


def _original_dir(scope: rp.Scope) -> Path:
    """会話の回答の原文と変更前の JSON を置く、追跡しないディレクトリ（`.ndf/var/` の下の `rp.ruleset_store_dir(scope)`）。"""
    return places.prepare(places.VAR, Path.cwd()) / rp.ruleset_store_dir(scope)


def _keep_original(scope: rp.Scope, change: str, text: str) -> str:
    """会話の回答の原文を本人だけが読めるファイル（`_private_file`）へ置き、パスを返す。ファイル名は原文のハッシュ（UTF-8 の SHA-256）で、
    同じ変更への別の回答は別のファイルになり、既にあるファイルは書き換えない（同じ名前なら同じ原文）。置けなければ `transient`。"""
    try:
        return _private_file(scope, f"{change}-{hashlib.sha256(text.encode()).hexdigest()}-answer.txt", text, keep=True)
    except (OSError, places.PlaceError) as exc:
        raise Stop("transient", f"会話の回答の原文を保存できない（{exc}）。許可は書いていない") from None


def _private_file(scope: rp.Scope, name: str, text: str, keep: bool = False) -> str:
    """`text` を `_original_dir(scope)` の `name` へ本人だけが読める（0600）形で置き、パスを返す（一時ファイルに書いてから名前を付け、
    `keep` なら既にあるファイルは書き換えない）。置けなければ `OSError`・`places.PlaceError`。"""
    folder = _original_dir(scope)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / name
    if keep and path.exists():
        return str(path)
    temp = folder / f".{path.name}.{os.getpid()}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return str(path)


def _apply_command(args: argparse.Namespace, shown: rp.Record, scope: rp.Scope) -> dict:
    """提示 `shown`（対象は `scope`）の変更を適用するコマンド（許可の `next`。適用が途中で止まったときの打ち直しも同じ形）。"""
    target_args = ["--repo", scope.repo, "--base", shown.lossless(rp.BASE), "--ruleset", str(scope.ruleset_id)]
    if shown.raw(rp.KIND) == "B" and scope.org:
        target_args += ["--org", scope.org]
    if shown.raw(rp.PIN_REPO):
        # 固定先は、`_from_shown` が提示と照らした引数（伏せた提示では --workflow-repo と --workflow-path）を使う
        pin_repo = args.workflow_repo if args.workflow_repo else shown.lossless(rp.PIN_REPO)
        pin_path = args.workflow_path if args.workflow_path else shown.lossless(rp.PIN_PATH)
        target_args += ["--workflow-repo", pin_repo, "--workflow-path", pin_path]
    return result.command(*SUBCOMMAND, "--apply", "--on", shown.url, "--change", args.change, *target_args)


def answer(hub: GitHub, args: argparse.Namespace, shown: rp.Record, presented: Optional[rp.CommentEdit] = None) -> dict:
    """経路ごとの引数を確かめ、許可のコメントを提示と同じ PR か Issue に書き、その URL を返す。`presented` は提示のコメントで、
    許可はその後に書かれるので、提示の作成時刻より後のコメントだけを読み、実行アカウントが同じ本文の許可を既に書いていれば
    書き足さずにその URL を返す（打ち直し）。"""
    scope = rp.record_scope(shown)
    assert scope is not None
    given = rp.Given(args.presentation, args.change, scope, args.route, args.by, args.evidence, args.answered_at, args.quote)
    try:
        body = rp.render_permission(given)
    except ValueError as exc:
        raise Stop("precondition", f"許可を記録できない（{exc}）") from None
    kept = _keep_original(scope, args.change, args.quote) if args.route == rp.CHAT else ""
    since = presented.created_at if presented is not None and presented.created_at else ""
    before = _own_same(hub, int(args.on_number), body, since, "許可")
    made = before if before is not None else _post_unchanged(hub, int(args.on_number), body, "許可")
    kind = shown.raw(rp.KIND)
    nxt = _apply_command(args, shown, scope)
    where = f"（回答の原文は {kept}）" if kept else ""
    summary = f"変更 {kind}（{args.change}）の許可を {made.url} に記録した{where}"
    return result.result(TOOL, result.OK, summary, outputs={"permission": made.url}, next=nxt)
