"""`ndf queue` の外の口（`plan.World` の本物）: git・GitHub・AI・`ndf run` の起動（#5880）。

- Issue・PR の状態は写しを持たず、そのつど GitHub から読む。`ndf run` の状態は各リポジトリの `ndf run` の記録（`.ndf/run`）から読む
- AI は読むだけの Tool でメインディレクトリへ閉じ込めて呼ぶ（`Outside.decide`）。指示は `workflow/queue/judge.md`
- 閉じる・追記するときは、根拠の値を本文の末尾へ足してから行う
- 材料にはリポジトリの決まり（フェーズ・本番と宛て先のブランチ・検証ブランチ・承認・リリースの形）を、`ndf run` と同じ読み方
  （宛て先のブランチの `.ndf/project.json`。`destination`・`branch_strategy`）で載せる。設定が無ければ無いとわかる値で載せる（#5920）
- `ndf run` は Issue ごとに新しいセッションの子プロセスで起動し、終わるのを待たない（このプロセスが落ちても `ndf run` は続く）
- 承認を待つ `ndf run` の材料は記録の `approval` から読み、人の回答は `ndf run <番号> --approve`（却下なら `--reject <理由>`）で渡す（#5918）
- 中断の間は、流している Issue に `ndf run --stop` と同じ止める求め（`halt`）を書き、時間の上限を過ぎたら子の組を止める
- マシン間のロック（`domains.run.lock`）は `git fetch` の 1 回で読み、このマシンが持つ Issue のロックを延ばす（#5926）
- 意味の順序は GitHub の Issue の依存（REST の `/issues/{番号}/dependencies/blocked_by`）へ足す。開いた blocked by の数は
  Issue の一覧の `issue_dependencies_summary.blocked_by` で読む
- 動いている `ndf run` の記録が `queue.stall` の秒より長く変わっていなければ、止まり（`plan.STALLED`）として返す。
  止めるのは `ndf run --stop` と同じ口（`stop.stop_issues`）で行う（#5892）
- 人へ知らせるときは `ndf notify` と同じ Slack の口（`notify.slack_settings`・`notify.slack_call`）で 1 回送る。設定は
  環境変数とメインディレクトリから上の `.env` から読み、無ければ送らない（#5896）
- 認証（gh・`claude auth status`・クラウド）は周ごとに確かめ、切れた種類と理由を返す（`auth`。#5895）
- 利用先のリポジトリの開いた Issue が blocked by に持ち、前のバージョンの後に閉じた Issue を、バージョンを出す理由として材料の
  `downstream` に載せる（REST の `/issues/{番号}/dependencies/blocking`。#5938）
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from ndf import child_command, contracts
from ndf.adapters import ci, git, github, notify
from ndf.contracts import limits
from ndf.core import branch_strategy, places
from ndf.domains.queue import trigger
from ndf.domains.queue.plan import ANSWERS, APPROVALS, FINISHED, STALLED
from ndf.domains.relay import account_metered
from ndf.domains.release import ndf_settings
from ndf.domains.run import children, debt, destination, detach, flow, gate, halt, lock, order, report, stop
from ndf.domains.run.outside import Failed, Outside
from ndf.progress import records

PROMPT = "workflow/queue/judge.md"
SCHEMA = "workflow/queue/judge.schema.json"
LIMIT = "queue.judge"
# 動いている `ndf run` を止まりとして扱う、記録が変わらない秒
STALL = "queue.stall"
# 材料に載せる本文の文字数（1 件ごと）。全文は AI が読める
BODY = 300
# バージョンを出す `ndf run --release` を起動したときの、このプロセスの起動の表のキー
RELEASE = 0
# 残りの確かめが済んだことを人か AI が書く、Issue の本文の見出し `## 進行` の中身（#5906）
_PROGRESS = re.compile(rf"^{re.escape(records.ISSUE_SECTION)}[ \t]*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)


def _search_time(at: str) -> str:
    return datetime.fromisoformat(at).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stalled_reason(row: Mapping[str, Any], now: datetime) -> Optional[str]:
    """進み具合の 1 行（`report.status_row`）が、動いているのに記録が `queue.stall` の秒より長く変わっていなければ、その理由。ほかは None。"""
    if row["result"] != flow.RUNNING or not row.get("updated_at"):
        return None
    idle = (now - datetime.fromisoformat(row["updated_at"])).total_seconds()
    limit = limits.seconds(STALL)
    if idle < limit:
        return None
    return f"工程 {row['step']} が {idle / 60:.0f} 分進んでいない（上限 {limit / 60:.0f} 分。最後に変わった時刻 {row['updated_at']}）"


def _head(body: Optional[str]) -> Optional[str]:
    """本文の先頭（材料に載せる分）。本文が無ければ None。"""
    return body[:BODY] if body else None


def progress_of(body: Optional[str]) -> Optional[str]:
    """本文の `## 進行` の中身（次の `## ` の見出しまで）。見出しが無ければ None。"""
    found = _PROGRESS.search(body) if body is not None else None
    return None if found is None else found[1].strip()


def open_blockers(issue: Mapping[str, Any]) -> int:
    """Issue の一覧の 1 件の、開いた blocked by の数。"""
    summary = issue.get("issue_dependencies_summary")  # 依存の集計を返さない GitHub（Enterprise Server など）は依存が無いとみなす
    return int(summary["blocked_by"]) if summary else 0


def blocking_count(issue: Mapping[str, Any]) -> int:
    """Issue の一覧の 1 件を blocked by に持つ、開いた Issue の数。"""
    summary = issue.get("issue_dependencies_summary")
    return int(summary["blocking"]) if summary else 0


def issue_repo(issue: Mapping[str, Any]) -> str:
    """Issue の `html_url` から `owner/repo`。"""
    return "/".join(issue["html_url"].split("/")[3:5])


def unmet_text(row: Mapping[str, Any]) -> str:
    """`partial` の記録に残った、満たしていない受け入れ条件を 1 つの文にする。"""
    return " / ".join(row["unmet"])


def repo_rules(project: Mapping[str, Any], base: str) -> dict[str, Any]:
    """宛て先のブランチ `base` の `.ndf/project.json` の中身 `project` から、判断に使うリポジトリの決まり（#5920）。

    `approval.production` は本番ブランチへ入れる前に人の承認が必要か（`ndf run` と同じく運用中のフェーズだけ。`gate.guarded`）。
    ブランチ戦略の設定が無ければ、宛て先のブランチがそのまま本番へ届き、承認の形とリリースの形は None（設定が無い）。
    設定が壊れていれば、その理由を `error` に書き、設定が無いときと同じ値にする（判断を止めない）。"""
    phase = branch_strategy.project_phase(project)
    rules: dict[str, Any] = {
        "phase": phase,
        "base": base,
        "production": base,
        "verify": [],
        "approval": {"production": gate.guarded(phase), "target": None, "via": None},
        "release": None,
    }
    if branch_strategy.SECTION not in project:
        return rules
    try:
        strategy = branch_strategy.of_project(project)
    except branch_strategy.StrategyError as exc:
        return {**rules, "error": f"{branch_strategy.SECTION} の設定が壊れている: {exc.reason}"}
    route = branch_strategy.route_of(strategy)
    section = strategy.section
    rules.update(
        production=strategy.production,
        verify=[t["branch"] for t in strategy.verify_branches],
        approval={**rules["approval"], "target": section["approval"]["target"], "via": strategy.approval_via},
        release={
            "form": section["release"]["form"],
            "strategy": strategy.release_strategy,
            "versioned": route.bump,
            "release_pr": route.release_pr,
        },
    )
    return rules


class World:
    """`concurrency` はマシン全体で同時に流す `ndf run` の数、`account` は AI を起動するアカウントの明示の名前。"""

    def __init__(self, concurrency: int, account: Optional[str] = None):
        self.concurrency, self.account = concurrency, account
        self._procs: dict[tuple[str, int], subprocess.Popen[bytes]] = {}

    def _git(self, main: str) -> git.Git:
        return git.Git(Path(main))

    def _hub(self, main: str) -> github.GitHub:
        return github.GitHub(self._git(main).remote_repo(), github.client())

    def limits(self, main: str) -> Mapping[str, Any]:
        return ndf_settings.load(Path(main)).queue

    def auth(self, main: str) -> dict[str, str]:
        """切れている認証（`plan.AUTH_KINDS` の種類）と理由。すべて通れば空。

        gh は GitHub へ 1 回要求して 401（認証が無いを含む）だけを切れとみなす（届かない失敗は測る側が扱う）。
        AI は、Bedrock を使う環境ならクラウド（`aws sts get-caller-identity`）、ほかは `claude auth status`
        （ログインと `configDirectory`。`ndf run --detach` と同じ確かめ）を見る。"""
        out: dict[str, str] = {}
        try:
            self._hub(main).rest("GET", "/rate_limit")
        except github.GitHubError as exc:
            if exc.status == 401 or (exc.status == 0 and not exc.passing):
                out["gh"] = f"GitHub の認証が切れている（{exc}）。gh auth login する"
        target = account_metered.from_env(os.environ)
        if target is not None:
            fail = account_metered.verify_identity(os.environ, target)
            if fail is not None:
                out["cloud"] = (
                    f"{target.label()} の認証が切れている（{fail[1] or fail[0]}）。aws sso login --profile {target.profile} などで入り直す"
                )
        else:
            problem = detach.account_login_problem(os.environ, Path(main), self.account)
            if problem is not None:
                out["claude"] = problem
        return out

    def _base(self, main: str) -> tuple[git.Git, str, str]:
        """デフォルトブランチを取得し、git・名前・先頭のコミットを返す。"""
        repo_git = self._git(main)
        remote = repo_git.remote()
        base = repo_git.remote_default_branch(remote)
        if base is None:
            raise Failed(f"{remote} の既定ブランチが分からない")
        repo_git.fetch_branch_or_raise(remote, base)
        return repo_git, base, repo_git.run("rev-parse", f"{remote}/{base}").strip()

    def _merged(self, main: str, base: str, at: str) -> list[dict[str, Any]]:
        """`at` より後にデフォルトブランチ `base` へマージした PR（GitHub の検索の先頭の 100 件。起点の値はそれより小さい）。"""
        hub = self._hub(main)
        query = f"repo:{hub.repo} is:pr is:merged base:{base} merged:>{_search_time(at)}"
        return list(hub.rest("GET", "/search/issues", params={"q": query, "per_page": 100})["items"])

    def measure(self, main: str, last: Optional[Mapping[str, Any]]) -> trigger.Measured:
        repo_git, base, head = self._base(main)
        if last is None:
            return trigger.Measured(head, 0, 0)
        lines = trigger.changed_lines(repo_git, last["commit"], head, ndf_settings.load(Path(main)).debt)
        return trigger.Measured(head, lines, len(self._merged(main, base, last["at"])))

    def base_ci(self, main: str) -> Optional[dict[str, Any]]:
        """デフォルトブランチの最新のコミットの CI が落ちていれば、ブランチ・コミット・落ちたチェックの名前。落ちていなければ None。"""
        _git, base, head = self._base(main)
        failed = [c.name for c in ci.latest(self._hub(main).check_runs(head)) if c.failed]
        return {"branch": base, "commit": head, "failed": failed} if failed else None

    def hold_merges(self, main: str, fix: Optional[int], reason: str) -> None:
        order.hold_merges(self._run_folder(main), fix, reason)

    def lift_merges(self, main: str) -> None:
        order.lift_merges(self._run_folder(main))

    def _since(self, main: str) -> tuple[git.Git, str, str, str, str]:
        """前のバージョン（デフォルトブランチから届く最も新しいタグ。無ければ最初のコミット）。git・ブランチ・先頭・前のバージョン・その時刻。"""
        repo_git, base, head = self._base(main)
        tagged = repo_git.attempt("describe", "--tags", "--abbrev=0", head)
        since = tagged.stdout.strip() if tagged.returncode == 0 else repo_git.run("rev-list", "--max-parents=0", head).split()[-1]
        return repo_git, base, head, since, repo_git.run("log", "-1", "--format=%cI", since).strip()

    def release_scope(self, main: str) -> dict[str, Any]:
        """前のバージョンからの変更の量と、入る PR。"""
        repo_git, base, head, since, at = self._since(main)
        lines = trigger.changed_lines(repo_git, since, head, ndf_settings.load(Path(main)).debt)
        pulls = [{"number": p["number"], "title": p["title"]} for p in self._merged(main, base, at)]
        return {"since": since, "lines": lines, "pulls": pulls}

    def downstream(self, main: str) -> list[dict[str, Any]]:
        """利用先のリポジトリの開いた Issue が blocked by に持つ、前のバージョンの後に閉じた Issue（#5938）。

        閉じたのにリリース済みのバージョンに入っていない直しで、利用先が待っている。バージョンを出す理由として判断の材料に載せる。"""
        _git, _base, _head, since, at = self._since(main)
        hub = self._hub(main)
        out: list[dict[str, Any]] = []
        query = f"repo:{hub.repo} is:issue is:closed closed:>{_search_time(at)}"  # 検索の先頭の 100 件（`_merged` と同じ）
        for i in hub.rest("GET", "/search/issues", params={"q": query, "per_page": 100})["items"]:
            if not blocking_count(i):
                continue
            waiting = [
                {"repo": issue_repo(w), "number": w["number"], "title": w["title"]}
                for w in hub.pages(f"/repos/{hub.repo}/issues/{int(i['number'])}/dependencies/blocking", {"per_page": 100})
                if w["state"] == "open" and issue_repo(w) != hub.repo
            ]
            if waiting:
                out.append({"issue": i["number"], "title": i["title"], "since": since, "waiting": waiting})
        return out

    def rules(self, main: str) -> dict[str, Any]:
        """リポジトリの決まり（`repo_rules`）。宛て先のブランチは `ndf run` と同じく、メインディレクトリの設定の `branches.base`（無ければ既定ブランチ）。"""
        repo_git = self._git(main)
        remote = repo_git.remote()
        error = None
        try:
            base = destination.main_base(Path(main), repo_git, remote)
        except Failed as exc:  # 壊れた設定でも判断は止めず、既定ブランチで読んで理由を添える
            error, base = str(exc), self._base(main)[1]
        repo_git.fetch_branch_or_raise(remote, base)
        rules = repo_rules(destination.project_at(Path(main), f"{remote}/{base}"), base)
        return rules if error is None else {**rules, "error": error}

    def _run_folder(self, main: str) -> Path:
        return places.resolve("ndf-run", Path(main))

    def run_states(self, main: str, numbers: Sequence[int]) -> dict[int, tuple[Optional[str], Optional[str], Optional[str]]]:
        """Issue ごとの `ndf run` の状態の語・工程・理由。このプロセスが起動した `ndf run` が動いていれば、記録に関わらず流している。
        動いている記録が `queue.stall` の秒より長く変わっていなければ止まり（`STALLED`）。"""
        rows = {int(r["name"][1:]): r for r in report.progress_rows(self._run_folder(main), numbers)} if numbers else {}
        now = datetime.now(timezone.utc)
        out: dict[int, tuple[Optional[str], Optional[str], Optional[str]]] = {}
        for number in numbers:
            proc = self._procs.get((main, number))
            idle = stalled_reason(rows[number], now) if number in rows else None
            if idle is not None:
                out[number] = (STALLED, rows[number].get("step"), idle)
            elif proc is not None and proc.poll() is None:
                out[number] = ("running", None, None)
            elif number in rows and rows[number]["result"] == flow.PARTIAL:
                out[number] = (flow.PARTIAL, rows[number].get("step"), unmet_text(rows[number]))
            elif number in rows:
                out[number] = (rows[number]["result"], rows[number]["step"], rows[number]["reason"])
            else:
                out[number] = ("stopped", None, "ndf run が記録を残さずに終わった")
        return out

    def locks(self, main: str, mine: Sequence[int]) -> dict[int, str]:
        """他のマシンが流している Issue → マシンの名前。`mine`（この計画が持つ Issue）のうちこのマシンのロックは延ばす。"""
        repo_git, who = self._git(main), lock.machine()
        remote = repo_git.remote()
        found = lock.read_locks(repo_git, remote)
        for number in dict.fromkeys(mine):
            if number in found and found[number].machine == who:
                lock.renew(repo_git, remote, found[number])
        return lock.running_elsewhere(found, who)

    def blocked(self, main: str) -> list[int]:
        """開いた blocked by が残る、開いている Issue。"""
        hub = self._hub(main)
        rows = hub.pages(f"/repos/{hub.repo}/issues", {"state": "open", "per_page": 100})
        return [i["number"] for i in rows if open_blockers(i) > 0]

    def block(self, main: str, issue: int, by: int) -> None:
        """`issue` の blocked by に `by` を足す（足すだけ。消さない）。"""
        hub = self._hub(main)
        blocker = hub.rest("GET", f"/repos/{hub.repo}/issues/{int(by)}")["id"]
        hub.rest("POST", f"/repos/{hub.repo}/issues/{int(issue)}/dependencies/blocked_by", {"issue_id": blocker})

    def hold(self, main: str, numbers: Sequence[int], overdue: bool) -> None:
        folder = self._run_folder(main)
        for number in numbers:
            halt.request(folder, number)
            if overdue:  # 急ぐとき: 今の工程を捨てて止める。記録は最後に済んだ工程まで残る
                try:
                    children.stop_recorded(folder, number)
                except children.Refused as exc:  # 別のホストの子は止められない。工程の境目で止まる
                    print(f"#{number} の子を止められない: {exc}", file=sys.stderr, flush=True)

    def stop(self, main: str, numbers: Sequence[int]) -> None:
        """`ndf run --stop` と同じ口で止める。止まりを確かめられなくても、工程の境目で止まる求めは残る。"""
        _items, notes = stop.stop_issues(self._run_folder(main), list(numbers), os.environ)
        for note in notes:
            print(note, file=sys.stderr, flush=True)

    def _open_issues(self, main: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """開いている Issue（最後の `ndf run` の結果と `## 進行` を添える）と、`partial` で終わった確かめ待ち。"""
        hub = self._hub(main)
        rows = {int(r["name"][1:]): r for r in report.progress_rows(self._run_folder(main))}
        issues: list[dict[str, Any]] = []
        verifying: list[dict[str, Any]] = []
        for i in hub.pages(f"/repos/{hub.repo}/issues", {"state": "open", "per_page": 100}):
            if i["html_url"].rsplit("/", 2)[-2] != "issues":  # 一覧は PR も返す
                continue
            labels = [label["name"] for label in i["labels"]]
            item = {
                "number": i["number"],
                "title": i["title"],
                "labels": labels,
                "body": _head(i["body"]),
                "progress": progress_of(i["body"]),
                "blocked_by": open_blockers(i),
            }
            row = rows.get(i["number"])
            if row is not None:
                item["run"] = {"result": row["result"], "pr": row["pr"], **({"unmet": row["unmet"]} if "unmet" in row else {})}
                if row["result"] == flow.PARTIAL:
                    verifying.append({"issue": i["number"], "reason": unmet_text(row), "progress": item["progress"]})
            issues.append(item)
        return issues, verifying

    def materials(self, main: str, entry: Mapping[str, Any], looked: Mapping[str, Any], wishes: Sequence[Any]) -> dict[str, Any]:
        """判断の材料。Issue ごとに最後の `ndf run` の結果（`partial` なら満たしていない受け入れ条件）と本文の `## 進行` を添え、
        `partial` で終わった開いている Issue を `verifying`（確かめ待ち。`## 進行` があれば確かめが済んだ）に並べる（#5906）。"""
        hub = self._hub(main)
        issues, verifying = self._open_issues(main)
        merged: list[dict[str, Any]] = []
        if entry["last"] is not None:
            _git, base, _tip = self._base(main)
            found = self._merged(main, base, entry["last"]["at"])
            merged = [{"number": p["number"], "title": p["title"], "body": _head(p["body"])} for p in found]
        runs = [r for r in report.progress_rows(self._run_folder(main)) if r["result"] not in FINISHED]
        try:
            downstream: Any = self.downstream(main)
        except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、ほかの材料で判断を続ける
            downstream = {"error": f"{type(exc).__name__}: {exc}"}
        return {
            "repo": hub.repo,
            "rules": self.rules(main),
            "reasons": looked["reasons"],
            "metrics": looked["metrics"],
            "wishes": [w["text"] for w in wishes],
            "plan": {
                k: entry.get(k)
                for k in (
                    "queue",
                    "running",
                    "stuck",
                    "asks",
                    "release_ask",
                    "repeated",
                    "verifying",
                    APPROVALS,
                    ANSWERS,
                    "locked",
                    "blocked",
                )
            },
            "issues": issues,
            "merged_pulls": merged,
            "runs": runs,
            "verifying": verifying,
            "downstream": downstream,
        }

    def judge(self, main: str, materials: Mapping[str, Any]) -> tuple[dict[str, Any], float]:
        prompt = contracts.load_text(PROMPT).format(materials=json.dumps(materials, ensure_ascii=False, indent=1))
        outside = Outside(Path(main), self._git(main).remote_repo(), "", self.account)
        answer, usd, _account = outside.decide(prompt, Path(main), limits.seconds(LIMIT), SCHEMA)
        return answer, usd

    def _add_to_body(self, main: str, number: int, section: str) -> None:
        hub = self._hub(main)
        body = hub.issue_body(number).body
        hub.rest("PATCH", f"/repos/{hub.repo}/issues/{int(number)}", {"body": f"{body}\n\n{section}"})

    def close(self, main: str, number: int, why: str, evidence: str) -> None:
        self._add_to_body(main, number, f"## ndf queue が閉じた理由（{why}）\n\n{evidence}")
        self._hub(main).close_issue(number)

    def umbrella(self, main: str, title: str, body: str) -> int:
        after = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
        return int(debt.file_issue(self._hub(main), title, body, after).rsplit("/", 1)[1])  # 同じ題を 2 度起票しない

    def append(self, main: str, number: int, text: str) -> None:
        self._add_to_body(main, number, f"## ndf queue の追記\n\n{text}")

    def _start(self, main: str, key: int, *args: str) -> None:
        # AI のアカウントは ndf run が起動するたびに登録簿から選ぶ（#5857）
        self._procs[(main, key)] = subprocess.Popen(
            child_command.ndf_command("run", *args), cwd=main, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip

    def launch(self, main: str, number: int) -> None:
        self._start(main, number, str(number))

    def approval(self, main: str, number: int) -> dict[str, Any]:
        """承認を待つ `ndf run` の、何を承認するかと読む材料（記録の `approval`）。記録が無ければ空。"""
        for row in report.progress_rows(self._run_folder(main), [number]):
            if "approval" in row:
                return dict(row["approval"])
        return {}

    def answer(self, main: str, number: int, approved: bool, reason: Optional[str]) -> None:
        """人の回答を添えて `ndf run` の続きを起動する。却下には理由（`plan` が必ず添える）を渡す。"""
        self._start(main, number, str(number), *(["--approve"] if approved else ["--reject", str(reason)]))

    def release(self, main: str, level: str) -> None:
        self._start(main, RELEASE, "--release", level)

    def notify(self, main: str, kind: str, text: str) -> bool:
        """人へ 1 件知らせる。知らせの口（Slack）が設定されていなければ送らずに偽。送れなければ `PostError`。"""
        settings = notify.slack_settings(Path(main), None, dict(os.environ))
        if settings is None:
            return False
        notice = notify.Notice(kind=kind, key=kind, text=f"{text}\n{main}", cwd=Path(main), created_at=time.time())
        payload = {"channel": settings.channel, "text": notice.message(settings.mention)}
        notify.slack_call("chat.postMessage", payload, settings, limits.seconds("notify.slack"))
        return True

    def releasing(self, main: str) -> bool:
        proc = self._procs.get((main, RELEASE))
        return proc is not None and proc.poll() is None
