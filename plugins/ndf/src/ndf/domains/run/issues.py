"""Issue の管理先が GitHub Issues のリポジトリの、`ndf run` と `ndf supervisor` の Issue の操作（管理先のアダプター。#6347）。

Redmine の同じ役目は `issues_redmine.RedmineIssues` が持ち、どちらを使うかは `trackers.open_tracker` だけが決める。
run・queue の各所はこのアダプターの口だけを呼び、GitHub の Issue の API を直接呼ばない。

- 起票・本文の追記と章の置き換え・閉じる・開き直す・依存（blocked by）の追加と削除・閉じているかの読み取り
- 着手の条件の書き込みと読み取り（本文の `## 着手の条件` とラベル `ndf: waiting`。#6154）
- 承認の前にマージしない指定（ラベル `ndf: approve-before-merge` か本文の文。#6300・#6334）
- 開いている Issue の一覧・条件待ちの一覧・名指しした Issue と検索の件数・題と blocked by の相手・マイルストーンとラベルの付与
- GitHub だけの操作（NDF のリポジトリへの不具合の起票・Issue と PR の検索・利用先の blocking の相手）も、`GitHubIssues.of(hub)` で
  この口を通す。run・queue の各所は GitHub の Issue の API を直接呼ばない
"""

from __future__ import annotations

import re
import urllib.parse
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime
from functools import cached_property
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.adapters import github, github_create, github_history, github_kept, publish
from ndf.adapters.github_pulls import closing_keyword_issues, issue_link
from ndf.core import issue_body, issue_sections
from ndf.domains.backlog import issues_gh
from ndf.domains.run import approval_text, criteria_edits, criteria_marks, issue_history, lock, operation, start_conditions
from ndf.domains.run.criteria_edits import Edit

# 承認の前にマージしない指定のラベル（#6300）。付いた Issue は、ndf run が PR を下書きで出し、マージの前に人の承認を待つ。
# 付けるのは人か `ndf supervisor`（`--ask` の要望を判断が読んだとき）。本文に書いた求めは、ラベルが無くても同じに扱う（#6334）
APPROVAL_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: approve-before-merge"
# 指定の出どころがラベル（Redmine ではマーカー）のときの文の終わり。本文の文を出どころにしたものと見分ける（#6587）
BY_LABEL = f"`{APPROVAL_LABEL}` による指定"
# `ndf run` が下書きにした PR のマーカー（#6395）。実行の記録は流したマシンにしか無いので、ロックを取り直した別のマシンも見分けられるよう PR に付ける
DRAFTED_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: drafted"
# 同じ依存がもうある blocked by を足すと、GitHub が 422 の理由に返す語（#6730）
ALREADY_TAKEN = "already been taken"
# 名指しした Issue（リポジトリ。同じリポジトリなら None・番号）
Ref = tuple[Optional[str], int]
# 人の要望で待たせている Issue の待つ相手の読み取り（`hold_states`）の、閉じているか・始まっているかのキー
CLOSED, STARTED = "closed", "started"
_REFS = re.compile(r"^Refs\s+(\S*#R?([1-9][0-9]*))\s*$", re.MULTILINE)


class Waiter(NamedTuple):
    """ある Issue が閉じるのを待つ、開いた Issue。`repo` は管理先と同じリポジトリなら None。待ち方は本文の `after:`（`by_body`）と
    GitHub の blocked by（`by_blocker`）で、両方のこともある。"""

    repo: Optional[str]
    number: int
    by_body: bool = False
    by_blocker: bool = False


class Naming(NamedTuple):
    """ある Issue に本文で触れている Issue。`name` は人が読む参照、`forms` はその `body` の中で、触れられた Issue を指す書き方。"""

    name: str
    body: str
    forms: Collection[str]


def referenced_numbers(body: str, is_ref: Callable[[str], bool]) -> list[int]:
    """PR の本文の `Refs <参照>` が指す番号（出た順・重複なし）。`is_ref` は管理先の参照か（`Tracker.referenced`）で、ほかの参照は数えない。"""
    return list(dict.fromkeys(int(n) for shown, n in _REFS.findall(body) if is_ref(shown)))


def facts_selection(number: int) -> str:
    """Issue 1 件の題・状態と blocked by の相手の、GraphQL の選択（`GitHub.aliased` へ渡す）。"""
    return f"issue(number: {number}) {{ title state blockedBy(first: 50) {{ nodes {{ number state html_url: url }} }} }}"


