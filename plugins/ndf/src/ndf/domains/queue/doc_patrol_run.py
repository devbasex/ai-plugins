"""`ndf supervisor` が起動する、利用者向けの文書の巡回の 1 回（`ndf supervisor --doc-patrol`。#7224）。始める時期は `doc_patrol` が決める。

1. ベースブランチの先頭から設定（`workflow.doc_patrol`）と目次（`doc_catalog`）を読み、目次と文書の食い違いをスクリプトで見つける
2. 前の巡回（記録 `RECORD`）から後にマージした PR の利用者向けの変化と変えたファイルを AI に読ませ、説明の無い機能と、合わなくなった文書を
   返させる。AI は目次を見て、関係する文書だけを開く。前の巡回が無い・コードが変わっていない・読ませる PR が無いときは呼ばない
3. 直す所を 1 件の Issue にまとめる。同じ題の Issue が開いていれば、その本文に足す（`doc_patrol_issue`）。目次がほかのリポジトリにあれば、
   目次の行の直しだけはそのリポジトリの Issue にする（1 つの PR は 1 つのリポジトリしか直せない）。新しいページの行は、ページの Issue を待たせる
4. 今の先頭を記録に残す。落ちたら記録を進めず、最短の間隔の後に同じ範囲を巡回し直す

フィーチャートグルで隠している機能は載せずに記録の `hidden` に残し、次の巡回で AI に、見えるようになったかを確かめさせる。設定の切り替えだけで
見えるようになると、その機能を足した PR はもう範囲に無いからである。
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli, contracts
from ndf.adapters import git, github
from ndf.adapters.git_untracked import tracked_files
from ndf.contracts import limits, result
from ndf.core import branch_strategy, json_files, json_pointer
from ndf.core.converge.participants import READ_TOOLS
from ndf.domains.queue import authors, base_span, debt_run, doc_catalog, doc_patrol_issue, release_run
from ndf.domains.queue.doc_catalog import Catalog, Finding
from ndf.domains.queue.scope import is_issue
from ndf.domains.records import assembled
from ndf.domains.release import gather, ndf_settings, notes_decide
from ndf.domains.run import debt, destination, lock, record, start_conditions, trackers
from ndf.domains.run.ai import Failed, Launch, call_ai
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.spend import Spend

# 結果 JSON の tool と、計画がこの子プロセスを起動するオプション（`ndf supervisor --doc-patrol`）
TOOL = cli.tool_of(f"{__package__}.cli")
OPTION = "--doc-patrol"
# 結果の metrics のキー
KEY = "doc_patrol"
POLICY = "queue.doc-patrol"
# 巡回の記録・入力（契機の文）・起動したプロセスの記録・標準出力・標準エラーのファイル（`ndf run` の記録の保存先の中）
RECORD, IN = "doc-patrol.json", "doc-patrol-run.in.json"
STARTED, OUT, ERR = "doc-patrol-run.json", "doc-patrol-run.out", "doc-patrol-run.err"
# 設定の位置と、その形
SETTING = "/workflow/doc_patrol"
SETTING_SCHEMA = branch_strategy.SCHEMA + "#/$defs/DocPatrol"
PROMPT, ANSWER = "workflow/queue/doc_patrol.md", "workflow/queue/doc_patrol.schema.json"
DAY = 24 * 3600
# AI に渡す PR 1 本の、本文の字数と変えたファイルの数の上限
PULL_CHARS, PULL_FILES = 1500, 30
# 1 回に Issue へ載せる、スクリプトが見つけた食い違いの数（本文の長さの上限を超えないため。残りは次の巡回が見つけ直す）
STRUCTURAL_SHOWN = 60
# 変化が利用者に見えるか（AI の回答の `visibility`）
SHOWN, HIDDEN = "shown", "hidden"
NOTHING = "- （無い）"


class Setting(NamedTuple):
    """巡回の設定。`repository` は目次のあるリポジトリ（None はこのリポジトリ）、`changed_lines` の 0 はその契機で始めない。"""

    catalog: str
    repository: Optional[str]
    changed_lines: int
    on_release: bool
    min_days: float

    @property
    def min_seconds(self) -> float:
        return self.min_days * DAY


def default_lines() -> int:
    """設定に書いていないときの、巡回を始めるコードの変更の行数。"""
    return int(limits.value(POLICY, "changed"))


def setting_at(main: Path, at: str) -> Optional[Setting]:
    """ref `at` の設定。書いていなければ None（巡回しない）。形の誤りは `ContractError`。"""
    raw = json_pointer.value_of(destination.project_at(main, at), SETTING, None)
    if raw is None:
        return None
    contracts.require_schema(raw, SETTING_SCHEMA, contracts.ContractError, SETTING)
    kept = Setting(
        catalog=raw["catalog"],
        repository=None,
        changed_lines=default_lines(),
        on_release=True,
        min_days=limits.value(POLICY, "interval") / DAY,
    )
    return kept._replace(**raw)


def base_setting(main: Path) -> Optional[Setting]:
    """取得してあるベースブランチの先頭の設定。書いていなければ None。"""
    repo_git = git.Git(main)
    remote = repo_git.remote()
    return setting_at(main, f"{remote}/{destination.main_base(main, repo_git, remote)}")


# --- 記録 ---


def read_patrolled(folder: Path) -> Optional[dict[str, Any]]:
    """巡回の記録（時刻 `at`・見たコミット `commit`・そのときのバージョン `version`・契機 `trigger`・まだ見えない機能 `hidden`）。無ければ None。"""
    return json_files.read_json(folder / RECORD)


def write_patrolled(folder: Path, row: Mapping[str, Any]) -> None:
    json_files.write_json(folder / RECORD, dict(row))


def write_doc_trigger(folder: Path, trigger: str) -> None:
    """起動する巡回の入力（契機の文）を書く。"""
    json_files.write_json(folder / IN, {"trigger": trigger})


def version_now(main: Path) -> str:
    """本番に出した今のバージョン（計画と同じく、既定ブランチから届く最も新しいタグ）。"""
    return base_span.latest_version(base_span.refresh_base(git.Git(main)))


def doc_code_lines(main: Path, base: base_span.Base, since: str) -> int:
    """`since` からベースブランチの先頭までの、コードの変更の行数。範囲は負債の測りと同じ `debt` の `paths`・`exclude`
    （既定で文書を除く）から、目次を除いたもの（巡回の直した目次で、次の巡回を始めない）。"""
    counted, setting = ndf_settings.load(main).debt, setting_at(main, base.head)
    catalog = [setting.catalog] if setting is not None and setting.repository is None else []
    return sum(debt.changed_lines(base.git, since, base.head, {**counted, "exclude": [*counted["exclude"], *catalog]}))


# --- 1 回 ---


@dataclass
class Turn:
    """1 回の途中の値。`waits` は、目次の行の直しがこの回のページの直しを待つか。"""

    spent: Spend = field(default_factory=Spend)
    read: set[str] = field(default_factory=set)
    found: list[Finding] = field(default_factory=list)
    hidden: list[dict[str, Any]] = field(default_factory=list)
    dropped: list[dict[str, str]] = field(default_factory=list)
    filed: list[dict[str, Any]] = field(default_factory=list)
    waits: bool = False


class Look(NamedTuple):
    """見る対象: メインディレクトリ・ベースブランチ・GitHub・目次・追跡ファイル。"""

    main: Path
    base: base_span.Base
    hub: github.GitHub
    catalog: Catalog
    files: list[str]


def patrol_docs(main: Path, trigger: str) -> dict[str, Any]:
    """1 回巡回し、直す所を Issue にする。結果 JSON を返す。"""
    clock, turn, error = time.monotonic(), Turn(), None
    try:
        said = _patrol_once(main, trigger, turn)
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub・AI のどの失敗でも、記録を進めずに理由を返し、最短の間隔の後にやり直す
        if isinstance(exc, Failed):
            turn.spent += exc.spent
        said = error = f"文書を巡回できない: {type(exc).__name__}: {exc}"
    metrics = {
        "at": record.now(), "trigger": trigger, "read": len(turn.read), "filed": turn.filed, "found": len(turn.found),
        "hidden": len(turn.hidden), "dropped": turn.dropped, "seconds": round(time.monotonic() - clock, 1), "error": error,
        **turn.spent.fields(),
    }  # fmt: skip
    if error is not None:
        return result.stopped(TOOL, "precondition", said, metrics={KEY: metrics})
    return result.result(TOOL, result.OK, said, metrics={KEY: metrics})


def _patrol_once(main: Path, trigger: str, turn: Turn) -> str:
    base = debt_run.patrol_base(main)
    setting = setting_at(main, base.head)
    if setting is None:
        return "設定に目次が無いので巡回しない"
    version, folder = version_now(main), debt_run.patrol_folder(main)
    look = _look_at(main, base, setting)
    built = assembled.paths_at(base.git, base.head, look.files)
    structural = [
        *doc_catalog.catalog_findings(look.catalog, look.files, built),
        *doc_catalog.link_findings(base.git, base.head, look.catalog, look.files, built),
    ]
    past = read_patrolled(folder)
    if past is not None and doc_code_lines(main, base, past["commit"]) > 0:
        _read_changes(look, past, turn)
    left = max(len(structural) - STRUCTURAL_SHOWN, 0)
    turn.found += structural[:STRUCTURAL_SHOWN]
    _file_all(look, turn)
    row = {"at": record.now(), "commit": base.head, "version": version, "trigger": trigger, "hidden": turn.hidden}
    write_patrolled(folder, row)
    where = "・".join(f"{f['repo']}#{f['number']}" for f in turn.filed)
    said = f"直す所 {len(turn.found)} 件を {where} にまとめた" if turn.filed else "直す所は無い"
    more = f"（ほか {left} 件は次の巡回で載せる）" if left else ""
    return f"文書の巡回（契機: {trigger}）: 文書 {len(turn.read)} 本を AI が読み、{said}{more}。{turn.spent.line()}"


def _look_at(main: Path, base: base_span.Base, setting: Setting) -> Look:
    """目次を読む。目次がほかのリポジトリにあれば、その既定ブランチの先頭から GitHub で読む。"""
    hub = github.GitHub(base.git.remote_repo(base.git.remote()), github.client())
    where = hub.repo if setting.repository is None else setting.repository
    text: Optional[str]
    if where.lower() == hub.repo.lower():
        blob = base.git.blobs(f"{base.head}:{setting.catalog}")[0]
        text = None if blob is None else blob.decode("utf-8")
    else:
        there = hub.of_repo(where)
        head = there.rest("GET", f"/repos/{where}/commits/HEAD")["sha"]
        text = there.files_at([head], setting.catalog)[0][0]
    if text is None:
        raise contracts.ContractError(f"目次が無い: {where} の {setting.catalog}")
    catalog = doc_catalog.read_catalog(text, where, setting.catalog, hub.repo)
    return Look(main, base, hub, catalog, tracked_files(base.git, base.head))


# --- AI が読む分 ---


def pull_text(number: int, title: str, body: str, files: Sequence[str]) -> Optional[str]:
    """AI に渡す PR 1 本の材料。本文に利用者向けの変化の章があり、中身が「無し」なら None（渡さない）。章が無ければ本文の始めを渡す。"""
    changes = notes_decide.sections(body).changes
    if not changes and "\n## 利用者向けの変化" in f"\n{body}":
        return None
    told = "\n".join(changes) if changes else body
    more = f" ほか {len(files) - PULL_FILES} 件" if len(files) > PULL_FILES else ""
    return f"### PR #{number}: {title}\n\n変えたファイル: {', '.join(files[:PULL_FILES])}{more}\n\n{told[:PULL_CHARS]}"


def _pull_texts(look: Look, since: str) -> dict[int, str]:
    """`since` の後にベースブランチへ入った PR → AI に渡す材料。"""
    strategy, formats = debt_run.strategy_and_formats(look.main, look.base)
    production = look.base.branch if strategy is None else strategy.production
    commits = gather.included_commits(look.base.git, since, look.base.head, production, formats)
    files = gather.changed_by_pull(look.base.git, commits)
    rows = look.hub.nodes(sorted(commits), "pullRequest", "title body") if commits else {}
    texts = {n: pull_text(n, row["title"], row["body"], sorted(files[n])) for n, row in rows.items() if row}
    return {n: text for n, text in texts.items() if text is not None}


def _document_line(look: Look, document: doc_catalog.Document) -> str:
    changed = doc_catalog.stale_lines(look.base.git, look.base.head, document)
    note = (
        f"（この文書の説明するコードが、文書より後に {changed} 行変わった。大きく変わった）"
        if changed > limits.value(POLICY, "stale")
        else ""
    )
    return f"- `{document.path}`: {document.title} — {document.summary}{note}"


def _catalog_texts(look: Look) -> dict[str, str]:
    """AI に渡す目次の材料: 文書の行と、巡回する文書の範囲。"""
    paths = [p for given, _exclude in look.catalog.include for p in given]
    return {
        "documents": "\n".join(_document_line(look, d) for d in look.catalog.documents) or NOTHING,
        "include": "・".join(f"`{p}`" for p in paths) or "目次の文書と同じ所",
    }


def _read_changes(look: Look, past: Mapping[str, Any], turn: Turn) -> None:
    """前の巡回から後の PR と、まだ見えなかった機能を AI に読ませ、直す所と、まだ見えない機能を `turn` に足す。"""
    texts, waiting = _pull_texts(look, past["commit"]), list(past["hidden"])
    numbers, size = sorted(texts), int(limits.value(POLICY, "count"))
    if not texts and not waiting:
        return
    catalog = _catalog_texts(look)
    known = {*texts, *(n for h in waiting for n in h["pulls"])}
    for at in range(0, max(len(numbers), 1), size):
        prompt = contracts.load_text(PROMPT).format(
            pulls="\n\n".join(texts[n] for n in numbers[at : at + size]) or NOTHING,
            hidden=_waiting_lines(waiting if at == 0 else []),
            **catalog,
        )
        answer, spent, _account = call_ai(prompt, look.main, limits.seconds(POLICY), ANSWER, Launch(None, READ_TOOLS, (look.main,)))
        turn.spent += spent
        turn.read |= {p for p in answer["read"] if p in look.files}
        for change in answer["changes"]:
            _take_change(look, change, known, turn)
        if at == 0:
            turn.hidden += _unanswered(waiting, answer["changes"])


def _unanswered(waiting: Sequence[dict[str, Any]], changes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """まだ見えない機能のうち、AI の回答に無いもの。落とさずに次の巡回へ残す。"""
    answered = {c["title"] for c in changes}
    return [h for h in waiting if h["title"] not in answered]


def _waiting_lines(waiting: Sequence[Mapping[str, Any]]) -> str:
    return "\n".join(f"- {h['title']}（pulls: {h['pulls']}）: {h['what']}" for h in waiting) or NOTHING


def _take_change(look: Look, change: Mapping[str, Any], known: set[int], turn: Turn) -> None:
    """AI の返した変化 1 つを、直す所・まだ見えない機能・載せないものに分ける。"""
    if change["visibility"] == HIDDEN:
        turn.hidden.append({k: change[k] for k in ("title", "what", "pulls")})
    if change["visibility"] != SHOWN:
        return
    why = _why_dropped(look, change, known)
    if why is not None:
        turn.dropped.append({"title": change["title"], "reason": why})
        return
    turn.found += doc_patrol_issue.change_findings(change)
    turn.waits = turn.waits or change["action"] == "new_page"


def _why_dropped(look: Look, change: Mapping[str, Any], known: set[int]) -> Optional[str]:
    """AI の返した変化を載せない理由。載せるなら None。"""
    path = change["path"]
    if not set(change["pulls"]) <= known:
        return "渡していない PR を根拠にしている"
    if change["action"] != "new_page":
        return None if path in look.files and look.catalog.holds(path) else f"{path} は巡回する文書でない"
    if path in look.files:
        return f"新しいページの {path} がもうある"
    return f"{path} はリポジトリの中の場所でない" if path.startswith("/") or ".." in path.split("/") else None


# --- 起票 ---


def _file_all(look: Look, turn: Turn) -> None:
    """直す所を、文書のあるリポジトリと、目次のあるリポジトリの Issue にまとめる。同じリポジトリなら 1 件。"""
    own = trackers.open_tracker(look.main, lambda: look.hub, look.hub.repo)
    if look.catalog.repository.lower() == look.hub.repo.lower():
        _put_issue(look, own, turn.found, turn)
        return
    page = _put_issue(look, own, [f for f in turn.found if not f.in_catalog], turn)
    there = GitHubIssues.of(look.hub.of_repo(look.catalog.repository))
    row = _put_issue(look, there, [f for f in turn.found if f.in_catalog], turn)
    if turn.waits and page is not None and row is not None and own.ref(page) == f"#{page}":
        start_conditions.add_afters(there, row, there.repo, [f"{start_conditions.AFTER}: {own.repo}#{page}"])


def _put_issue(look: Look, issues: trackers.Tracker, findings: Sequence[Finding], turn: Turn) -> Optional[int]:
    """開いている同じ題の Issue に足すか、無ければ作り、番号を返す。直す所が無ければ None。

    `ndf run` が流している最中の Issue は、もう本文を読んでいて足しても直らないので、使わない。"""
    if not findings:
        return None
    usable = authors.reusable(issues.trust_source(), ndf_settings.load(look.main).queue)
    same = (r for r in issues.open_rows() if is_issue(r) and r["title"] == doc_patrol_issue.TITLE and not _is_running(r))
    number = next((int(r["number"]) for r in same if usable(dict(r))), None)
    if number is None:
        number = int(issues.create(doc_patrol_issue.TITLE, doc_patrol_issue.new_body(look.catalog, findings))["number"])
    else:
        body = issues.body(number)
        added = doc_patrol_issue.with_findings(body, findings)
        if added != body:
            issues.refile(number, doc_patrol_issue.TITLE, added)
    turn.filed.append({"repo": issues.repo, "number": number})
    return number


def _is_running(row: Mapping[str, Any]) -> bool:
    return any(label["name"].startswith(lock.LABEL) for label in row["labels"])


# --- 計画が読む結果 ---


def patrol_result(folder: Path) -> dict[str, Any]:
    """`ndf supervisor` が読む、終わった巡回の結果（metrics の `doc_patrol` と `summary`）。止まっていれば `error` に理由。"""
    try:
        got = json.loads(release_run.written_last(folder / OUT))
        return {**got["metrics"][KEY], "summary": got["summary"]}
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた巡回は結果 JSON を出さない
        reason = f"文書の巡回が結果を出さずに終わった: {release_run.written_last(folder / ERR) or '標準エラーも空'}"
        lost = {"at": record.now(), "trigger": None, "read": 0, "filed": [], "seconds": None, "error": reason, "summary": reason}
        return {**lost, **Spend(unread=1).fields()}


def main(main_dir: Path) -> dict[str, Any]:
    """`ndf supervisor --doc-patrol` の本体。"""
    inputs = json.loads((debt_run.patrol_folder(main_dir) / IN).read_text(encoding="utf-8"))
    return patrol_docs(main_dir, str(inputs["trigger"]))
