"""`ndf settings decide`: 設定の今の値を、決めた者・根拠・前提とともに記録する（#7718）。設定の値は書かない。
`ndf settings setup`: 「NDF の設定を行うか」への人の回答を記録する（#7910）。`decide` は作業場所の `.ndf/upgrades.json` に書き、
`setup` は既定のブランチの同じファイルへ直接入れる（`setup_record`。#7944）。

AI の会話の中では、人が決めるキー・人が決めた値・決めた者の分からない値の変更・書いてあるコマンドの変更を断る。リポジトリの設定が変わったかは、
ベースブランチから分かれた所のコミットと比べる。1 つでも断る理由があれば、何も書かない。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts, identity
from ndf.adapters import secret_lines
from ndf.adapters.git import Git, GitError
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import result
from ndf.core import branch_strategy, settings, start_point, upgrades
from ndf.core import setting_decisions as core
from ndf.domains.ask import setting_choice, window_kind
from ndf.domains.records import jsonl
from ndf.domains.settings import decisions, scopes, setup_record, write
from ndf.domains.settings.decisions import SCHEMA, Survey, decision_item, personal_path, read_personal
from ndf.domains.settings.default_branch import committed_repo
from ndf.domains.settings.upgrades import change_record, with_fresh

STOPS = (upgrades.UpgradeError, settings.SettingsError, contracts.ContractError, GitError, start_point.StartPointError)


class Asked(NamedTuple):
    """記録を頼まれた決定 1 つ。"""

    key: str
    reason: str
    premises: Sequence[str] = ()


def asked_decisions(path: Path) -> list[Asked]:
    """`--file` の JSON の決定。形が違うか、同じキーが 2 回あれば `Refused`。"""
    try:
        data = upgrades.parsed_settings(path.name, path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise write.Refused("invalid", f"{path} が読めない（{exc}）") from exc
    errors = contracts.schema_errors(data, f"{SCHEMA}#/$defs/Asked")
    if errors:
        raise write.Refused("invalid", f"{path} を読めない: {'; '.join(errors)}")
    rows = [Asked(**row) for row in data[decisions.NAME]]
    twice = contracts.duplicates(one.key for one in rows)
    if twice:
        raise write.Refused("invalid", f"同じキーを 2 回渡している: {'・'.join(twice)}")
    return rows


# --- 作業の前の値 ---


def _before_work(survey: Survey) -> Optional[upgrades.Repo]:
    """ベースブランチから分かれた所のコミットの、`.ndf/` の読み口。ベースブランチが決まっていないリポジトリなら None。"""
    git = Git(survey.top)
    remote = git.remote()
    strategy = "branch_strategy" in upgrades.folder_repo(survey.top).project()
    base = branch_strategy.load(survey.top).base if strategy else git.remote_default_branch(remote)
    if base is None:
        return None
    return committed_repo(git, git.merge_base("HEAD", start_point.resolve(git, base, remote)[1]))


def _prior(survey: Survey, before: Optional[upgrades.Repo], found: settings.Definition) -> core.Prior:
    """キー `found` の、作業の前の値と決定。"""
    row = survey.row(found)
    if before is None or core.record_home(found) != settings.REPO:
        return core.Prior(survey.now(found).value if row is None else core.value_in(row), row, committed=False)
    data = before.read(found.file)
    present, value = (False, None) if data is None else settings.own_value(data, found, found.pointer)
    decided = upgrades.whole_record(before).decisions
    return core.Prior(core.Value(True, value) if present else core.Value(False, None), decided.get(found.key), committed=True)


# --- 記録する ---


def _refuse_secret(reason: str, what: str) -> None:
    if secret_lines.contains_secret(reason):
        raise write.Refused("refused", f"{what} の根拠が秘密（token・API キー）の形に当たるので記録しない")


class _Recorder:
    """決定を確かめて行にする。"""

    def __init__(self, survey: Survey, by: Optional[str]) -> None:
        self.survey = survey
        self.ai = window_kind.ai_session(survey.env)
        self.by = {"kind": core.AI, "name": by or "AI"} if self.ai else {"kind": core.HUMAN, "name": write.writer_name(by)}
        self.before = _before_work(survey) if self.ai else None

    def row(self, asked: Asked) -> dict[str, Any]:
        """決定の行。記録できなければ `Refused`。"""
        found = settings.definition(asked.key)
        reason = asked.reason.strip()
        if not reason:
            raise write.Refused("invalid", f"{found.key} の根拠が空である")
        _refuse_secret(reason, found.key)
        if found.rules.no_decision is not None:
            raise write.Refused("refused", f"{found.key} は決めなくてよい（{found.rules.no_decision}）")
        if core.record_home(found) != settings.REPO and settings.in_container(self.survey.env):
            detail = f"{found.key} の決定は PC の中に残すので、コンテナの中では記録しない（作り直すと消えるため）。PC で打つ"
            raise write.Refused("refused", detail)
        now = self.survey.now(found)
        if now.value.set:
            write.check_value(now.value.value, found)
        existing = self.ai and self._existing(found, now.value)
        return {
            **{"set": now.value.set, "value": now.value.value, "by": self.by, "reason": reason},
            **({core.EXISTING: True} if existing else {}),
            **{"at": jsonl.now(), scopes.NDF_VERSION: identity.version_of(identity.ROOT), core.DEFINITION: now.definition},
            "premises": self._premises(found, asked.premises),
        }

    def _existing(self, found: settings.Definition, now: core.Value) -> bool:
        """AI が記録してよいかを確かめ、決めた者の分からない値を残す決定かを返す。"""
        prior = _prior(self.survey, self.before, found)
        why = core.ai_refusal(found, now, prior, (self.survey.row(found), prior.row, self.survey.elsewhere(found)))
        if why is not None:
            detail = f"{found.key} は、{why}。AI の会話の中からは記録しない。人が自分の端末で `ndf settings decide {found.key} --reason <理由>` を打つ"
            raise write.Refused("refused", detail)
        return core.is_existing(now, prior)

    def _premises(self, found: settings.Definition, names: Sequence[str]) -> dict[str, Any]:
        """前提の名前と今の値。知らない前提と、リポジトリの記録に PC の値を残す前提は断る。"""
        got = self.survey.premises(dict.fromkeys(names))
        unknown = [name for name in names if name not in got]
        if unknown:
            raise write.Refused(
                "invalid", f"{found.key} の知らない前提: {'・'.join(unknown)}。使えるのは {core.SETTING_PREMISE}<設定のキー>"
            )
        homes = {name: core.record_home(settings.definition(name.removeprefix(core.SETTING_PREMISE))) for name in names}
        personal = [name for name, home in homes.items() if home != settings.REPO]
        if personal and core.record_home(found) == settings.REPO:
            raise write.Refused("refused", f"{found.key} の前提 {'・'.join(personal)} は PC か個人の設定なので、リポジトリの記録に入れない")
        return got


def _put_shared(survey: Survey, rows: Mapping[str, Any]) -> None:
    """リポジトリの設定の決定を、リポジトリの記録へ足す。"""
    change_record(survey.top, survey.main, lambda before: before._replace(decisions=with_fresh(before.decisions, rows)))


def _put_personal(survey: Survey, home: str, rows: Mapping[str, Any]) -> None:
    """PC と個人の設定の決定を、その PC のファイルへ足す。"""
    path = personal_path(survey.env)
    with write.settings_lock(path, None):
        data = read_personal(survey.env)
        section = data[home] if home == settings.PC else data[home].setdefault(str(survey.main), {})
        section.update(rows)
        write.replace_file(path, write.settings_text(data))


def record_decisions(root: Path, asked: Sequence[Asked], by: Optional[str]) -> dict[str, Any]:
    """`asked` の全部を確かめてから、決定を残す所ごとに記録する。"""
    survey = Survey(root)
    recorder = _Recorder(survey, by)
    rows: dict[str, dict[str, Any]] = {}
    for one in asked:
        rows.setdefault(core.record_home(settings.definition(one.key)), {})[one.key] = recorder.row(one)
    for home, fresh in rows.items():
        if home == settings.REPO:
            _put_shared(survey, fresh)
        else:
            _put_personal(survey, home, fresh)
    after = Survey(root)
    items = [decision_item(after.judged(settings.definition(one.key))) for one in asked]
    return result.result(scopes.TOOL, result.OK, f"設定の決定を {len(items)} 個のキーで記録した", items, scopes.stamp())


def decide_keys(root: Path, key: Optional[str], reason: Optional[str], file: Optional[str], by: Optional[str]) -> dict[str, Any]:
    """引数の決定を記録する。断る理由があれば、何も書かずに止まる。"""
    try:
        if (key is None) == (file is None) or (key is None) != (reason is None):
            raise write.Refused("invalid", "<キー> と --reason の組か、--file のどちらか 1 つを渡す")
        asked = asked_decisions(Path(file)) if file is not None else [Asked(str(key), str(reason))]
        return record_decisions(root, asked, by)
    except (write.Refused, *STOPS) as exc:
        return write.refused_result(exc)


# --- 「NDF の設定を行うか」 ---


def record_setup(
    root: Path, answer: str, reason: Optional[str], choice: Optional[str], hub_of: setup_record.HubOf = setup_record.github_of
) -> dict[str, Any]:
    """「NDF の設定を行うか」への回答 `answer` を、理由と、まだ決めていない数とともに記録する。人の端末か、質問 `choice` での人の選択が
    あるときだけ受ける。断る理由があれば、何も書かずに止まる。

    人の選択は、記録を入れた後に使用済みにする。push に失敗しても、人に聞き直さずに同じ選択でやり直せる。"""
    try:
        survey = Survey(root)
        name, said, spend = _setup_answer(survey, answer, choice)
        why = next((one.strip() for one in (said, reason) if one is not None and one.strip()), None)
        if why is not None:
            _refuse_secret(why, "「NDF の設定を行うか」")
        undecided = core.state_counts(survey.judged_in(True))[core.UNDECIDED]
        row = {
            **{"choice": answer, "by": {"kind": core.HUMAN, "name": name}, "undecided": undecided},
            **({"reason": why} if why is not None else {}),
            **{"at": jsonl.now(), scopes.NDF_VERSION: identity.version_of(identity.ROOT)},
        }
        text = setting_choice.setup_text(answer)
        where = setup_record.put_setup(survey.top, survey.main, row, text, hub_of)
        spend()
    except setting_choice.Refused as exc:
        return write.refused_result(write.Refused("refused", str(exc)))
    except (write.Refused, GitHubError, *STOPS) as exc:
        return write.refused_result(exc)
    summary = f"{text}。まだ決めていない設定は {undecided} 個。{where}"
    return result.result(scopes.TOOL, result.OK, summary, [], {**scopes.stamp(), "setup": answer, core.UNDECIDED: undecided})


def _setup_answer(survey: Survey, answer: str, choice: Optional[str]) -> tuple[str, Optional[str], Callable[[], None]]:
    """回答した人の名前・回答に添えた文・人の選択を使用済みにする処理。"""
    if choice is not None:
        picked = setting_choice.claim_setup(survey.main, answer, choice)
        said = picked.question["answer"]
        return said["by"] or write.writer_name(None), said["note"], picked.spend
    if window_kind.ai_session(survey.env):
        raise write.Refused(
            "refused",
            "「NDF の設定を行うか」は人が決める。AI の会話の中からは、人の選択なしに記録しない。人が自分の端末で "
            f"`ndf settings setup {answer} --reason <理由>` を打つか、質問で人が選んだ後に "
            f"`{setting_choice.CHOICE_OPTION} <質問の ID>` を付けて打つ",
        )
    return write.writer_name(None), None, lambda: None