def issue_repo(issue: Mapping[str, Any]) -> str:
    """Issue の `html_url` から `owner/repo`。"""
    return "/".join(issue["html_url"].split("/")[3:5])


def fact_row(number: int, title: str, closed: bool, by: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Issue 1 件の題・閉じているか・開いた blocked by の相手（リポジトリと番号）。どの管理先のアダプターもこの形で返す。"""
    return dict(issue=number, title=title, closed=closed, blocked_by=list(by))


def issue_fact(number: int, found: Mapping[str, Any]) -> dict[str, Any]:
    """`facts_selection` の 1 件から、題・閉じているかと開いた blocked by の相手。読む権限の無い相手（null）は除く。"""
    blockers = [b for b in found["blockedBy"]["nodes"] if b is not None and b["state"] == "OPEN"]
    by = [{"repo": issue_repo(b), "number": b["number"]} for b in blockers]
    return fact_row(number, found["title"], found["state"] == "CLOSED", by)


def _issue_parts(refs: Sequence[tuple[str, int]], alias: str, fields: str) -> tuple[list[str], list[str], dict[str, Any]]:
    """Issue（`owner/name`・番号）ごとに `fields` を読む、別名 `<alias><並び>` の GraphQL の部分・変数の定義・変数の値。"""
    parts: list[str] = []
    params: list[str] = []
    values: dict[str, Any] = {}
    for i, (owner_name, number) in enumerate(refs):
        owner, name = owner_name.split("/", 1)
        params += [f"$o{i}: String!", f"$n{i}: String!", f"$i{i}: Int!"]
        values.update({f"o{i}": owner, f"n{i}": name, f"i{i}": number})
        parts.append(f"{alias}{i}: repository(owner: $o{i}, name: $n{i}) {{ issue(number: $i{i}) {{ {fields} }} }}")
    return parts, params, values


def condition_query(refs: Sequence[Ref], queries: Sequence[str], repo: str) -> tuple[str, dict[str, Any]]:
    """名指しした Issue の状態と検索の件数を 1 回で読む GraphQL と変数。`repo` はこのリポジトリ（owner/name）。"""
    parts, params, values = _issue_parts([(owner_name or repo, number) for owner_name, number in refs], "c", "state")
    for i, query in enumerate(queries):
        params.append(f"$q{i}: String!")
        values[f"q{i}"] = start_conditions.with_repo(query, repo)
        parts.append(f"s{i}: search(query: $q{i}, type: ISSUE, first: 1) {{ issueCount }}")
    return f"query({', '.join(params)}) {{ {' '.join(parts)} }}", values


def condition_answer(data: Mapping[str, Any], refs: Sequence[Ref], queries: Sequence[str]) -> tuple[dict[Ref, bool], dict[str, int]]:
    """`condition_query` の応答から、名指しした Issue → 閉じたか、検索 → 件数。読めなかったもの（権限が無い・無い番号）は入らない。"""
    closed = {}
    for i, ref in enumerate(refs):
        found = data.get(f"c{i}")
        if found is not None and found.get("issue") is not None:
            closed[ref] = found["issue"]["state"] == "CLOSED"
    counts = {q: int(data[f"s{i}"]["issueCount"]) for i, q in enumerate(queries) if data.get(f"s{i}") is not None}
    return closed, counts


def hold_query(refs: Sequence[tuple[str, int]]) -> tuple[str, dict[str, Any]]:
    """待つ相手の状態・ラベル・閉じる PR の数を 1 回で読む GraphQL と変数。"""
    fields = "state labels(first: 50) { nodes { name } } closedByPullRequestsReferences(first: 1, includeClosedPrs: true) { totalCount }"
    parts, params, values = _issue_parts(refs, "h", fields)
    return f"query({', '.join(params)}) {{ {' '.join(parts)} }}", values


def hold_answer(data: Mapping[str, Any], refs: Sequence[tuple[str, int]], running_label: str) -> dict[tuple[str, int], dict[str, bool]]:
    """`hold_query` の応答から、相手 → 閉じているか・始まっているか。読めなかった相手（権限が無い・無い番号）は入らない。"""
    out: dict[tuple[str, int], dict[str, bool]] = {}
    for i, ref in enumerate(refs):
        got = data.get(f"h{i}")
        if got is None or got.get("issue") is None:
            continue
        found = got["issue"]
        closed = found["state"] == "CLOSED"
        running = any(label["name"].startswith(running_label) for label in found["labels"]["nodes"])
        pulled = found["closedByPullRequestsReferences"]["totalCount"] > 0
        out[ref] = {CLOSED: closed, STARTED: closed or running or pulled}
    return out


def _state_fields(found: Mapping[str, Any]) -> dict[str, Optional[str]]:
    """GraphQL の Issue の `state`・`stateReason` を、REST の行の項目にする。重複で閉じたもの（`DUPLICATE`）は「やらない」と読む。"""
    if found["state"] == "OPEN":
        return issues_gh.state_fields(issues_gh.OPEN)
    return issues_gh.state_fields(issues_gh.COMPLETED if found.get("stateReason") in (None, "COMPLETED") else issues_gh.NOT_PLANNED)


def _already_blocked(exc: github.GitHubError) -> bool:
    """blocked by を足す要求を、同じ依存がもうあるので GitHub が断ったか（422 の `already been taken`。#6730）。"""
    return exc.status == 422 and any(ALREADY_TAKEN in reason for reason in (*exc.reasons, str(exc)))


class ReusedFiling(ABC):
    """同じ題の Issue があれば作らずに使う起票（`file`）。どの管理先でも同じ手順で、候補の読み方・使えるかの追加の確かめ・作り方だけが違う。"""

    @abstractmethod
    def _updated_since(self, after: str) -> Iterable[dict[str, Any]]:
        """`after`（ISO 8601）より後に更新された、開いているものも閉じたものも含む Issue（REST の行の形）。"""

    @abstractmethod
    def create(self, title: str, text: str, labels: Sequence[str] = ()) -> dict[str, Any]: ...

    @abstractmethod
    def _writer_id(self) -> Optional[int]:
        """この管理先で起票する利用者（本人）の ID。読めなければ None。"""

    def is_mine(self, row: Mapping[str, Any]) -> bool:
        """本人が作成した Issue の行か。起票の代わりに使い回してよいのは、本人のものだけである（#7752）。本人か作成した人を読めなければ偽。"""
        me = self._writer_id()
        return me is not None and row["user"] is not None and row["user"]["id"] == me

    def _usable(self, row: Mapping[str, Any]) -> bool:
        """同じ題の Issue `row` を、新しく作る代わりに使ってよいか。"""
        return True

    def file(
        self,
        title: str,
        text: str,
        after: str,
        reusable: Callable[[dict[str, Any]], bool] = lambda _found: True,
        labels: Sequence[str] = (),
    ) -> str:
        """`title` の Issue を作り、URL を返す。`after`（ISO 8601）より後に更新された、本人が作成した Issue に同じ題で `reusable` なものがあれば作らずにその URL。
        `labels` は作るときに付ける。"""
        for found in self._updated_since(after):
            if found.get("title") == title and self.is_mine(found) and reusable(found) and self._usable(found):
                return str(found["html_url"])
        return str(self.create(title, text, labels)["html_url"])


class GitHubIssues(ReusedFiling):
    """GitHub Issues を Issue の管理先にするリポジトリの Issue の操作。`connect` はコードと同じリポジトリの GitHub を作る
    （参照の文だけを作るときは token を読まないよう、初めて読み書きするときに呼ぶ）。`repo`（`<所有者>/<リポジトリ>`）を省けば、作った GitHub から読む。"""

    # マージした PR の本文の closing keywords（`Closes #<番号>`）で Issue が閉じる
    closes_on_merge = True

    def __init__(
        self, connect: Callable[[], github.GitHub], repo: Optional[str] = None, histories: Optional[issue_history.Histories] = None
    ) -> None:
        self._connect, self._repo = connect, repo
        # 読んだ編集の履歴の覚え。呼び手が渡せば、口を作り直しても使い回す（#7856）
        self._histories: issue_history.Histories = {} if histories is None else histories

    @classmethod
    def of(cls, hub: github.GitHub) -> GitHubIssues:
        """作った GitHub `hub` の Issue の操作。"""
        return cls(lambda: hub, hub.repo)

    @cached_property
    def hub(self) -> github.GitHub:
        return self._connect()

    @property
    def repo(self) -> str:
        return self.hub.repo if self._repo is None else self._repo

    def _path(self, number: int, tail: str = "") -> str:
        return f"/repos/{self.hub.repo}/issues/{int(number)}{tail}"

    def _raw(self, number: int) -> dict[str, Any]:
        return dict(self.hub.rest("GET", self._path(number)))

    # --- 参照 ---

    def link(self, number: int) -> str:
        """Issue の URL。"""
        return issue_link(self.repo, number)

    def ref(self, number: int) -> str:
        """PR の本文とコミットのメッセージに書く参照で、人が読む文にも使う（`#<番号>`）。"""
        return f"#{int(number)}"

    def referenced(self, shown: str) -> bool:
        """`Refs` の参照 `shown` がこのリポジトリの Issue を指すか（`#<番号>`）。"""
        return shown.removeprefix("#").isdigit()

    # --- 読み取り ---

    def issue(self, number: int) -> dict[str, Any]:
        """AI に渡す Issue の材料（`title`・`body`）。コメントは別に渡す（`issue_comments`）。"""
        title, authored = self.hub.issue_text(number)
        return {"title": title, "body": authored.body}

    def body(self, number: int) -> str:
        """Issue の本文。"""
        return self.hub.issue_body(number).body

    def authorship(self, number: int, texts: bool) -> issue_history.Authorship:
        """今の題・本文と、だれがいつ書いたかのバージョンの列（#7580）。`texts` が偽なら、バージョンの全文を読まない（読む量が小さい）。
        前に（別のプロセスでも。#7994）読んでいれば、更新の時刻と今の題・本文を REST で確かめ、どれも同じなら GraphQL で読み直さない（#7856）。"""
        key = (self.repo, int(number), texts)
        kept = github_kept.kept_at(self.hub.gate, "history", *key)
        known = self._known_history(key, kept)
        if known is not None:
            self._histories[key] = known
            return known.found
        raw = github_history.read_history(self.hub, number, texts)
        found = issue_history.from_github(raw)
        if found.settled:  # 書き換えの途中を読んだものは、次に読み直す
            self._histories[key] = issue_history.ReadHistory(raw["updatedAt"], found)
            saved = issue_history.to_kept(self._histories[key])
            if kept is not None and saved is not None:
                kept.write(saved)
        return found

    def _known_history(self, key: tuple[str, int, bool], kept: Optional[github_kept.Kept]) -> Optional[issue_history.ReadHistory]:
        """前に読んだ履歴のうち、今の Issue と同じもの。このプロセスの覚えを先に見て、無ければ保存 `kept` を見る。"""
        known = self._histories.get(key)
        saved = kept.read() if known is None and kept is not None else None
        if known is None and saved is None:
            return None
        row = self._raw(key[1])
        if saved is not None:
            known = issue_history.from_kept(saved, row)
        return known if known is not None and known.is_current(row) else None

    def written_comments(self, number: int) -> list[issue_history.Comment]:
        """コメント（書いた人・編集した人・日時）を古い順にすべて（#7580）。"""
        return [issue_history.comment_from_github(c) for c in github_history.read_comments(self.hub, number)]

    def is_closed(self, number: int) -> bool:
        """Issue が閉じているか。"""
        return bool(self._raw(number)["state"] == "closed")

    def reopened_since(self, number: int, since: str) -> bool:
        """時刻 `since`（ISO 8601）より後に、Issue が開き直されたか（#8046）。"""
        at = github_history.last_reopened_at(self.hub, number)
        return at is not None and datetime.fromisoformat(at) > datetime.fromisoformat(since)

    def closed_by_writer(self, number: int) -> bool:
        """閉じた Issue を、書き込み権限のある人が閉じたか。閉じた人か権限を読めなければ偽（#7717）。"""
        who = self._raw(number)["closed_by"]
        return who is not None and self.hub.permission(who["login"]) in github.WRITE_PERMISSIONS

    def start_settled(self, number: int, body: Optional[str] = None) -> bool:
        """本文の `## 着手の条件` が揃った後か（条件があり、条件待ちのラベルが外れている。#6154）。
        `body` があれば、今の本文の代わりに読む（承認の検証の基準の本文。#7595）。"""
        raw = self._raw(number)
        return start_conditions.conditions_settled(raw["body"] if body is None else body, (label["name"] for label in raw["labels"]))

    def is_operation(self, number: int) -> bool:
        """運用の Issue か（ラベル `operation.LABEL`。#7174）。"""
        return operation.LABEL in {label["name"] for label in self._raw(number)["labels"]}

    def approval_required(self, number: int, body: Optional[str] = None) -> Optional[str]:
        """Issue に承認の前にマージしない指定（`APPROVAL_LABEL`。#6300）か、本文にその求め（#6334）があれば、その出どころ
        （ラベルか、当たった本文の文。#6359）。どちらも無ければ None。`body` は `start_settled` と同じ。"""
        raw = self._raw(number)
        if APPROVAL_LABEL in {label["name"] for label in raw["labels"]}:
            return f"ラベル {BY_LABEL}"
        line = approval_text.asking_line(raw["body"] if body is None else body, number)
        return None if line is None else f"本文の文「{line}」"

    def closing_numbers(self, body: str) -> list[int]:
        """PR の本文 `body` が、マージで閉じるとする Issue の番号（closing keywords）。"""
        return closing_keyword_issues(body, self.repo)

    # --- 書き込み ---

    def _writer_id(self) -> Optional[int]:
        """token の利用者の ID。担当者になれないボットの token でも、自分の起票を見分ける（`my_id` は None を返す）。"""
        found = self.hub.viewer().account_id
        return found if found > 0 else None

    def _updated_since(self, after: str) -> Iterable[dict[str, Any]]:
        return self.hub.pages(f"/repos/{self.hub.repo}/issues", {"state": "all", "since": after})

    def create(self, title: str, text: str, labels: Sequence[str] = ()) -> dict[str, Any]:
        """Issue を作り、REST の行を返す。`labels` があれば作るときに付ける。担当者は本人（#7114）。"""
        return github_create.create_issue(self.hub, title, text, labels)

    def refile(self, number: int, title: str, text: str) -> None:
        """Issue の題と本文を `title`・`text` に書き直す（#6534）。"""
        self.hub.rest("PATCH", self._path(number), {"title": title, "body": text})

    def comment(self, number: int, text: str) -> None:
        """Issue にコメントを足す（公開の検査を通す）。"""
        publish.Publisher(self.hub, accounts=frozenset()).comment(number, issue_body.as_notice(text))

    def append(self, number: int, section: str) -> None:
        """Issue の本文の末尾にセクションを足す。"""
        body = self.body(number)
        self.hub.rest("PATCH", self._path(number), {"body": f"{body}\n\n{section}"})

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        """Issue の本文の見出し `heading` の章を `section` に置き換える。無ければ末尾に足す（同じ章を積まない。#6245）。"""
        body = self.body(number)
        self.hub.rest("PATCH", self._path(number), {"body": start_conditions.put_section(body, section, heading)})

    def put_steps(self, number: int, section: str) -> None:
        """運用の Issue の `## 手順` の章を `section` に置き換える。無ければ末尾に足す（#7174）。"""
        self.put_in_body(number, operation.HEADING, section)

    def check_criteria(self, number: int, done: Mapping[str, str]) -> None:
        """本文の受け入れ条件のうち、確かめた条件 `done`（`criteria_marks.tested_criteria`）の行の先頭を `- [x]` にする（#6457）。"""
        changed = criteria_marks.checked_body(self.body(number), done)
        if changed is not None:
            self.hub.rest("PATCH", self._path(number), {"body": changed})

    def revise_criteria(self, number: int, edits: Sequence[Edit], questions: Sequence[str], material: str = "") -> None:
        """受け入れ条件に直し `edits` を当て、当てた所の記録と、人へ問う `questions` と要求の承認の材料 `material`（#7075）を 1 回の書き込みで本文に残す（#7034）。
        問うことがあれば、`wait_on` と同じ理由で条件待ちのラベルを先に付ける。"""
        if questions:
            self.add_label(number, start_conditions.LABEL)
        before = self.body(number)
        body, done = criteria_edits.revised(before, edits)
        body = criteria_edits.with_material(criteria_edits.with_notes(body, done), material)
        body = criteria_edits.with_questions(body, questions)
        if body != before:
            self.hub.rest("PATCH", self._path(number), {"body": body})

    def close(self, number: int, note: str) -> None:
        """Issue を閉じる。`note` は書かない（マージした PR の `Closes` が Issue のタイムラインに残る）。"""
        self.hub.close_issue(number)

    def close_with_note(self, number: int, note: str) -> None:
        """`note` をコメントに書いてから Issue を完了として閉じる（閉じる理由が PR に残らないとき）。"""
        issues_gh.close_with_comment(self.hub, number, issue_body.as_notice(note))

    def turn_away(self, number: int, note: str) -> None:
        """Issue を「やらない」で閉じてから、理由 `note` をコメントに書く。閉じられなければ `GitHubError` で、コメントも書かない（#7643）。"""
        issues_gh.patch_issue(self.hub, number, issues_gh.state_fields(issues_gh.NOT_PLANNED))
        self.comment(number, note)

    def reopen(self, number: int) -> bool:
        """Issue が閉じていれば開き直す。開き直したか（#6094）。"""
        if not self.is_closed(number):
            return False
        self.hub.rest("PATCH", self._path(number), {"state": "open"})
        return True

    def wait_on(self, number: int, unmet: Sequence[str]) -> None:
        """満たせなかった受け入れ条件 `unmet` を本文の `## 着手の条件` に書き、条件待ちのラベルを付ける（#6154）。
        ラベルを先に付ける。本文だけが書かれた間に、条件が揃った後の Issue と読まれないためである（`start_conditions.conditions_settled`）。"""
        self.hub.rest("POST", self._path(number, "/labels"), {"labels": [start_conditions.LABEL]})
        self.put_in_body(number, start_conditions.HEADING, start_conditions.conditions_section(unmet))

    def unlabel_waiting(self, number: int) -> None:
        """条件が揃った Issue から、ラベル `ndf: waiting` を外す。"""
        issues_gh.remove_label(self.hub, number, start_conditions.LABEL)

    def require_approval(self, number: int) -> None:
        """Issue に承認の前にマージしない指定（`APPROVAL_LABEL`）を付ける（#6300）。"""
        self.hub.rest("POST", self._path(number, "/labels"), {"labels": [APPROVAL_LABEL]})

    def add_criterion(self, number: int, text: str) -> None:
        """本文の `## 受け入れ条件` の末尾に、チェックの無い行 `text` を足す。章が無ければ作る（#6587）。"""
        start_conditions.add_line(self, number, issue_sections.HEADING, f"- [ ] {text}")

    def mark_running(self, number: int, who: str, on: bool) -> None:
        """Issue のラベル `ndf: running (<マシン>)` を付ける・外す（補助。失敗は呼び手が知らせるだけにする）。"""
        name = lock.running_label(who)
        if on:
            self.hub.rest("POST", self._path(number, "/labels"), {"labels": [name]})
        else:
            try:
                self.hub.rest("DELETE", self._path(number, f"/labels/{urllib.parse.quote(name, safe='')}"))
            except github.GitHubError as exc:
                if exc.status != 404:  # もう付いていないのは望んだ状態（前の要求が届き、応答だけが切れたときなど）
                    raise

    def issue_id(self, number: int, repo: Optional[str] = None) -> int:
        """Issue の依存の REST が受け取る id。`repo`（owner/name）を渡せば、そのリポジトリの Issue の id（#6769）。"""
        if repo is None:
            return int(self._raw(number)["id"])
        return int(self.hub.rest("GET", f"/repos/{repo}/issues/{int(number)}")["id"])

    def add_blocker(self, number: int, blocker_id: int) -> None:
        """Issue `number` の blocked by に、id が `blocker_id` の Issue を足す。同じ依存がもうあれば、望んだ状態なので成功とする（#6730）。"""
        try:
            self.hub.rest("POST", self._path(number, "/dependencies/blocked_by"), {"issue_id": int(blocker_id)})
        except github.GitHubError as exc:
            if not _already_blocked(exc):
                raise

    def remove_blocker(self, number: int, blocker_id: int) -> None:
        """Issue `number` の blocked by から、id が `blocker_id` の Issue を外す。"""
        self.hub.rest("DELETE", self._path(number, f"/dependencies/blocked_by/{int(blocker_id)}"))

    # --- 分けた Issue を待つ Issue と親（`split`。#7095） ---

    def _elsewhere(self, repo: Optional[str]) -> GitHubIssues:
        """リポジトリ `repo` の Issue の操作。None ならこのリポジトリ。"""
        return self if repo is None else GitHubIssues.of(self.hub.of_repo(repo))

    def waiters(self, number: int) -> list[Waiter]:
        """Issue `number` を、本文の `after:` か blocked by で待つ開いた Issue（ほかのリポジトリのものも含む）。

        本文で待つ Issue は、GitHub が名指しされた側に残す相互参照から探す。ほかのリポジトリの Issue も 1 つの一覧で読める。"""
        blocked = {(issue_repo(r), r["number"]) for r in self.blocking_rows(number) if r["state"] == issues_gh.OPEN}
        me = (self.repo.lower(), number)
        named = {
            (issue_repo(r), r["number"])
            for r in self._naming_rows(number)
            if r["state"] == issues_gh.OPEN and me in start_conditions.after_refs(r["body"], issue_repo(r))
        }
        return [
            Waiter(None if repo.lower() == me[0] else repo, n, (repo, n) in named, (repo, n) in blocked)
            for repo, n in sorted(blocked | named)
        ]

    def _naming_rows(self, number: int) -> list[dict[str, Any]]:
        """Issue `number` に触れている Issue（ほかのリポジトリのものと閉じたものも含む）の行。GitHub が残す相互参照から探す。"""
        events = self.hub.pages(self._path(number, "/timeline"))
        rows = [e["source"]["issue"] for e in events if e.get("event") == "cross-referenced"]
        return [r for r in rows if "pull_request" not in r]

    def naming_issues(self, number: int) -> list[Naming]:
        """Issue `number` に本文で触れている Issue（承認を引き継ぐ元の候補。#7253）。

        公開の Issue にはだれでも触れられるので、作者がこのリポジトリに書き込めるものだけを返す。作者の区分（OWNER など）は、
        その Issue のあるリポジトリでの区分なので使わない。"""
        home = self.repo.lower()
        full = {self.link(number), f"{home}#{number}"}
        rows = [r for r in self._naming_rows(number) if r["body"] and r["user"]]  # 作者のアカウントが消えた Issue は除く
        authors = {r["user"]["login"] for r in rows}
        writers = {a for a in authors if self.hub.permission(a) in github.WRITE_PERMISSIONS}
        return [
            Naming(f"{issue_repo(r)}#{r['number']}", r["body"], full | {f"#{number}"} if issue_repo(r).lower() == home else full)
            for r in rows
            if r["user"]["login"] in writers
        ]

    def wait_also(self, waiter: Waiter, numbers: Sequence[int]) -> None:
        """`waiter` に、このリポジトリの Issue `numbers` も待つ条件を、今の待ち方と同じ形で足す。もう待っているものは足さない。"""
        there = self._elsewhere(waiter.repo)
        if waiter.by_body:
            own = "" if waiter.repo is None else self.repo
            afters = [f"{start_conditions.AFTER}: {own}#{n}" for n in numbers]
            start_conditions.add_afters(there, waiter.number, there.repo, afters)
        if waiter.by_blocker:
            for n in numbers:
                there.add_blocker(waiter.number, self.issue_id(n))

    def share_parent(self, number: int, others: Sequence[int]) -> None:
        """Issue `number` に親の Issue（ほかのリポジトリのものも含む）があれば、`others` も同じ親の子にする。"""
        parent = self._parent_of(number)
        if parent is None:
            return
        subs = f"/repos/{issue_repo(parent)}/issues/{parent['number']}/sub_issues"
        for n in others:
            now = self._parent_of(n)
            if now is None or now["html_url"] != parent["html_url"]:
                self.hub.rest("POST", subs, {"sub_issue_id": self.issue_id(n), "replace_parent": True})

    def _parent_of(self, number: int) -> Optional[dict[str, Any]]:
        """Issue の親の REST の行。親が無ければ None。"""
        found: Optional[dict[str, Any]] = issues_gh.get_or_none(self.hub, self._path(number, "/parent"))
        return found

    # --- `ndf supervisor` の一覧 ---

    def open_rows(self) -> list[dict[str, Any]]:
        """開いている Issue と PR の一覧（REST の行）。"""
        return self.hub.pages(f"/repos/{self.hub.repo}/issues", {"state": "open", "per_page": 100})

    def changed_rows(self, since: str) -> list[dict[str, Any]]:
        """`since` の後に変わった Issue と PR（閉じたものも含む）。"""
        return self.hub.pages(f"/repos/{self.hub.repo}/issues", {"state": "all", "since": since, "per_page": 100})

    @property
    def target_filter(self) -> None:
        """対象の Issue の抽出条件。Issue はリポジトリに紐づくので無い（#7178）。"""
        return None

    def left_target(self, numbers: Collection[int], since: str) -> set[int]:
        """抽出条件が無いので、対象から外れる Issue は無い。"""
        return set()

    def outside_target(self, number: int) -> bool:
        """抽出条件が無いので、対象の外の Issue は無い。"""
        return False

    def waiting_rows(self) -> list[dict[str, Any]]:
        """ラベル `ndf: waiting` の付いた、開いている Issue と PR の一覧（REST の行。#6154）。"""
        query = {"state": "open", "labels": start_conditions.LABEL, "per_page": 100}
        return self.hub.pages(f"/repos/{self.hub.repo}/issues", query)

    def labeled_rows(self, name: str) -> list[dict[str, Any]]:
        """ラベル `name` の付いた Issue（開いたものも閉じたものも。PR を除く REST の行）。"""
        rows = self.hub.pages(f"/repos/{self.hub.repo}/issues", {"state": "all", "labels": name})
        return [r for r in rows if "pull_request" not in r]

    def rows_of(self, numbers: Sequence[int]) -> dict[int, dict[str, Any]]:
        """番号 → Issue の番号・状態・閉じた理由・本文・ラベル・マイルストーン（REST の行と同じキー）。読めない番号は入らない。"""
        fields = "number state stateReason body labels(first: 50) { nodes { name } } milestone { title }"
        nodes = self.hub.nodes(numbers, "issue", fields) if numbers else {}
        return {
            n: {
                "number": n,
                **_state_fields(found),
                "body": found["body"],
                "labels": found["labels"]["nodes"],
                "milestone": found["milestone"],
            }
            for n, found in nodes.items()
            if found
        }

    def search(self, query: str) -> list[dict[str, Any]]:
        """GitHub の Issue と PR の検索 `query` に合うもの（先頭の 100 件）。"""
        return list(self.hub.rest("GET", "/search/issues", params={"q": query, "per_page": 100})["items"])

    def blocking_rows(self, number: int) -> list[dict[str, Any]]:
        """Issue `number` を blocked by に持つ Issue（ほかのリポジトリのものも含む。REST の行）。"""
        return self.hub.pages(self._path(number, "/dependencies/blocking"), {"per_page": 100})

    def condition_states(self, refs: Sequence[Ref], queries: Sequence[str]) -> tuple[dict[Ref, bool], dict[str, int]]:
        """名指しした Issue が閉じたかと、検索の件数を 1 回の GraphQL で読む。"""
        query, variables = condition_query(refs, queries, self.hub.repo)
        return condition_answer(self.hub.graphql(query, variables), refs, queries)

    def hold_states(self, refs: Sequence[tuple[str, int]]) -> dict[tuple[str, int], dict[str, bool]]:
        """人の要望で待つ相手（別のリポジトリも可）が、閉じているか・始まっているか（1 回の GraphQL。#6628）。"""
        query, variables = hold_query(refs)
        return hold_answer(self.hub.graphql(query, variables), refs, lock.LABEL)

    def issue_facts(self, numbers: Sequence[int]) -> list[dict[str, Any]]:
        """Issue ごとの題と、開いた blocked by の相手（リポジトリと番号）。読めない番号は入らない。"""
        got = self.hub.aliased({str(n): facts_selection(n) for n in numbers})
        return [issue_fact(int(n), found) for n, found in got.items() if found is not None]

    def updated_at(self, number: int) -> str:
        """Issue が最後に変わった時刻（UTC の ISO 8601）。"""
        return str(self._raw(number)["updated_at"])

    def trust_source(self) -> Optional[github.GitHub]:
        """作成者と書き込み権限を確かめる GitHub。"""
        return self.hub

    def my_id(self) -> Optional[int]:
        """Issue の担当者と照らす本人（token の利用者）の ID。読めないか、担当者になれないボットなら None（#7113）。"""
        return issues_gh.my_id(self.hub)

    def my_login(self) -> str:
        """`my_id` の利用者のログイン名（証跡に、承認した人の名前として書く。#7643）。"""
        return self.hub.viewer().login

    def assignees(self, number: int) -> list[dict[str, Any]]:
        """Issue の担当者（`id`・`login`）。いなければ空（#7115）。"""
        return github_create.assigned(self._raw(number))

    def assign_me(self, number: int) -> None:
        """Issue に本人を担当者として足す。付けられなければ理由を標準エラーへ出す（#7115）。"""
        github_create.assign_me(self.hub, number)

    def set_milestone(self, number: int, name: str) -> None:
        """Issue に題 `name` のマイルストーンを付ける。"""
        issues_gh.set_milestone(self.hub, number, issues_gh.milestones(self.hub)[name])

    def add_label(self, number: int, name: str) -> None:
        """Issue にラベル `name` を足す。"""
        issues_gh.add_labels(self.hub, number, [name])
