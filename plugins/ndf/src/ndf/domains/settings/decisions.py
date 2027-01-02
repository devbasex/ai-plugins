"""`ndf settings decisions`: 設定のキーごとに、だれがなぜ決めたかと、まだ決めていない数を返す（#7718）。何も書かない。

リポジトリの設定の決定は `.ndf/upgrades.json` の `decisions` に、PC と個人の設定の決定はユーザー・所有PC の設定の保存先の `decisions.json` に
あり、別々に数える。状態を分けるのは `ndf.core.setting_decisions`、記録するのは `ndf.domains.settings.decide`、食い違い・値の誤り・古いキーなどを
見つけるのは `ndf.domains.settings.findings`（#7911）である。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.git import Git, GitError
from ndf.adapters.git_untracked import indexed_files, untracked_files
from ndf.contracts import result
from ndf.core import setting_decisions as core
from ndf.core import setting_questions, settings, upgrades
from ndf.core.approval_route import PHASE
from ndf.core.setting_digest import definition_digest
from ndf.domains.settings import scopes
from ndf.domains.settings.survey import UNDECIDED, Finding, path_premises

SCHEMA = contracts.schema_path("settings-upgrades")
# PC と個人の設定の決定のファイル（ユーザー・所有PC の設定の保存先の中）
PERSONAL_FILE = "decisions.json"
PERSONAL_VERSION = 1
# 決定の行から、一覧に載せる欄
SHOWN = ("by", "reason", "at", scopes.NDF_VERSION, core.EXISTING, "answer")
# 下位のコマンドの名前（この部品と同じ）
NAME = __name__.rpartition(".")[2]


def now_of(opened: settings.Settings, found: settings.Definition) -> core.Now:
    """キー `found` の、決定を残す所で効いている値。ほかの所（個人の上書きなど）の値は混ぜない。"""
    where = [s for s in core.SCOPES_OF[core.record_home(found)] if s in found.rules.scopes]
    rows = [one for one in opened.written(found) if one.scope in where]
    digest = definition_digest(found)
    if not rows:
        source = found.rules.default_from
        by_machine = source is not None and source.startswith(f"{settings.MACHINE}#")
        return core.Now(core.Value(False, None if by_machine else settings.default_of(found)), digest, False)
    broken = any(core.value_errors(one.value, found) for one in rows)
    value = rows[-1].value if broken or len(rows) == 1 else settings.settle(found, rows).value
    return core.Now(core.Value(True, value), digest, broken)


def personal_path(env: Mapping[str, str]) -> Path:
    return settings.scope_dir(env) / PERSONAL_FILE


def read_personal(env: Mapping[str, str]) -> dict[str, Any]:
    """PC と個人の設定の決定の全体。ファイルが無ければ空の記録。"""
    path = personal_path(env)
    if not path.is_file():
        return {"version": PERSONAL_VERSION, settings.PC: {}, settings.LOCAL: {}}
    data = upgrades.parsed_settings(PERSONAL_FILE, path.read_text(encoding="utf-8"))
    _refuse_broken(data, "#/$defs/PersonalRecord", str(path))
    return data


def _refuse_broken(data: Any, shape: str, where: str) -> None:
    errors = contracts.schema_errors(data, SCHEMA + shape)
    if errors:
        raise upgrades.UpgradeError(f"{where} を読めない: {'; '.join(errors)}")


def files_in(top: Path, deadline: Optional[float] = None) -> Optional[list[str]]:
    """作業場所のファイル（無視の対象を除き、まだコミットしていないものも含む）。読めなければ None。"""
    git = Git(top, deadline=deadline)
    try:
        return [*indexed_files(git), *untracked_files(git)]
    except GitError:  # noqa: NDF401 外部コマンド: 読めなければ、当たるファイルが無いとは言わない（調べが None を「分からない」と扱う）
        return None


class Survey:
    """1 つの作業場所から見た、設定のキーごとの状態。リポジトリの設定は、マージ前の PR でも決められるよう、作業場所のファイルから読む。

    `facts` は、リポジトリの事実の、前提の名前 → 今の値。集めるのに GitHub を読むので、`findings.read_repo_facts` が読むまで空で、
    その間は事実の前提が変わったとみなさない。"""

    def __init__(self, root: Path, facts: Optional[Mapping[str, Any]] = None) -> None:
        self.facts: Mapping[str, Any] = {} if facts is None else facts
        opened = scopes.opened_at(root)
        if opened.top is None or opened.main is None:
            raise settings.SettingsError("git のリポジトリの外なので、設定の決定を読む所が無い")
        self.top, self.main, self.env = opened.top, opened.main, opened.env
        self.opened = {settings.REPO: settings.Settings(self.top, self.top, self.env)}
        self.opened |= {settings.PC: opened, settings.LOCAL: opened}
        self.record = upgrades.whole_record(upgrades.folder_repo(self.top))
        _refuse_broken(self.record.written(), "#/$defs/Record", f"{settings.SETTINGS_DIR}/{upgrades.RECORD}")
        personal = read_personal(self.env)
        mine = personal[settings.LOCAL]
        self._rows = {settings.REPO: self.record.decisions, settings.PC: personal[settings.PC]}
        self._rows[settings.LOCAL] = mine[str(self.main)] if str(self.main) in mine else {}

    def now(self, found: settings.Definition) -> core.Now:
        return now_of(self.opened[core.record_home(found)], found)

    def row(self, found: settings.Definition) -> Optional[dict[str, Any]]:
        return self._rows[core.record_home(found)].get(found.key)

    def premises(self, names: Mapping[str, Any]) -> dict[str, Any]:
        """前提 `names` のうち、今の値を読めたもの。"""
        known = settings.definitions()
        keys = {name: name.removeprefix(core.SETTING_PREMISE) for name in names if name.startswith(core.SETTING_PREMISE)}
        return {name: self.now(known[key]).value.value for name, key in keys.items() if key in known}

    @cached_property
    def _tracked(self) -> Optional[list[str]]:
        return files_in(self.top)

    def path_premises(self, names: Collection[str]) -> dict[str, str]:
        """前提 `names` のうちパスのものの、今の値。無ければ、ファイルの一覧を読まない。"""
        return path_premises(names, self._tracked) if any(name.startswith(core.FILES_PREMISE) for name in names) else {}

    def judged(self, found: settings.Definition) -> core.Judged:
        row = self.row(found)
        names = {} if row is None else row[core.PREMISES]
        premises = {**self.facts, **self.premises(names), **self.path_premises(names)}
        return core.state_of_key(found, self.now(found), row, premises, None if row is not None else self.elsewhere(found))

    def judged_in(self, of_repo: bool) -> list[core.Judged]:
        """リポジトリの設定（`of_repo` が偽なら PC と個人の設定）の、全部のキーの状態。"""
        return [self.judged(d) for d in settings.definitions().values() if (core.record_home(d) == settings.REPO) == of_repo]

    def elsewhere(self, found: settings.Definition) -> Optional[dict[str, Any]]:
        """決定の記録の外に残る決定。決めた者と日付は、その行を最後に変えたコミットから引く。"""
        rows = self.record.items
        declined = (i.id for i in upgrades.all_items() if found.key in i.keys and i.id in rows and rows[i.id]["state"] == upgrades.DECLINED)
        item = next(declined, None)
        if item is not None:
            at = _last_commit(Git(self.top), upgrades.RECORD, rf"^ *{re.escape(json.dumps(item, ensure_ascii=False))}: {{", "/^ *}/")
            name = at["name"] if at else "（まだコミットしていない）"
            row = {
                "by": {"kind": core.HUMAN, "name": name},
                "reason": rows[item]["reason"],
                scopes.NDF_VERSION: rows[item][scopes.NDF_VERSION],
            }
            return row | ({"at": at["at"]} if at else {})
        return self._auto_phase(found) if found.key == PHASE else None

    def _auto_phase(self, found: settings.Definition) -> Optional[dict[str, Any]]:
        """段階の自動設定（#7714）が書いた値なら、そのコミットの本文を根拠にした決定。"""
        git = Git(self.top)
        at = _last_commit(git, found.file, r'^ *"phase" *:', "+1") if self.now(found).value.set else None
        if at is None:
            return None
        body = git.run("log", "-1", "--format=%b", at["commit"]).strip()
        if core.PHASE_SETUP_TRAILER not in body.splitlines():
            return None
        return {"by": {"kind": core.AI, "name": "NDF の段階の自動設定"}, "reason": body, "at": at["at"]}


