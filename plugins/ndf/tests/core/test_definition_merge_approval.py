"""定義を変えるマージかの判定（#5037 の受け入れ条件 7・8）。

`production_merge.pr_touches`・`production_of` と、`release_config.definition_merge` の分岐の表を、偽の GitHub で確かめる。"""

from __future__ import annotations

import json
from typing import Any, Optional

import pytest

from ndf.adapters.github import FileAt, GitHubError
from ndf.core import production_merge, release_config
from ndf.core.release_config import ConfigPair, DefinitionFacts, DefinitionId, PullState, StartFacts

HEAD = "a" * 40
FORK = "f" * 40
TRIAL = "7" * 40


def _project(start: Optional[str] = None, production: Optional[str] = None) -> str:
    branches: dict[str, str] = {}
    if start is not None:
        branches["base"] = start
    if production is not None:
        branches["production"] = production
    return json.dumps({"branch_strategy": {"branches": branches}})


class _Hub:
    """`rest`（compare）と `aliased` だけを持つ偽物。呼び出しを数える。"""

    repo = "o/r"

    def __init__(
        self, fork_env: Optional[str] = None, fork_project: Optional[str] = None, branches: Optional[dict[str, Any]] = None
    ) -> None:
        self.fork_env, self.fork_project = fork_env, fork_project
        self.branches = branches or {}
        self.calls: list[tuple[str, str]] = []

    def merge_base(self, base: str, head: str) -> str:
        self.calls.append(("GET", f"{base}...{head}"))
        return FORK

    def aliased(self, selections: dict[str, str]) -> dict[str, Any]:
        self.calls.append(("aliased", ",".join(selections)))
        out: dict[str, Any] = {}
        for key, sel in selections.items():
            if key == "fork":
                node: dict[str, Any] = {"oid": FORK, "file": None if self.fork_env is None else {"oid": self.fork_env}}
                if self.fork_project is not None:
                    node["project"] = {"oid": "p", "object": {"text": self.fork_project}}
                out[key] = node
            else:
                name = next((b for b in self.branches if f"refs/heads/{b}" in sel), None)
                found = self.branches.get(name) if name else None
                out[key] = (
                    None if name is None else {"target": {"oid": "t", "file": {"oid": found, "object": {"text": "{}"}} if found else None}}
                )
        return out


def _pair(
    base: str = "develop",
    *,
    base_env: Optional[str] = None,
    head_env: Optional[str] = None,
    default: str = "main",
    project: Optional[str] = None,
    head_project: Optional[str] = None,
    default_env: Optional[str] = None,
    trial_env: Optional[str] = "T",
    trial_commit: Optional[str] = TRIAL,
    base_project: Optional[str] = None,
) -> ConfigPair:
    start = StartFacts(default, "9" * 40, project, default_env, "{}" if default_env else None)
    facts = DefinitionFacts(start, base_env, head_env, trial_commit, trial_env, base_project if base_project is not None else project)
    state = PullState(7, base, "feature", HEAD, False, False, None, None)
    base_file = FileAt("o/r", base_project if base_project is not None else project, "b")
    head_file = FileAt("o/r", head_project if head_project is not None else (base_project if base_project is not None else project), "h")
    return ConfigPair(base_file, head_file, state, default, False, False, (), facts)


# --- production_merge の部品 ---


@pytest.mark.parametrize(
    ("tip", "head", "fork", "want", "forked"),
    [("a", "a", "x", False, False), ("a", "b", "b", False, True), ("a", "b", "c", True, True), (None, None, "x", False, False)],
)
def test_pr_touches_follows_the_three_ordered_rules(tip: Any, head: Any, fork: Any, want: bool, forked: bool) -> None:
    calls: list[int] = []
    assert production_merge.pr_touches(tip, head, lambda: calls.append(1) or fork) is want
    assert bool(calls) is forked


@pytest.mark.parametrize(
    ("text", "want"),
    [
        (None, None),
        ("{", None),
        ("{}", None),
        (_project(production="release"), "release"),
        (_project(production=""), None),
        ('{"branch_strategy": 3}', None),
    ],
)
def test_production_of(text: Optional[str], want: Optional[str]) -> None:
    assert production_merge.production_of(text) == want


# --- definition_merge: 分岐の表 ---


def test_equal_values_make_no_request_and_do_not_touch() -> None:
    hub = _Hub()
    got = release_config.definition_merge(hub, _pair("main", base_env="E", head_env="E", trial_env="E"))  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (False, False)
    assert hub.calls == []


