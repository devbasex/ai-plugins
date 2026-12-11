"""並列開発計画の状況の報告（`ndf lanes report`）。

利用者に「各レーンの状況は？」と聞かれたオーガナイザーが出す材料を 1 回で集める。計画とレーンのステートマシンは
`status_of` で、マシン全体の空きは `idle.free_of` で読み、レーンの課題の題と開いた PR を GitHub から、最後のリリースの
タグの後に本番ブランチへマージされた PR を Git から足す。何も書かない（見守りプロセスも起動しない）。

- 判定（`build`・`sprint_of`・`tag_glob`・`parse_merges` など）は I/O を持たない
- 読み取り（`read_github`・`read_unreleased`・`sprint_records`）は、GitHub や Git を読めなければ結果を失敗にせず、
  `warnings` に理由を出してその欄を空にする
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, NamedTuple, Optional

import sqlalchemy as sa

from ndf import contracts
from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.adapters.github_pulls import pull_url
from ndf.contracts import result
from ndf.core import branch_strategy, tracker
from ndf.progress import command, lane, model, stages, store
from ndf.progress.lane import liveness
from ndf.progress.plan import idle, run
from ndf.progress.plan import plan_id
from ndf.progress.plan.status_view import TOOL, status_of

# レーンのグループ: 動いている（生死が alive）・保留（held）・未着手・その他
RUNNING, HELD, PENDING, OTHER = "running", "held", "pending", "other"
GROUPS = (RUNNING, HELD, PENDING, OTHER)
# 未着手とみなすレーンの状態（after 待ちも含む）
PENDING_STATES = (lane.PENDING, lane.WAITING_AFTER)
# 報告に載せない（終わった）レーンの状態
DONE_STATES = (lane.COMPLETED, lane.CANCELLED)
# PR をどこから見つけたか: スプリントの記録（PR の番号かブランチ）・課題の番号の言及
FROM_RECORD, FROM_MENTION = "record", "issue_mention"
JST = timezone(timedelta(hours=9), "JST")
# 本文と題の課題の番号の言及（`#123`。続けて英数字が来るものは番号でない）
MENTION = re.compile(r"#(\d+)(?![0-9A-Za-z_])")
# マージのコミット（GitHub の既定の題）と squash のコミット（題の末尾の `(#123)`）
MERGE_SUBJECT = re.compile(r"^Merge pull request #(\d+) from \S+$")
SQUASH_SUBJECT = re.compile(r"^(?P<title>.+) \(#(?P<number>\d+)\)$")
# `git log` の 1 コミットの区切り（題と本文の間・コミットの間）
FIELD, RECORD = "\x1f", "\x1e"


class ReportGap(Exception):
    """報告の欄を埋められない（設定が無いなど）。`warnings` に載せ、その欄を空にする。"""


@dataclass(frozen=True)
class Sprint:
    """スプリントの記録のうち、PR を探す手がかり: 記録した PR の番号（`pr`・`design_pr`）とブランチ。"""

    prs: tuple[int, ...]
    branch: Optional[str]


class Pull(NamedTuple):
    """開いた PR。`mentions` は題と本文で言及した番号。"""

    number: int
    title: str
    base: str
    head: str
    url: str
    mentions: frozenset[int]

    @classmethod
    def from_rest(cls, raw: Mapping[str, Any], repo: str) -> Pull:
        """REST の PR の一覧の要素から組む。本文は null のことがある。"""
        number, title, body = int(raw["number"]), str(raw["title"]), raw["body"]
        text = title if body is None else f"{title}\n{body}"
        mentions = frozenset(int(n) for n in MENTION.findall(text))
        return cls(number, title, str(raw["base"]["ref"]), str(raw["head"]["ref"]), pull_url(repo, number), mentions)

    def shown(self, found: str) -> dict[str, Any]:
        return {"number": self.number, "title": self.title, "base": self.base, "head": self.head, "url": self.url, "found": found}


@dataclass(frozen=True)
class Facts:
    """報告の材料。`status` は `status_of` の結果、`free` は `idle.free_of` の空き、`sprints` はスプリントの ID → 記録、
    `idle_lanes` は空いた時間の一覧から足したレーン → 課題、`titles` は課題 → 題（GitHub を読めなければ None）、
    `pulls` は開いた PR、`unreleased` はリリースの後のマージ（読めなければ None）。"""

    status: Mapping[str, Any]
    free: Mapping[str, Any]
    sprints: Mapping[str, Sprint]
    idle_lanes: Mapping[str, int]
    titles: Optional[Mapping[int, str]]
    pulls: Sequence[Pull]
    unreleased: Optional[Mapping[str, Any]]
    now: datetime
    warnings: Sequence[str]


# --- 判定（I/O を持たない） -------------------------------------------------------------------------------


def lane_group(item: Mapping[str, Any]) -> str:
    """レーンのグループ。生死の判定を先に見て、無ければレーンの状態で決める。"""
    kind = item["liveness"]["kind"] if isinstance(item.get("liveness"), Mapping) else None
    if kind == liveness.ALIVE:
        return RUNNING
    if kind == liveness.HELD:
        return HELD
    if item["state"] in PENDING_STATES:
        return PENDING
    return OTHER


def current_row(item: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """レーンの今の行: 実行中の行、無ければ最初の未着手の行。"""
    rows = item["rows"]
    return next((r for r in rows if r["state"] == lane.RUNNING), None) or next((r for r in rows if r["state"] == lane.PENDING), None)


def issues_of(row: Optional[Mapping[str, Any]]) -> list[int]:
    if row is None or row["input"].get("kind") != "sprint":
        return []
    return sorted(int(n) for n in row["input"]["issues"])


def lane_pulls(issues: Sequence[int], sprint: Optional[Sprint], pulls: Sequence[Pull]) -> list[dict[str, Any]]:
    """レーンの開いた PR。スプリントの記録（PR の番号かブランチ）で見つかればそれだけを、無ければ課題の番号を言及した PR を返す。"""
    if sprint is not None:
        found = [p for p in pulls if p.number in sprint.prs or (sprint.branch is not None and p.head == sprint.branch)]
        if found:
            return [p.shown(FROM_RECORD) for p in found]
    wanted = set(issues)
    return [p.shown(FROM_MENTION) for p in pulls if wanted & p.mentions]


def _lane_item(item: Mapping[str, Any], facts: Facts) -> dict[str, Any]:
    row = current_row(item)
    issues = issues_of(row)
    sid = row.get("sprint_id") if row is not None else None
    titles = facts.titles if facts.titles is not None else {}
    seen = item.get("liveness")
    out: dict[str, Any] = {
        "lane": item["lane"],
        "group": lane_group(item),
        "state": item["state"],
        "row": row["row"] if row is not None else None,
        "phase": row.get("phase") if row is not None else None,
        "sprint_id": sid,
        "issues": [{"number": n, "title": titles.get(n)} for n in issues],
        "liveness": {"kind": seen["kind"], "reason": seen["reason"]} if isinstance(seen, Mapping) else None,
        "pulls": lane_pulls(issues, facts.sprints.get(sid) if sid else None, facts.pulls),
    }
    if row is not None and "held" in row:
        out["waiting"] = row["held"]
    if "machine_wait" in item:
        out["machine_wait"] = item["machine_wait"]
    if item["lane"] in facts.idle_lanes:
        out["from_idle"] = facts.idle_lanes[item["lane"]]
    return out


def jst_text(at: datetime) -> str:
    return at.astimezone(JST).strftime("%Y-%m-%d %H:%M JST")


def build_report(facts: Facts) -> dict[str, Any]:
    """材料から報告の結果を組む。終わった（completed・cancelled の）レーンは載せない。"""
    m = facts.status["metrics"]
    items = [_lane_item(i, facts) for i in facts.status["items"] if i["state"] not in DONE_STATES]
    counts = {g: sum(1 for i in items if i["group"] == g) for g in GROUPS}
    requests = [{"request": r["request"], "kind": r.get("kind"), "lane": r["lane"], "reason": r["reason"]} for r in m["open_requests"]]
    metrics = {
        "plan_id": m["plan_id"],
        "plan": m["plan"],
        "state": m["state"],
        "counts": counts,
        "machine": dict(facts.free),
        "open_requests": requests,
        "unreleased": dict(facts.unreleased) if facts.unreleased is not None else None,
        "generated_at": facts.now.isoformat(),
        "generated_at_jst": jst_text(facts.now),
    }
    free = facts.free.get("free")
    summary = (
        f"計画 {m['plan']} は{model.label(m['state'])}（動いている {counts[RUNNING]}・保留 {counts[HELD]}・未着手 {counts[PENDING]}・"
        f"その他 {counts[OTHER]}・空き {free if free is not None else '不明'}・開いたリクエスト {len(requests)}）"
    )
    return result.result(TOOL, result.OK, summary, items=items, metrics=metrics, warnings=list(facts.warnings))


def sprint_of(context: Mapping[str, Any]) -> Sprint:
    """スプリントの文脈から、PR を探す手がかり（`pr`・`design_pr` の番号と `branch`）。"""
    prs = tuple(int(context[k]) for k in ("pr", stages.DESIGN_PR) if isinstance(context.get(k), int))
    branch = context.get("branch")
    return Sprint(prs, branch if isinstance(branch, str) and branch else None)


def tag_glob(tag: Optional[str], plugin: Optional[str]) -> str:
    """リリースのタグの書式（`branch_strategy.release.tag`）から、`git tag --list` に渡すパターン。"""
    if not tag:
        raise ReportGap("ブランチ戦略がリリースのタグを作らない設定で、最後のリリースを求められない")
    if plugin is not None:
        tag = tag.replace(branch_strategy.PLUGIN_SLOT, plugin)
    if branch_strategy.PLUGIN_SLOT in tag:
        raise ReportGap(f"タグの書式 {tag} がプラグインの名前を持つのに、release.plugin が無い")
    return tag.replace(branch_strategy.VERSION_SLOT, "*")


def version_of_tag(glob: str, tag: str) -> str:
    head, _, tail = glob.partition("*")
    return tag[len(head) : len(tag) - len(tail)]


def parse_merges(log: str) -> list[tuple[int, str]]:
    """`git log --format=%s<FIELD>%b<RECORD>` の出力から、マージされた PR の（番号, 題）を出力の順で返す。"""
    out = []
    for record in log.split(RECORD):
        subject, _, body = record.strip("\n").partition(FIELD)
        merged = MERGE_SUBJECT.match(subject)
        if merged is not None:
            title = next((line.strip() for line in body.splitlines() if line.strip()), "")
            out.append((int(merged.group(1)), title))
            continue
        squashed = SQUASH_SUBJECT.match(subject)
        if squashed is not None:
            out.append((int(squashed.group("number")), squashed.group("title")))
    return out


# --- 読み取り -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReleaseRef:
    """リリースの後のマージを読む先: タグのパターン・本番ブランチの追跡参照・PR の URL を作る `<所有者>/<リポジトリ>`。"""

    glob: str
    ref: str
    repo: str


def read_unreleased(git: Any, ref: ReleaseRef) -> tuple[Optional[dict[str, Any]], list[str]]:
    """最後のリリースのタグ（パターンに合う、本番ブランチから辿れるタグの最新）から本番ブランチまでにマージされた PR。

    手元の参照を読むだけで取得（fetch）はしない。読めなければ（None, 理由）。"""
    try:
        tags = git.run("tag", "--list", ref.glob, "--merged", ref.ref, "--sort=-v:refname").split()
        if not tags:
            return None, [f"{ref.ref} から辿れるリリースのタグ（{ref.glob}）が手元に無い"]
        log = git.log_of(f"{tags[0]}..{ref.ref}", "--first-parent", f"--format=%s{FIELD}%b{RECORD}")
    except GitError as exc:
        return None, [f"リリースの後のマージを Git から読めない: {exc}"]
    pulls = [{"number": n, "title": t, "url": pull_url(ref.repo, n)} for n, t in parse_merges(log)]
    return {"tag": tags[0], "version": version_of_tag(ref.glob, tags[0]), "ref": ref.ref, "pulls": pulls}, []


def release_ref(git: Any, strategy: branch_strategy.Strategy) -> ReleaseRef:
    """作業場所のリモートとブランチ戦略から、リリースの後のマージを読む先を求める。"""
    remote = git.remote()
    glob = tag_glob(strategy.section["release"].get("tag"), strategy.release_plugin)
    return ReleaseRef(glob, f"{remote}/{strategy.production}", git.remote_repo(remote))


@dataclass(frozen=True)
class GitHubFacts:
    titles: Optional[dict[int, str]]
    pulls: list[Pull]
    warnings: list[str]


def read_github(make: Callable[[], Any], issues: Iterable[int], tickets: bool = False) -> GitHubFacts:
    """Issue の題（1 束）と開いた PR の一覧を読む。読めない部分は欄を空にして理由を返す。

    `tickets` が真（Issue を Redmine で管理する）なら、番号の同じ GitHub の Issue は別のものなので題を読まない（#5418）。"""
    try:
        gh = make()
    except (github.GitHubError, GitError) as exc:
        return GitHubFacts(None, [], [f"GitHub を読めない（課題の題と PR を空にした）: {exc}"])
    warnings: list[str] = []
    titles: Optional[dict[int, str]] = None
    pulls: list[Pull] = []
    wanted = [] if tickets else sorted(set(issues))
    try:
        got = gh.nodes(wanted, "issue", "title") if wanted else {}
        titles = {n: str(v["title"]) for n, v in got.items() if v.get("title")}
    except github.GitHubError as exc:
        warnings.append(f"課題の題を GitHub から読めない: {idle.github_failure(exc)}")
    try:
        pulls = [Pull.from_rest(p, gh.repo) for p in gh.pages(f"/repos/{gh.repo}/pulls", {"state": "open"})]
    except github.GitHubError as exc:
        warnings.append(f"開いた PR を GitHub から読めない: {idle.github_failure(exc)}")
    return GitHubFacts(titles, pulls, warnings)