def _last_commit(git: Git, name: str, start: str, end: str) -> Optional[dict[str, str]]:
    """`.ndf/` のファイル `name` の、正規表現 `start` の行から `end` までを最後に変えたコミットと、その名前と時刻。コミットしていない行なら None。"""
    done = git.attempt("blame", "--porcelain", "-L", f"/{start}/,{end}", "--", f"{settings.SETTINGS_DIR}/{name}")
    if done.returncode != 0:  # まだコミットしていないファイル
        return None
    found = re.findall(r"^([0-9a-f]{40,}) \d+ \d+ \d+\nauthor (.*)\n(?:.*\n)*?author-time (\d+)$", done.stdout, re.MULTILINE)
    commit, author, seconds = max(found, key=lambda row: int(row[2]))
    if not commit.strip("0"):
        return None
    return {"commit": commit, "name": author, "at": datetime.fromtimestamp(int(seconds), UTC).isoformat(timespec="seconds")}


# 設定の調べ: キーごとの状態と、リポジトリの設定か（偽なら PC と個人の設定）から、キー → 見つけたことを返す
Look = Callable[[Survey, bool], Mapping[str, Sequence[Finding]]]


def decision_item(one: core.Judged) -> dict[str, Any]:
    """結果 JSON の 1 件。`question` は、キーが属する設定の質問の ID。"""
    item = {
        "kind": "setting-decision",
        "key": one.key,
        "state": one.state,
        "decider": one.decider,
        "set": one.now.set,
        "value": one.now.value,
    }
    if one.state != core.NOT_NEEDED:
        (item["question"],) = setting_questions.owning_questions(one.key, setting_questions.question_table().values())
    shown = {} if one.row is None else {k: one.row[k] for k in SHOWN if k in one.row}
    return {**item, **shown, **({"review": list(one.review)} if one.review else {})}