@pytest.mark.parametrize("base", ["main", "develop", "sprint/x"])
def test_equal_values_make_no_request_when_the_start_is_not_the_default_branch(base: str) -> None:
    """起点が既定ブランチとも、マージ先とも違っても、定義を変えない PR では起点の先頭を読まない。"""
    hub = _Hub()
    pair = _pair(base, project=_project(start="develop"), base_env="E", head_env="E", default_env="E")
    got = release_config.definition_merge(hub, pair)  # type: ignore[arg-type]
    assert (got.changes, got.touches, got.ident) == (False, False, None)
    assert hub.calls == []


def test_production_pr_switching_the_start_to_the_target_reuses_the_loaded_definition() -> None:
    """本番宛ての PR で、起点の切り替え先がマージ先自身なら、初めの照会で読んだマージ先の定義を使う。"""
    old = _project(start="develop", production="release")
    new = _project(start="release", production="release")
    pair = _pair("release", project=old, base_env="E", head_env="E", default_env="E", head_project=new)
    hub = _Hub(fork_project=old, branches={"develop": "START"})
    got = release_config.definition_merge(hub, pair)  # type: ignore[arg-type]
    assert got.changes is True and got.ident == DefinitionId("release", "T", "develop", "START")
    assert [c[0] for c in hub.calls] == ["GET", "aliased", "aliased"]  # 分岐点の 2 回と、今の起点の 1 回


def test_adding_a_definition_on_the_start_branch_changes() -> None:
    hub = _Hub(fork_env=None)
    got = release_config.definition_merge(hub, _pair("main", base_env=None, head_env="E"))  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (True, True)
    assert [c[0] for c in hub.calls] == ["GET", "aliased"]


def test_changing_and_deleting_a_definition_change() -> None:
    assert release_config.definition_merge(_Hub(fork_env="O"), _pair("main", base_env="O", head_env="N")).changes  # type: ignore[arg-type]
    assert release_config.definition_merge(_Hub(fork_env="O"), _pair("main", base_env="O", head_env=None)).changes  # type: ignore[arg-type]


def test_stale_head_does_not_change() -> None:
    got = release_config.definition_merge(_Hub(fork_env="OLD"), _pair("main", base_env="NEW", head_env="OLD"))  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (False, False)


def test_sprint_branch_touches_only() -> None:
    got = release_config.definition_merge(_Hub(fork_env=None), _pair("sprint/x", base_env=None, head_env="E"))  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (False, True)


def test_production_pr_carrying_the_start_definition_does_not_change() -> None:
    project = _project(start="main", production="release")
    pair = _pair("release", project=project, base_env="OLD", head_env="NEW", default_env="NEW")
    got = release_config.definition_merge(_Hub(fork_env="OLD"), pair)  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (False, False)


def test_production_pr_with_a_definition_the_start_lacks_changes() -> None:
    project = _project(start="main", production="release")
    pair = _pair("release", project=project, base_env="OLD", head_env="NEW", default_env="START")
    got = release_config.definition_merge(_Hub(fork_env="OLD"), pair)  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (True, True)


def test_production_pr_with_an_unchanged_production_definition_does_not_change() -> None:
    project = _project(start="main", production="release")
    pair = _pair("release", project=project, base_env="E", head_env="E", default_env="START")
    got = release_config.definition_merge(_Hub(), pair)  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (False, False)


def test_production_pr_switching_the_start_to_a_different_definition_changes() -> None:
    project = _project(start="main", production="release")
    pair = _pair(
        "release",
        project=project,
        base_env="E",
        head_env="E",
        default_env="START",
        head_project=_project(start="other", production="release"),
    )
    hub = _Hub(fork_project=project, branches={"other": "OTHER"})
    got = release_config.definition_merge(hub, pair)  # type: ignore[arg-type]
    assert got.changes is True


def test_start_switch_to_the_default_branch_widening_the_definition_changes() -> None:
    old = _project(start="develop")
    pair = _pair(
        "main", project=old, base_env="E", head_env="E2", default_env="E", head_project=_project(), base_project=old, trial_env="E2"
    )
    hub = _Hub(fork_env="E", fork_project=old, branches={"develop": "E"})
    got = release_config.definition_merge(hub, pair)  # type: ignore[arg-type]
    assert (got.changes, got.touches, got.start_moves) == (True, True, True)


def test_start_switch_between_branches_with_the_same_absent_definition_does_not_change() -> None:
    old = _project(start="develop")
    pair = _pair(
        "main", project=old, base_env=None, head_env=None, default_env=None, head_project=_project(start="release"), base_project=old
    )
    hub = _Hub(fork_project=old, branches={"develop": None, "release": None})
    got = release_config.definition_merge(hub, pair)  # type: ignore[arg-type]
    assert (got.changes, got.start_moves) == (False, True)
    assert [c[0] for c in hub.calls] == ["GET", "aliased", "aliased", "aliased"]  # 識別子のための要求は足さない