def sprint_ids(rows: Mapping[str, Sequence[lane.LaneRow]]) -> list[str]:
    return sorted({r.sprint_id for rs in rows.values() for r in rs if r.sprint_id and r.state not in DONE_STATES})


def sprint_records(conn: sa.Connection, ids: Iterable[str]) -> tuple[dict[str, Sprint], list[str]]:
    """スプリントのステートマシンの文脈から PR の手がかりを読む。読めないスプリントは載せず、理由を返す
    （そのレーンの PR は課題の番号の言及から探す）。"""
    out, warnings = {}, []
    for sid in ids:
        try:
            out[sid] = sprint_of(command.machine_context(command.read_current(conn, sid)))
        except (model.Refused, contracts.ContractError) as exc:
            warnings.append(f"スプリント {sid} の記録を読めない（PR は課題の番号の言及から探す）: {exc}")
    return out, warnings


@dataclass(frozen=True)
class Sources:
    """読む先: 生死の材料・GitHub を組む関数・（Git, リリースの後のマージを読む先）を求める関数。組めなければ例外を上げてよい。"""

    probes: liveness.Probes
    hub: Callable[[], Any]
    release: Callable[[], tuple[Any, ReleaseRef]]
    tickets: bool = False  # Issue を Redmine で管理するか


