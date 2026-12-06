"""まとめたリリースの組み立てと承認の後の手が外を呼ぶ口（`release_shared.Ports`）の本物（#4304 の決定の記録の前提 6）。

- リリース記録は、自分のサブコマンド `ndf release-steps records --landed` で読む（`landed_record`）
- GitHub（PR・ブランチの先頭・workflow の起動と実行・コミットの親）は GitHub の REST（スプリントの PR はまとめて照会するので GraphQL の
  一括照会）、ブランチの条件付きの削除は `git push` で呼ぶ。リポジトリは耐久ワークフローを
  打った場所（`spec["cwd"]`）で、名前は設定（`.ndf/project.json` の `branch_strategy`）から読む
- 組み立てのプランは、テンプレート `lanes-release` から組む（`assembly_plan`。手引きを持つ手順が無ければ書き足しのステップを
  外す）。世代ごとの保存先（計画の記録の保存先の下の `release-<世代>/`）へ書き、`ndf plan next` を切り離して打つ
- 失敗は `release_shared.PortError` で上げる（組み立ては何も書かずに返し、次の観測で打ち直す）

`progress` は `domains` を import しないので、版上げの PR の見分けはブランチ名の書式（`release.branch`、無ければ
`branch_strategy.RELEASE_BRANCH_DEFAULT`）で行う。
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from ndf import cli as top
from ndf import contracts
from ndf.adapters import ci, git, git_remote, git_untracked, github, github_queue
from ndf.adapters.github_pulls import PIN_FIELDS, Pull, head_in_repo, pin_pull_of
from ndf.contracts import causes, limits, result, worker_kinds
from ndf.core import branch_strategy, durable, places, release_approval, route
from ndf.core.plan import assemble_decide, records, runner
from ndf.core.plan.files import read_json
from ndf.progress import command
from ndf.progress.lane import launch as lane_launch
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import release_shared as shared
from ndf.values import ASSEMBLED_NOTICE, DISPATCH_EVENT, WORKFLOWS_DIR

# 世代の保存先の中のファイル: 組んだプラン・起動の値（`Ports.plan_result` の `values`）・切り離したプランの出力
PLAN_FILE, LAUNCH_FILE, LOG_FILE = "plan.json", "launch.json", "run.log"
# 世代の保存先の名前の頭（`release-<世代>`）
GENERATION_PREFIX = "release-"
# 組み立てのプランを起動する回数の上限（`attempts`。最初の 1 回を含む）を持つ上限の名前
LAUNCH_LIMITS = "parallel-run.release-plan"
# 起動した組み立ての実行が一覧に現れるのを待つ秒（`seconds`）を持つ上限の名前
LISTING_LIMITS = "parallel-run.release-listing"
# 外のコマンドを待つ秒の上限（GitHub の 1 回の呼び出し）と、一覧を読む件数の上限（gh の既定は 20〜30 件で、開いた PR を取りこぼす）
TIMEOUT, LIST_LIMIT = 120, 100
# 手引きを持つ手順を探す段階（本番の組み立てで流す手順）と、手引きの入力の名前（作業 `release-guide` の inputs）
PRODUCTION_STAGE, GUIDES = "production", "guides"


def _run(argv: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """コマンドを打って結果を返す。打てなければ `PortError`（0 以外の終了は呼び手が読む）。"""
    try:
        return subprocess.run(list(argv), cwd=str(cwd), capture_output=True, text=True, check=False, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise shared.PortError(f"{' '.join(argv[:3])} を打てない: {exc}") from None


# 書き足しの作業場所を NDF が作った目印のファイル名を持つ、テンプレートの差し込みの名前（値は `params.json` の既定だけが持つ）
WORKTREE_MARK = "worktree_mark"


def _symbolic(ref: str, root: Path) -> bool:
    """参照 `ref` がシンボリック参照か。読めなければ、消さない側に倒して真（`symbolic-ref -q` は直接参照で 1、ほかの失敗で 128）。"""
    return git.Git(root).attempt("symbolic-ref", "-q", "--", ref).returncode != 1


def _worktree_marked(where: Path, branch: str) -> bool:
    """作業場所 `where` の git ディレクトリに、NDF が `branch` のために作った目印（テンプレート `lanes-release` の手順 `guide-worktree` が
    書く、差し込み `worktree_mark` の既定の名前のファイル）があるか。読めなければ偽。

    覚えた git ディレクトリを使わずに求め直す。利用者が作り直した作業場所は、別の git ディレクトリを持ちうるためである。"""
    git.forget_roots()
    try:
        mark = places.git_dir(where) / str(route.params()[WORKTREE_MARK].default)
        return mark.read_text(encoding="utf-8").strip() == branch
    except (places.PlaceError, OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 目印を読めない作業場所は NDF が作ったと確かめられないので残す
        return False


def _has_untracked(where: Path) -> bool:
    """作業場所 `where` に追跡していないファイル（無視対象を含む）があるか。読めなければ、消さない側に倒して真。

    git は `core.fsmonitor` の応答を待つことがあるので、`TIMEOUT` 秒で打ち切る。打ち切れば作業場所を残し、取り下げの記録と次のレーンの
    起動へ進む。
    """
    try:
        return bool(git_untracked.untracked_paths(git.Git(where, deadline=time.monotonic() + TIMEOUT), directories=True))
    except git.GitError:  # noqa: NDF401 外部コマンド: 読めなければ消さない側に倒す
        return True


@contextlib.contextmanager
def _github_failure(what: str) -> Iterator[None]:
    """GitHub の失敗（`GitHubError`）を `PortError` にする。"""
    try:
        yield
    except github.GitHubError as exc:
        raise shared.PortError(f"{what}: {exc}") from None


def guides_of(root: Path) -> list[str]:
    """リリースの手順の設定（`.ndf/release.json`）で、本番の組み立ての手順（`stage: production`）が持つ手引きのパス（書いた順）。

    設定が無ければ空。読めなければ `PortError`（手引きを読まないまま組み立てない）。
    """
    try:
        path = places.file_path("release", root)
    except places.PlaceError as exc:
        raise shared.PortError(f"リリースの手順の設定の位置を求められない: {exc}") from None
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise shared.PortError(f"リリースの手順の設定 {path} を読めない: {exc}") from None
    steps = raw.get("steps") if isinstance(raw, dict) else None
    found = steps if isinstance(steps, list) else []
    return [str(s["guide"]) for s in found if isinstance(s, dict) and s.get("stage") == PRODUCTION_STAGE and s.get("guide")]


def assembly_plan(launch: Mapping[str, Any], guides: Sequence[str], repo: Path, remote: str) -> dict[str, Any]:
    """世代の組み立てのプラン（テンプレート `lanes-release` を `launch` の版上げの PR の番号とブランチで埋めたもの）。

    手引きが無ければ、書き足しのステップ（`release_assemble.GUIDE_STEPS`）を組む時点で外し、書き足しの worker を起動しない。
    手引きがあれば、そのパスを作業 `release-guide` の入力 `guides` に渡す。
    """
    t = route.templates()[shared.TEMPLATE]
    if not guides:
        t = replace(t, plan=route.without_steps(route.expanded(t), ra.GUIDE_STEPS))
    given: dict[str, route.Value] = {"repo": str(repo), "remote": remote, "branch": str(launch["branch"]), "pr": str(launch["pr"])}
    given["assembled_head"] = str(launch["assembled_head"])
    values = route.derived_locally(t, given, repo)
    plan = route.render(t, values)
    held: dict[str, route.Value] = {GUIDES: list(guides)} if guides else {}
    work = route.work_values(t, given, {**values, **held}, True, True)
    if work is not None:
        plan[worker_kinds.PLAN_KEY] = work
    return plan


def workflow_path(declared: str) -> str:
    """設定の CD の workflow（`.github/workflows/` の下のファイル名か、そのパス）の、リポジトリの根からのパス（Contents API で読む）。"""
    return declared if declared.startswith(f"{WORKFLOWS_DIR}/") else f"{WORKFLOWS_DIR}/{declared}"


def is_bump_branch(release: Mapping[str, Any], ref: str) -> bool:
    """ブランチ名がリリースブランチの書式（`release.branch`、無ければ既定）に合うか。"""
    form = str(release["branch"]) if "branch" in release else branch_strategy.RELEASE_BRANCH_DEFAULT
    pattern = (
        re.escape(form)
        .replace(re.escape(branch_strategy.PLUGIN_SLOT), "[^/]+")
        .replace(re.escape(branch_strategy.VERSION_SLOT), r"\d[0-9A-Za-z.+-]*")
    )
    return re.fullmatch(pattern, ref) is not None


def is_assembled_branch(release: Mapping[str, Any], ref: str) -> bool:
    """組み立てが作る PR のブランチか（版上げの PR のブランチか、まとめの PR のブランチ）。"""
    return is_bump_branch(release, ref) or branch_strategy.is_bundle_branch(ref)


def workflow_input_names(text: str) -> frozenset[str]:
    """CD の workflow の本文から、`workflow_dispatch` の入力の名前を読む。`on` が YAML 1.1 の真偽値（`True` のキー）で読まれても読む。"""
    try:
        doc = YAML(typ="safe").load(text)
    except YAMLError as exc:
        raise shared.PortError(f"CD の workflow を YAML として読めない: {exc}") from None
    triggers = (doc["on"] if "on" in doc else doc.get(True)) if isinstance(doc, dict) else None
    dispatch = triggers.get(DISPATCH_EVENT) if isinstance(triggers, dict) else None
    inputs = dispatch.get("inputs") if isinstance(dispatch, dict) else None
    return frozenset(str(k) for k in inputs) if isinstance(inputs, dict) else frozenset()


def made_of(message: str) -> Optional[dict[str, Any]]:
    """注記の文 1 件から、組み立てが作った PR の `pr`・`branch`・`head`。頭が `ASSEMBLED_NOTICE` でないか、項目の形が違えば None。

    頭が合うのに JSON として読めなければ `PortError`（CD の成果と確かめられないまま進めない）。"""
    head, _, body = message.partition(" ")
    if head != ASSEMBLED_NOTICE:
        return None
    try:
        got = json.loads(body)
    except json.JSONDecodeError as exc:
        raise shared.PortError(f"CD の実行の注記 {ASSEMBLED_NOTICE} の値が JSON でない: {exc}") from None
    fields = (got.get("pr"), got.get("branch"), got.get("head")) if isinstance(got, dict) else ()
    if len(fields) != 3 or not isinstance(fields[0], int) or not all(isinstance(f, str) for f in fields[1:]):
        return None
    return {"pr": fields[0], "branch": fields[1], "head": fields[2]}


def _alive(pid: int) -> bool:
    """プロセスが生きているか（ゾンビは終わったものとして扱う）。"""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:  # noqa: NDF401 外部コマンド: プロセスが残っていない（終わった）
        return False
    except PermissionError:  # noqa: NDF401 外部コマンド: 送る権限の無いプロセスが残っている（生きている）
        return True
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:  # noqa: NDF401 ファイル: /proc の状態を読めなければゾンビか見分けられず、生きているとして扱う
        return True
    return stat.rpartition(")")[2].split()[0] != "Z"


def _landed_outputs(root: Path, repo: str, number: int) -> Optional[dict[str, Any]]:
    """`ndf release-steps records --landed` の結果の `outputs`。本番へ入っていない（停止理由の種類が `not_applicable`。人が閉じた
    PR など）間は None。結果が読めない・ほかの理由で `ok` でなければ `PortError`。"""
    command_name = top.tool_of("ndf.domains.release.cli")
    argv = [str(lane_launch.entry()), command_name, "records", "--pr", str(number), "--landed", "--root", str(root), "--repo", repo]
    done = _run(argv, root)
    out = lane_launch.last_json(done.stdout)
    if out is not None and causes.kind_of(out.get("cause")) == "not_applicable":
        return None
    if out is None or out.get("status") != result.OK:
        why = out.get("summary") if out is not None else done.stderr.strip()[-300:]
        raise shared.PortError(f"#{number} のリリース記録を読めない: {why}")
    return dict(out["outputs"])


def _read_landed_outputs(
    root: Path, repo: str, number: int, read: Optional[Callable[[int], Optional[dict[str, Any]]]]
) -> Optional[dict[str, Any]]:
    """`records --landed` の結果（`read` があればそれで読み、無ければ `_landed_outputs` を打つ）。"""
    return read(number) if read is not None else _landed_outputs(root, repo, number)


def landed_record(
    root: Path, repo: str, number: int, read: Optional[Callable[[int], Optional[dict[str, Any]]]] = None
) -> Optional[dict[str, Any]]:
    """マージした版上げの PR `number` の `version` と、リリース記録の PR `release`（含めた PR のうち番号が最も小さいもの）。

    含めた PR のすべてがリリース記録を持つまでと、本番へ入っていない間は None。`read` は `records --landed` を読む関数（観測の中で読んだ
    結果を使い回す。無ければ打つ）。
    """
    got = _read_landed_outputs(root, repo, number, read)
    if got is None:
        return None
    included = got["included"]
    if not included or set(included) - set(got["holders"]):
        return None
    return {"version": got["version"], "release": min(included)}


def landed_bundle(
    root: Path, repo: str, number: int, read: Optional[Callable[[int], Optional[dict[str, Any]]]] = None
) -> Optional[dict[str, Any]]:
    """本番へ入ったまとめの PR `number` が入ったコミットの、代表のユニットのバージョン `version` と本番の自動の届け先 `delivery`（1 つに
    決まらなければ None）。本番へ入っていなければ None（人が閉じた PR など）。まとめの PR として読めなければ `PortError`。
    `read` は `landed_record` と同じ。"""
    got = _read_landed_outputs(root, repo, number, read)
    if got is None:
        return None
    if not got.get("bundle"):
        raise shared.PortError(f"まとめの PR #{number} が入ったコミットのバージョンを読めない")
    delivery = got.get(worker_kinds.DELIVERY)
    return {"version": str(got["version"]), worker_kinds.DELIVERY: dict(delivery) if isinstance(delivery, Mapping) else None}


def _head_nodes(hub: github.GitHub, numbers: Sequence[int]) -> dict[int, dict]:
    """PR の HEAD を読む項目（`PIN_FIELDS`）を、上限 `github.pull-heads-per-query` 件ずつの GraphQL の照会で読む。"""
    return hub.nodes(numbers, "pullRequest", PIN_FIELDS, "github.pull-heads-per-query")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# マージキューが PR を外した事象を、新しい順に読む件数と照会（GitHub の `RemovedFromMergeQueueEvent`）。マージで外れた事象も同じ型で
# 残るので（理由 `merged`）、それは除外に数えない（このリポジトリの PR のタイムラインで確かめた。#5119）
DEQUEUED_EVENTS = 20
DEQUEUED_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) {"
    f" pullRequest(number: $number) {{ timelineItems(itemTypes: [REMOVED_FROM_MERGE_QUEUE_EVENT], last: {DEQUEUED_EVENTS}) {{"
    " nodes { ... on RemovedFromMergeQueueEvent { removedAt: createdAt reason } } } } } }"
)


def dequeued_since(nodes: Sequence[Mapping[str, Any]], at: str) -> bool:
    """除外の事象 `nodes`（`removedAt`（GitHub の `createdAt`）・`reason`）のうち、時刻 `at` より後で、マージで外れたものでない事象があるか。"""
    since = datetime.fromisoformat(at)
    return any(
        datetime.fromisoformat(str(n["removedAt"])) > since and str(n.get("reason")).lower() != github_queue.MERGED_REASON
        for n in nodes
        if n.get("removedAt")
    )


class _Real:
    """1 つの計画の組み立ての口。`root` はリポジトリの根、`base` は世代の保存先を置くディレクトリ。"""

    def __init__(self, root: Path, base: Path) -> None:
        self.root, self.base = root, base
        try:
            self.strategy = command.strategy(root)
            repo_git = git.Git(root)
            self.remote = repo_git.remote()
            self.hub = github.GitHub(repo_git.remote_repo(self.remote), github.client())
        except (command.FactUnknown, git.GitError, github.GitHubError) as exc:
            raise shared.PortError(f"組み立ての口を用意できない: {exc}") from None
        self.release = self.strategy.section["release"]
        # REST の workflow の識別子はファイル名（設定がパスならファイル名へ戻す）
        self.workflow = quote(workflow_path(str(self.release["cd"]["workflow"])).rpartition("/")[2], safe="")
        # 1 回の観測（口は観測ごとに作る）の中で読んだ `records --landed` の結果（PR の番号 → `outputs`。本番へ入っていなければ None）
        self._landed: dict[int, Optional[dict[str, Any]]] = {}

    def generation_dir(self, generation: int) -> Path:
        return self.base / f"{GENERATION_PREFIX}{generation}"

    def dispatch(self, inputs: Mapping[str, Any]) -> str:
        at = _now()
        given = {k: str(v) for k, v in inputs.items() if v is not None}
        try:
            self.hub.rest(
                "POST",
                f"/repos/{self.hub.repo}/actions/workflows/{self.workflow}/dispatches",
                {"ref": self.strategy.production, "inputs": given},
            )
        except github.GitHubError as exc:
            # 届かなかった要求と 4xx は GitHub が受けていない。応答が無い・5xx は受けたか分からない（PR 5319 の r2-3）
            refused = exc.unreached or HTTPStatus.BAD_REQUEST <= exc.status < HTTPStatus.INTERNAL_SERVER_ERROR
            raise (shared.PortError if refused else shared.DispatchUnsure)(f"CD の workflow を起動できない: {exc}") from None
        return at

    def _dispatched_runs(self, page: int = 1) -> list[dict[str, Any]]:
        """`workflow_dispatch` で本番ブランチに対して始まった CD の workflow の実行（GitHub の REST の形。新しい順の `page` ページ目、`LIST_LIMIT` 件）。
        起動（`dispatch`）は本番ブランチを指定するので、ほかのブランチで手動で起動した実行は読まず、待ちにも使わない（r6-4・r6-5）。"""
        params = {"event": DISPATCH_EVENT, "branch": self.strategy.production, "per_page": LIST_LIMIT, "page": page}
        with _github_failure("CD の workflow の実行を読めない"):
            body = self.hub.rest("GET", f"/repos/{self.hub.repo}/actions/workflows/{self.workflow}/runs", params=params)
        return list(body["workflow_runs"])

    def latest_run(self) -> int:
        return max((int(r["id"]) for r in self._dispatched_runs()), default=0)

    def cd_runs(self, after: int) -> list[dict[str, Any]]:
        """`after` より後の実行をすべて。マージの起動に結び付けるのは表示名（`display_title`。`run-name` の値）で、`name`（workflow の名前）は使わない。

        1 ページ目が `after` まで届かなければ（新しい実行で埋まった）次のページも読む。先頭の 1 ページだけでは、終わっていない古い実行を
        取りこぼして終わったと読み違えるためである（r10-4）。ページ数は GitHub の一覧の上限（`github.list-pages`）までで、超えれば失敗にする。"""
        kept = ("id", "status", "conclusion", "created_at", "updated_at", "display_title", "html_url")
        got: list[dict[str, Any]] = []
        for page in range(1, int(limits.value("github.list-pages", "count")) + 1):
            rows = self._dispatched_runs(page)
            got += [{k: r.get(k) for k in kept} for r in rows if int(r["id"]) > after]
            if len(rows) < LIST_LIMIT or any(int(r["id"]) <= after for r in rows):
                return got
        raise shared.PortError(
            f"CD の workflow の実行が、起動の後だけで一覧の上限（github.list-pages）のページを超える（起動の前の実行 {after}）"
        )

    def now(self) -> str:
        return _now()

    def new_dispatch(self) -> str:
        """マージの起動ごとに新しく作る識別子。回数から作らないので、止まりを閉じて回数が 1 に戻っても前の起動と重ならない。"""
        return uuid.uuid4().hex

    def queued_pull(self, number: int) -> Optional[dict[str, Any]]:
        """PR `number` の `pull` と同じ形の状態に、マージキューに入っているか（`queued`）を足す。どちらも GraphQL の同じ応答から読むので、
        照会の間にキューがマージした PR を、開いたままキューに無いと読み違えない（照会は 1 回）。PR が無ければ None。"""
        with _github_failure(f"PR #{number} とマージキューを読めない"):
            got = github_queue.queued_pull(self.hub, number)
        return None if got is None else {**self._head_state(got[0]), "queued": got[1]}

    def approval_lapsed(self, number: int) -> Optional[str]:
        """承認の対象の PR `number` の承認が、CD のマージと同じ判定（自分のサブコマンド `release-steps approval-state`。マージ先・設定の
        バージョン・マージ主体・承認の取り消し・資料の不一致を含む）で今は有効でなければ、判定の理由の文（失効の種類があれば添える）。
        有効なら None。何も書かない。

        費用: 呼ぶのは、開いた PR が本番へ入らずに実行が終わった実行し直しの候補で、実行し直し 1 回につき 1 回（上限は `Policy.attempts`）。
        1 回で NDF の起動 1 回と、PR・マージ先の設定・コメントの GitHub への照会が少なくとも 3 回増える。採らなかった案: (1) 同じプロセスで
        判定を呼ぶ（`progress` は `domains` を読まない層の決まりで、判定の本体は `domains.release.land` にある。`records --landed` と同じ
        子のプロセスの形にした）。(2) CD の実行の `outputs.stale` を読む（ジョブの出力は API で読めず、ログか成果物を読む必要があり、
        照会が増える）。(3) PR の HEAD だけで決める（HEAD が同じままの失効を見逃し、断られる CD を上限まで実行し直す）。"""
        argv = [str(lane_launch.entry()), top.tool_of("ndf.domains.release.cli"), "approval-state", "--pr", str(number)]
        done = _run([*argv, "--root", str(self.root), "--repo", self.hub.repo], self.root)
        out = lane_launch.last_json(done.stdout)
        outputs = out.get("outputs") if out is not None and out.get("status") == result.OK else None
        state = outputs.get("state") if isinstance(outputs, dict) else None
        if not isinstance(state, str):
            why = out.get("summary") if out is not None else done.stderr.strip()[-300:]
            raise shared.PortError(f"#{number} の承認の判定を読めない: {why}")
        if state == shared.APPROVED:
            return None
        kind = outputs.get("stale")
        return str(out["summary"]) if kind is None else f"{out['summary']}（失効の種類: {kind}）"

    def dequeued_after(self, number: int, at: str) -> bool:
        """時刻 `at` より後に、マージキューが PR `number` を外したか（マージで外れた事象は数えない）。"""
        with _github_failure(f"PR #{number} のマージキューからの除外を読めない"):
            got = self.hub.repository(DEQUEUED_QUERY, {"number": int(number)}).get("pullRequest")
        items = got.get("timelineItems") if isinstance(got, dict) else None
        nodes = items.get("nodes") if isinstance(items, dict) else None
        if not isinstance(nodes, list):
            raise shared.PortError(f"PR #{number} のマージキューからの除外を読めない（応答に事象の並びが無い）")
        return dequeued_since([n for n in nodes if isinstance(n, dict)], at)

    def made_by(self, run: int) -> list[dict[str, Any]]:
        """CD の実行 `run` の成功したジョブが注記（`ASSEMBLED_NOTICE`）で残した、作った PR の `pr`・`branch`・`head`。

        ジョブの id はそのジョブのチェックの実行の id で、注記はその実行の結果として GitHub が持つ。"""
        with _github_failure(f"CD の実行 {run} の結果を読めない"):
            notes = ci.job_notes(self.hub, run, shared.RUN_SUCCESS)
        return [m for m in (made_of(n) for n in notes) if m is not None]

    def overdue(self, at: str) -> bool:
        """起動の記録の時刻 `at` と今を、どちらも手元の時計で比べる（GitHub との時計のずれが効かない）。"""
        waited = datetime.now(UTC) - datetime.fromisoformat(at)
        return waited.total_seconds() > float(limits.value(LISTING_LIMITS, "seconds"))

    def open_bump(self) -> Optional[dict[str, Any]]:
        with _github_failure("開いた PR を読めない"):
            rows = self.hub.pages(f"/repos/{self.hub.repo}/pulls", {"state": "open", "base": self.strategy.production})
        # フォークの PR は版上げの PR にしない（外の人がブランチ名を合わせるだけで承認の質問に載るのを防ぐ）。
        # まとめの PR（上げるユニットが無いまとめ。#5119）のブランチも組み立てが作るものとして見つける
        found = sorted(
            (int(p["number"]), str(p["head"]["ref"]), str(p["head"]["sha"]), str(p["created_at"]))
            for p in rows
            if head_in_repo(p["head"], self.hub.repo) and is_assembled_branch(self.release, str(p["head"]["ref"]))
        )
        if not found:
            return None
        number, branch, head, created_at = found[0]
        return {
            "pr": number,
            "branch": branch,
            "head": head,
            "created_at": created_at,
            "bumped": is_bump_branch(self.release, branch),
        }

    def workflow_inputs(self) -> frozenset[str]:
        """本番ブランチの先頭の CD の workflow の、`workflow_dispatch` の入力の名前。設定のファイル名は `.github/workflows/` の下で読む。"""
        path = workflow_path(str(self.release["cd"]["workflow"]))
        with _github_failure("CD の workflow を読めない"):
            text = github_queue.contents_text(self.hub, self.hub.repo, path, self.strategy.production)
        if text is None:
            raise shared.PortError(f"本番ブランチ {self.strategy.production} に CD の workflow {path} が無い")
        return workflow_input_names(text)

    def start_plan(self, launch: Mapping[str, Any]) -> None:
        where = self.generation_dir(int(launch["generation"]))
        try:
            self._launch_plan(where, launch)
        except (OSError, contracts.ContractError) as exc:
            # プランを組めない設定・保存先へ書けない・起動できない。起動の値を残すと起動済みと読まれるので消す
            detail = str(exc)
            try:
                (where / LAUNCH_FILE).unlink(missing_ok=True)
            except OSError as left:
                # 消せなくても起動できない失敗として知らせ、残った起動の値も理由に添える
                detail = f"{detail}（起動の値を消せない: {left}）"
            raise shared.PortError(f"組み立てのプランを起動できない: {detail}") from None

    def _launch_plan(self, where: Path, launch: Mapping[str, Any]) -> None:
        where.mkdir(parents=True, exist_ok=True)
        plan = assembly_plan(launch, guides_of(self.root), self.root, self.remote)
        (where / PLAN_FILE).write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        values = {k: launch[k] for k in ("pr", "branch", "assembled_head")}
        self._spawn(where, values, 1)

    def _spawn(self, where: Path, values: Mapping[str, Any], attempt: int) -> None:
        """`attempt` 回目の `ndf plan next` を切り離して打つ。打つ前に回数を書き、起動できなくても 1 回に数える。"""
        held = {**values, "attempt": attempt}
        (where / LAUNCH_FILE).write_text(json.dumps(held, ensure_ascii=False) + "\n", encoding="utf-8")
        with (where / LOG_FILE).open("ab") as log:
            proc = subprocess.Popen(
                [str(lane_launch.entry()), "plan", "next", str(where / PLAN_FILE)],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                cwd=str(self.root),
                env=dict(os.environ),
            )
        (where / LAUNCH_FILE).write_text(json.dumps({**held, "pid": proc.pid}, ensure_ascii=False) + "\n", encoding="utf-8")

    def _resume(self, where: Path, values: Mapping[str, Any], attempt: int) -> bool:
        """上限の回数まで同じプランを打ち直す（耐久の記録の止まった所から続く）。上限に達していれば打たずに偽を返す。"""
        if attempt >= int(limits.value(LAUNCH_LIMITS, "attempts")):
            return False
        try:
            self._spawn(where, values, attempt + 1)
        except OSError as exc:
            raise shared.PortError(f"組み立てのプランを打ち直せない: {exc}") from None
        return True

    def plan_result(self, generation: int) -> Optional[dict[str, Any]]:
        where = self.generation_dir(generation)
        launched = where / LAUNCH_FILE
        if not launched.is_file():
            return None
        values = json.loads(launched.read_text(encoding="utf-8"))
        pid, attempt = values.pop("pid", None), values.pop("attempt", 1)
        state_dir = Path(assemble_decide.state_dir_for(str(where / PLAN_FILE), None, str(self.root)))
        record = read_json(state_dir / runner.RUN_FILE)
        done = runner.stored_result(state_dir, durable.run_name(record["key"])) if record is not None else None
        if done is None:
            if pid is not None and not _alive(int(pid)):
                # 結果を書く前にプロセスが終わった（再起動・バージョンの入れ替えでの停止など）。打ち直しの回数が尽きていれば止まりにする
                if self._resume(where, values, int(attempt)):
                    return {"status": None, "values": values}
                return {
                    "status": "failed",
                    "step": "plan",
                    "summary": f"組み立てのプランのプロセスが結果を書く前に終わった（{where / LOG_FILE} を参照）",
                    # 終わったステップの出力（書き足しの後の HEAD など）は、結果が無くても読む
                    "steps": records.outputs_by_step(state_dir) if record is not None else {},
                    "values": values,
                }
            return {"status": None, "values": values}
        items = done["items"]
        step = items[0].get("step") if items else None
        steps = records.outputs_by_step(state_dir)
        return {"status": done["status"], "step": step, "summary": done["summary"], "steps": steps, "values": values}

    def parent(self, commit: str) -> Optional[str]:
        with _github_failure(f"コミット {commit} の親を読めない"):
            parents = self.hub.commit_parents(commit)
        return parents[0] if parents else None

    def pull(self, number: int) -> Optional[dict[str, Any]]:
        with _github_failure(f"PR #{number} を読めない"):
            got = self.hub.pull(number)
        return self._head_state(got)

    def landed_outputs(self, number: int) -> Optional[dict[str, Any]]:
        """`records --landed` の結果（`_landed_outputs`）。同じ観測の中では同じ PR を 1 回だけ読み、反映の確かめと記録の材料が共有する。"""
        if number not in self._landed:
            self._landed[number] = _landed_outputs(self.root, self.hub.repo, number)
        return self._landed[number]

    def squash_landed(self, number: int) -> bool:
        """閉じた PR `number` を `strict` の squash で本番へ入れたか（自分のサブコマンド `records --landed` が正規のコミットを確かめる）。"""
        return self.landed_outputs(number) is not None

    def on_production(self, commit: str) -> bool:
        """コミット `commit` が本番ブランチの先頭から辿れるか（比較の照会 1 回。別のブランチへマージされた PR を本番へ入ったとしない）。"""
        with _github_failure(f"コミット {commit} が本番ブランチ {self.strategy.production} にあるかを読めない"):
            return self.hub.compare_contains(commit, self.strategy.production)

    def cancel_cause(self, run: int) -> str:
        """取り消された実行 `run` を取り消した主体（`release-steps dispatch-merge` と同じ注記の集め方と判定）。"""
        return release_approval.cancel_cause_of(ci.cancelled_notes(self.hub, run))

    def pulls(self, numbers: Sequence[int]) -> dict[int, Optional[dict[str, Any]]]:
        """番号ごとの PR の `state` と `head` を、GraphQL の一括照会（`GitHub.pulls` が `GitHub.nodes` で読む）で読む。無い番号は None。

        マージ済みの PR には、マージコミットが本番ブランチの先頭から辿れるか（`landed`）を、PR ごとに比較の照会 1 回で足す。"""
        with _github_failure("スプリントの PR を読めない"):
            got = self.hub.pulls(numbers)
            return {n: None if p is None else self._pull_state(p) for n, p in got.items()}

    def pull_heads(self, numbers: Sequence[int]) -> dict[int, Optional[dict[str, Any]]]:
        """番号ごとの PR の `state`・`head`（マージ済みなら `merge_commit` も）。無い番号は None。

        質問の間に HEAD を照らす観測（I6）と記録の前の判定（I7）が読む。組み立て向けの `landed`（本番ブランチとの比較）は読まない。GraphQL の照会を
        `github.pull-heads-per-query` 件ずつ打ち、REST の個別照会へは切り替えない（失敗は `PortError`。次の観測で実行し直す）。"""
        with _github_failure("スプリントの PR の HEAD を読めない"):
            raw = _head_nodes(self.hub, numbers)
        return {n: self._head_state(pin_pull_of(v)) if v else None for n, v in raw.items()}

    @staticmethod
    def _head_state(p: Pull) -> dict[str, Any]:
        if not p.merged:
            return {"state": p.state, "head": p.head_sha}
        return {"state": shared.PR_MERGED, "head": p.head_sha, "merge_commit": p.merge_sha}

    def _pull_state(self, p: Pull) -> dict[str, Any]:
        state = self._head_state(p)
        if not p.merged:
            return state
        landed = bool(p.merge_sha) and self.hub.compare_contains(p.merge_sha, self.strategy.production)
        return {**state, "landed": landed}

    def close_pull(self, number: int) -> None:
        with _github_failure(f"PR #{number} を閉じられない"):
            self.hub.rest("PATCH", f"/repos/{self.hub.repo}/pulls/{number}", {"state": "closed"})

    def branch_head(self, branch: str) -> Optional[str]:
        try:
            body = self.hub.rest("GET", f"/repos/{self.hub.repo}/git/ref/heads/{quote(branch, safe='/')}")
        except github.GitHubError as exc:
            if exc.status == HTTPStatus.NOT_FOUND:
                return None
            raise shared.PortError(f"ブランチ {branch} の先頭を読めない: {exc}") from None
        return str(body["object"]["sha"])

    def discard_local(self, branch: str, published: Sequence[str]) -> str:
        """書き足しの作業場所（`.worktrees/<branch>`）とローカルのブランチのうち、失うものの無いものを消す。残した理由を返す。

        失うものが無いとは、先頭が `published`（リモートにあったコミット）に含まれ、作業場所に未コミットの変更も、追跡していない
        ファイル（無視対象を含む）も無いことである。利用者が置いたファイルは NDF が作ったものでないので消さない。作業場所は、NDF が
        作った目印（テンプレートの差し込み `worktree_mark` のファイル）がブランチ名と一致するものだけを消す（PR 5319 の r1-8）。ブランチは、シンボリック参照でない
        ものだけを、参照先を辿らずに消す（PR 5319 の r1-7）。
        """
        where = places.resolve("worktrees", self.root) / branch
        left = []
        # 作業場所を先に消す。作業場所がチェックアウトしている間はブランチを消さないため
        if not self._discard_worktree(where, branch, published):
            left.append(f"作業場所 {where}")
        if not self._discard_branch(branch, published):
            left.append(f"ローカルのブランチ {branch}")
        return f"未 push か未コミット・追跡していないファイルがあり得るので残した: {'・'.join(left)}" if left else ""

    def _discard_worktree(self, where: Path, branch: str, published: Sequence[str]) -> bool:
        """作業場所 `where` を、NDF が `branch` のために作ったもので、失うものが無ければ消す。消せたか、もともと無ければ真。残したら偽。"""
        if not (where / ".git").exists():
            return True
        # 未コミットの変更がある作業場所は、`--force` の無い削除を git が断る。無視対象のファイルは git が黙って消すので先に調べる
        return (
            _worktree_marked(where, branch)
            and self._published(where, "HEAD", published)
            and not _has_untracked(where)
            and _run(["git", "worktree", "remove", "--", str(where)], self.root).returncode == 0
        )

    def _discard_branch(self, branch: str, published: Sequence[str]) -> bool:
        """ローカルのブランチ `branch` を、失うものが無ければ消す。消せたか、もともと無ければ真。残したら偽。"""
        ref = f"refs/heads/{branch}"
        try:
            held = git.Git(self.root).commit_or_none(ref)
        except git.GitError as exc:
            raise shared.PortError(f"ローカルのブランチ {branch} を読めない: {exc}") from None
        if held is None:
            return True
        # 確かめた先頭 `held` を条件に消す。確かめの後にブランチが進めば `update-ref` が断る。チェックアウト中のブランチは消さない。
        # シンボリック参照は、比較が参照先の値で通り、チェックアウトの確かめが参照元の名前で通るので消さない。削除も参照先を辿らない（r1-7）
        return (
            not _symbolic(ref, self.root)
            and self._published(self.root, held, published)
            and not self._checked_out(ref)
            and _run(["git", "update-ref", "--no-deref", "-d", ref, held], self.root).returncode == 0
        )

    def _checked_out(self, ref: str) -> bool:
        """どこかの作業場所が `ref` をチェックアウトしているか。一覧を読めなければ、消さない側に倒して真。"""
        done = _run(["git", "worktree", "list", "--porcelain"], self.root)
        return done.returncode != 0 or f"branch {ref}" in done.stdout.splitlines()

    def pushed_head(self, branch: str) -> Optional[str]:
        """書き足しの作業場所（`.worktrees/<branch>`）の HEAD のうち、リモートのブランチに含まれるもの。無ければ None。"""
        where = places.resolve("worktrees", self.root) / branch
        if not (where / ".git").exists():
            return None
        try:
            head = git.Git(where).commit_or_none("HEAD")
        except git.GitError as exc:
            raise shared.PortError(f"作業場所 {where} の HEAD を読めない: {exc}") from None
        # ブランチを取得できなければ push 済みと確かめられないので、記録の HEAD を進めない
        if head is None or _run(["git", "fetch", "--", self.remote, f"refs/heads/{branch}"], where).returncode != 0:
            return None
        return head if self._published(where, head, ["FETCH_HEAD"]) else None

    def release_record(self, number: int) -> Optional[dict[str, Any]]:
        return landed_record(self.root, self.hub.repo, number, self.landed_outputs)

    def reaches(self, commit: str, of: str) -> bool:
        """コミット `commit` からコミット `of` へ辿れるか。GitHub の比較（`of` を起点にした比較の状態が `ahead` か `identical`）。

        GitHub に無いコミット（比較が 404。force push で失われた HEAD など）は辿れないとして偽。ほかの失敗（認証・一時障害）は `PortError`。"""
        try:
            return self.hub.compare_contains(of, commit)
        except github.GitHubError as exc:
            if exc.status == HTTPStatus.NOT_FOUND:
                return False
            raise shared.PortError(f"コミット {commit} が {of} を含むかを比べられない: {exc}") from None

    def bundle_landed(self, number: int) -> Optional[dict[str, Any]]:
        """まとめの PR `number` が本番へ入ったコミットのバージョンと届け先（`landed_bundle`）。入っていなければ None。
        自分のサブコマンド `records --landed` が読む（`strict` の squash で閉じて入れた PR も読む）。"""
        return landed_bundle(self.root, self.hub.repo, number, self.landed_outputs)

    def current_strategy(self) -> branch_strategy.Strategy:
        try:
            return command.strategy(self.root)
        except (command.FactUnknown, git.GitError) as exc:
            raise shared.PortError(f"記録の時点の設定を読めない: {exc}") from None

    def _published(self, cwd: Path, ref: str, published: Sequence[str]) -> bool:
        return any(_run(["git", "merge-base", "--is-ancestor", ref, c], cwd).returncode == 0 for c in published)

    def delete_branch(self, branch: str, commit: str) -> str:
        """先頭が `commit` のときだけ、照会したリポジトリ（`self.hub.repo`）のブランチを消す。消せなければ理由、消せば空の文字列。

        リモート名へ送ると `pushurl` や URL の読み替えで別のリポジトリにも届くので、送り先が照会したリポジトリの 1 件だけで、git が
        読み替えない URL であることを確かめ（`git_remote.push_url`）、その URL へ直接送る。`--no-follow-tags` で手元のタグを一緒に公開しない。
        """
        try:
            url, errors = git_remote.push_url(git.Git(self.root), self.hub.repo)
        except git.GitError as exc:
            url, errors = None, [f"push の設定を読めない: {exc}"]
        if url is None:
            return f"送り先を確かめられないので削除しない: {'・'.join(errors)}"
        ref = f"refs/heads/{branch}"
        done = _run(["git", "push", "--no-follow-tags", f"--force-with-lease={ref}:{commit}", "--", url, f":{ref}"], self.root)
        # 先頭が `commit` でなければリモートが stale info で断る（断りは削除の失敗として返す）
        return "" if done.returncode == 0 else f"記録した HEAD {commit} の後に push されたか、リモートが断った"


def real_ports(spec: Mapping[str, Any], base: Path) -> shared.Ports:
    """計画 `spec`（耐久ワークフローの起動の値）の組み立ての口。`base` は世代の保存先を置くディレクトリ。"""
    real = _Real(Path(route.repo_root(Path(spec["cwd"]))), base)
    return shared.Ports(
        dispatch=real.dispatch,
        latest_run=real.latest_run,
        cd_runs=real.cd_runs,
        made_by=real.made_by,
        overdue=real.overdue,
        open_bump=real.open_bump,
        start_plan=real.start_plan,
        plan_result=real.plan_result,
        parent=real.parent,
        pull=real.pull,
        pulls=real.pulls,
        pull_heads=real.pull_heads,
        close_pull=real.close_pull,
        branch_head=real.branch_head,
        delete_branch=real.delete_branch,
        discard_local=real.discard_local,
        pushed_head=real.pushed_head,
        release_record=real.release_record,
        strategy=real.current_strategy,
        workflow_inputs=real.workflow_inputs,
        reaches=real.reaches,
        bundle_landed=real.bundle_landed,
        queued_pull=real.queued_pull,
        approval_lapsed=real.approval_lapsed,
        squash_landed=real.squash_landed,
        on_production=real.on_production,
        cancel_cause=real.cancel_cause,
        dequeued_after=real.dequeued_after,
        now=real.now,
        new_dispatch=real.new_dispatch,
    )