def test_trunk_looks_at_both_rules() -> None:
    old = _project(start="main")
    pair = _pair("main", project=old, base_env=None, head_env="E")
    got = release_config.definition_merge(_Hub(fork_env=None, fork_project=old), pair)  # type: ignore[arg-type]
    assert got.changes is True


# --- 読めないときは真 ---


def test_unreadable_branch_or_compare_counts_as_changing() -> None:
    class Broken(_Hub):
        def merge_base(self, *args: Any, **kwargs: Any) -> Any:
            raise GitHubError("x")

    got = release_config.definition_merge(Broken(), _pair("main", base_env=None, head_env="E"))  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (True, True)
    assert got.reasons


def test_missing_start_branch_counts_as_changing() -> None:
    project = _project(start="develop")
    pair = _pair("main", project=project, base_env="E", head_env="E", head_project=_project(start="gone"), base_project=project)
    got = release_config.definition_merge(_Hub(fork_project=project), pair)  # type: ignore[arg-type]
    assert got.changes is True


def test_unreadable_settings_count_as_changing() -> None:
    got = release_config.definition_merge(_Hub(), _pair("main", project="{", base_env="E", head_env="E"))  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (True, True)
    pair = _pair("main")._replace(definition=None)
    assert release_config.definition_merge(_Hub(), pair).changes is True  # type: ignore[arg-type]


@pytest.mark.parametrize("trial_project", [_project(start="gone"), "{"])
def test_unreadable_start_of_the_merged_result_counts_as_changing(trial_project: str) -> None:
    """起点の切り替えの前後の定義が同じでも、マージした結果の起点を読めなければ、定義を変えるマージとして扱う。"""
    old = _project(start="develop")
    pair = _pair("main", project=old, head_project=_project(start="release"))
    pair = pair._replace(definition=pair.definition._replace(trial_project=trial_project))  # type: ignore[union-attr]
    hub = _Hub(fork_project=old, branches={"develop": None, "release": None})
    got = release_config.definition_merge(hub, pair)  # type: ignore[arg-type]
    assert (got.changes, got.touches, got.ident, got.start_moves) == (True, True, None, True)
    assert got.reasons


# --- ident の 3 つの決め方 ---


def test_ident_uses_the_trial_merge_definition_when_base_and_head_touch_different_places() -> None:
    got = release_config.definition_merge(_Hub(fork_env="O"), _pair("main", base_env="B", head_env="H", trial_env="MERGED"))  # type: ignore[arg-type]
    assert got.ident == DefinitionId("main", "MERGED")
    assert got.ident is not None and got.ident.render() == "main@MERGED"


def test_ident_of_a_start_switch_holds_the_target_start_definition() -> None:
    old = _project(start="develop")
    pair = _pair(
        "main",
        project=old,
        base_env="E",
        head_env="E",
        default_env="E",
        base_project=old,
        head_project=_project(start="release"),
        trial_env="E",
    )
    pair = pair._replace(definition=pair.definition._replace(trial_project=_project(start="release")))  # type: ignore[union-attr]
    hub = _Hub(fork_project=old, branches={"develop": "E", "release": "R"})
    got = release_config.definition_merge(hub, pair)  # type: ignore[arg-type]
    assert got.ident == DefinitionId("main", "E", "release", "R")


def test_ident_is_the_trial_definition_when_the_start_switches_to_the_target_itself() -> None:
    old = _project(start="develop")
    new = _project()
    pair = _pair("main", project=old, base_env="E", head_env="E2", default_env="E", base_project=old, head_project=new, trial_env="E2")
    pair = pair._replace(definition=pair.definition._replace(trial_project=new))  # type: ignore[union-attr]
    got = release_config.definition_merge(_Hub(fork_env="E", fork_project=old, branches={"develop": "E"}), pair)  # type: ignore[arg-type]
    assert got.ident == DefinitionId("main", "E2")


def test_ident_on_production_holds_production_and_start() -> None:
    project = _project(start="main", production="release")
    pair = _pair("release", project=project, base_env="OLD", head_env="NEW", default_env="START")
    got = release_config.definition_merge(_Hub(fork_env="OLD"), pair)  # type: ignore[arg-type]
    assert got.ident == DefinitionId("release", "T", "main", "START")
    assert got.ident is not None and got.ident.render() == "release@T / main@START"


def test_ident_is_none_without_a_trial_merge_commit() -> None:
    got = release_config.definition_merge(_Hub(), _pair("main", base_env=None, head_env="E", trial_commit=None))  # type: ignore[arg-type]
    assert got.ident is None and got.changes is True


# --- 照会 ---


class _PairHub:
    repo = "o/r"

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers, self.asked = answers, []

    def branch_file_with(self, base: str, path: str, selections: dict[str, str], **_o: Any):
        self.asked.append(selections)
        return FileAt("o/r", "{}", "c1", "t"), {k: self.answers.get(k) for k in selections}, []