def _finding_rows(found: Sequence[Finding]) -> list[dict[str, Any]]:
    """結果 JSON の `findings`。決定の記録が無いことは `state` が示すので、重ねて載せない。"""
    return [
        {
            "kind": one.kind,
            "text": one.text,
            "evidence": [trace._asdict() for trace in one.evidence],
            **({"facts": dict(one.facts)} if one.facts else {}),
        }
        for one in found
        if one.kind != UNDECIDED
    ]


def _with_findings(item: dict[str, Any], rows: Mapping[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return {**item, "findings": rows[item["key"]]} if item["key"] in rows else item


def _unknown_rows(rows: Mapping[str, list[dict[str, Any]]], name: Optional[str]) -> list[dict[str, Any]]:
    """`rows` のうち、定義に無い名前の行（名前の順）。`name` があれば、その下の名前だけ。"""
    unknown = sorted(key for key in rows.keys() - settings.definitions().keys() if name is None or key.startswith(f"{name}."))
    return [{"kind": "setting-finding", "key": key, "findings": rows[key]} for key in unknown]


def decision_list(root: Path, scope: str, state: Optional[str], look: Look, name: Optional[str] = None) -> dict[str, Any]:
    """`scope`（リポジトリか PC。PC は個人設定を含む）のキーの一覧と数。数は `state` と `name`（キーの名前か区分）で絞る前のもの。

    `look` が見つけたことは、そのキーの行に載せる。定義に無い名前（旧いキー・知らないキーなど）は状態を持たないので、`state` で絞らない
    ときだけ、別の種類の行にして後ろへ足す。`name` があれば、その下の名前だけを足す。"""
    try:
        wanted = settings.definitions() if name is None else {one.key for one in settings.definitions_of(name)}
        survey = Survey(root)
        of_repo = scope == settings.REPO
        looked = {key: rows for key, seen in look(survey, of_repo).items() if (rows := _finding_rows(seen))}
        found = survey.judged_in(of_repo)  # `look` が読んだ事実で、前提の変化も見る
    except (upgrades.UpgradeError, settings.SettingsError) as exc:
        return result.stopped(scopes.TOOL, "invalid", str(exc))
    metrics = core.state_counts(found)
    setup = {"setup": survey.record.setup["choice"]} if of_repo and survey.record.setup is not None else {}
    summary = (
        f"{'リポジトリ' if of_repo else 'PC と個人'}の設定のキーは {metrics['total']} 個: 決めた {metrics[core.DECIDED]}・"
        f"まだ決めていない {metrics[core.UNDECIDED]}・決めなくてよい {metrics[core.NOT_NEEDED]}"
    )
    items = [_with_findings(decision_item(one), looked) for one in found if one.key in wanted and state in (None, one.state)]
    if state is None:
        items += _unknown_rows(looked, name)
    if name is not None:
        summary += f"。{name} に当たる行は {len(items)} 個"
    return result.result(scopes.TOOL, result.OK, summary, items, {**scopes.stamp(), **metrics, **setup})