def _unreleased(release: Callable[[], tuple[Any, ReleaseRef]]) -> tuple[Optional[dict[str, Any]], list[str]]:
    try:
        git, ref = release()
    except (ReportGap, GitError, command.FactUnknown) as exc:
        return None, [f"リリースの後のマージを求められない: {exc}"]
    return read_unreleased(git, ref)


def report_of(
    pid: str,
    view: lane.PlanView,
    rows: dict[str, list[lane.LaneRow]],
    sprints: tuple[Mapping[str, Sprint], list[str]],
    sources: Sources,
    now: datetime,
) -> dict[str, Any]:
    """読んだ計画とレーンから報告を組む（`report` の本体。`sprints` は `sprint_records` の結果、GitHub と Git は `sources` から読む）。"""
    status = status_of(pid, view, rows, now, sources.probes)
    # `status` の開いたリクエストは種類を持たないので、リクエストの中身の kind を足す
    kinds = {r.key: r.body.get("kind") for r in view.open_requests()}
    status["metrics"]["open_requests"] = [{**r, "kind": kinds.get(r["request"])} for r in status["metrics"]["open_requests"]]
    free, warnings = idle.free_of(view, rows, sources.probes.wrappers())
    live = [i for i in status["items"] if i["state"] not in DONE_STATES]
    hub = read_github(sources.hub, {n for i in live for n in issues_of(current_row(i))}, sources.tickets)
    unreleased, gaps = _unreleased(sources.release)
    idle_lanes = {name: spec.idle for name, spec in view.lanes.items() if spec.idle is not None}
    facts = Facts(
        status=status,
        free=free,
        sprints=sprints[0],
        idle_lanes=idle_lanes,
        titles=hub.titles,
        pulls=hub.pulls,
        unreleased=unreleased,
        now=now,
        warnings=[*(status["warnings"] if "warnings" in status else []), *sprints[1], *warnings, *hub.warnings, *gaps],
    )
    return build_report(facts)


def command_report(plan: str, where: run.Where) -> dict[str, Any]:
    """`ndf lanes report <計画>`。`status` と同じく、ステートマシンを読んでトランザクションを閉じてから生死の材料と GitHub・Git を読む。
    何も書かず、見守りプロセスも起動しない。"""
    with store.open_store(where.url, where.root) as st:
        with store.transaction(st) as conn:
            pid = plan_id(where.repo, plan)
            view, rows = lane.read_view(conn, pid)
            sprints = sprint_records(conn, sprint_ids(rows))
        opened = list(st.warnings)

    def hub() -> github.GitHub:
        return github.GitHub(Git(where.cwd).remote_repo(), github.client())

    def release() -> tuple[Git, ReleaseRef]:
        git = Git(where.cwd)
        return git, release_ref(git, command.strategy(where.cwd))

    sources = Sources(run.probes(where.repo, plan), hub, release, tracker.redmine_main(where.cwd) is not None)
    out = report_of(pid, view, rows, sprints, sources, datetime.now(UTC))
    if opened:
        out.setdefault("warnings", []).extend(opened)
    return out