def _commit(env: Optional[str]) -> dict[str, Any]:
    return {"oid": "c" * 40, "file": None if env is None else {"oid": env}}


_START = {"name": "main", "target": {"oid": "9" * 40, "file": None, "project": None}}


def test_a_commit_without_the_definition_is_not_unread() -> None:
    facts = release_config.definition_facts_of({"base_env": _commit(None), "head_env": _commit(None), "trial": None, "start": _START})
    assert facts is not None and (facts.base_env, facts.head_env) == (None, None)


@pytest.mark.parametrize("unread", ["base_env", "head_env"])
@pytest.mark.parametrize("node", [None, {"oid": "c" * 40}, {"oid": "c" * 40, "file": {}}])
def test_an_unread_definition_requires_approval(unread: str, node: Any) -> None:
    """コミットかファイルの値を読めないときは、定義が無いとみなさず、承認の必要なマージとして扱う。"""
    answers = {"base_env": _commit(None), "head_env": _commit(None), "trial": None, "start": _START, unread: node}
    pair = _pair("main")._replace(definition=release_config.definition_facts_of(answers))
    got = release_config.definition_merge(_Hub(), pair)  # type: ignore[arg-type]
    assert (got.changes, got.touches) == (True, True)


def test_read_pair_loads_the_definition_selections_in_the_same_query() -> None:
    pull = {"number": 7, "state": "OPEN", "merged": False, "headRefOid": HEAD, "headRefName": "f", "baseRefName": "main", "body": "",
            "mergeStateStatus": "CLEAN", "author": {"login": "o"}, "authorAssociation": "OWNER", "mergeCommit": None, "title": "t",
            "isInMergeQueue": False, "isCrossRepository": False, "mergedAt": None, "mergeQueueEntry": None}  # fmt: skip
    hub = _PairHub(
        {
            "pull": pull,
            "base_env": _commit("B"),
            "head_env": _commit("H"),
            "trial": {"potentialMergeCommit": {"oid": TRIAL, "file": {"oid": "T"}, "project": {"oid": "p", "object": {"text": "{}"}}}},
            "start": {"name": "main", "target": {"oid": "9" * 40, "file": None, "project": None}},
        }
    )
    pair = release_config.read_pair(hub, 7, "main", HEAD)  # type: ignore[arg-type]
    assert set(hub.asked[0]) >= {"base_env", "head_env", "trial", "start"}
    facts = pair.definition
    assert facts is not None and facts.start is not None
    assert (facts.base_env, facts.head_env, facts.trial_commit, facts.trial_env, facts.trial_project) == ("B", "H", TRIAL, "T", "{}")


@pytest.mark.parametrize("options", [{"every_error": True}, {"extra": ["c" * 40]}])
def test_the_final_check_does_not_ask_for_the_definition(options: dict[str, Any]) -> None:
    """`NOT_FOUND` も失敗にする最終確認には定義の選択を載せない（定義の無いリポジトリで必ず失敗するため）。読んでいない定義は変えるとみなす。"""
    pull = {"number": 7, "state": "OPEN", "merged": False, "headRefOid": HEAD, "headRefName": "f", "baseRefName": "main", "body": "",
            "mergeStateStatus": "CLEAN", "author": {"login": "o"}, "authorAssociation": "OWNER", "mergeCommit": None, "title": "t",
            "isInMergeQueue": False, "isCrossRepository": False, "mergedAt": None, "mergeQueueEntry": None}  # fmt: skip
    hub = _PairHub({"pull": pull})
    pair = release_config.read_pair(hub, 7, "main", HEAD, **options)  # type: ignore[arg-type]
    assert not {"base_env", "head_env", "trial", "start"} & set(hub.asked[0])
    assert pair.definition is None
    assert release_config.definition_merge(_Hub(), pair).changes is True  # type: ignore[arg-type]


def test_read_definition_merge_reads_the_pair_then_decides() -> None:
    hub = _PairHub({})
    hub.answers = {"pull": {"number": 7, "state": "OPEN", "merged": False, "headRefOid": HEAD, "headRefName": "f", "baseRefName": "main",
                             "body": "", "mergeStateStatus": "CLEAN", "author": {"login": "o"}, "authorAssociation": "OWNER",
                             "mergeCommit": None, "title": "t", "isInMergeQueue": False, "isCrossRepository": False, "mergedAt": None,
                             "mergeQueueEntry": None}}  # fmt: skip
    got = release_config.read_definition_merge(hub, 7, "main", HEAD)  # type: ignore[arg-type]
    assert got.changes is True  # 既定ブランチの値を読めないので、定義を変えるマージとして扱う
