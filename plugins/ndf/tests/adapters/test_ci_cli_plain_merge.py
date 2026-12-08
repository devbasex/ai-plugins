"""承認の後の `direct` と保護のある `strict` のマージ（#4990 の Task 7）を、`ndf ci merge` から通す。

偽物は `merge_hub.ReleaseHub`（承認に結び付いた通常のマージは本物の `GitHub.merge` と保護つきの送信を通る）。"""

from __future__ import annotations

import getpass

import pytest

from ndf import ci_cli, ci_queue_merged
from ndf.adapters import github_queue, github_rules
from ndf.adapters.github import GitHubError
from ndf.adapters.github_pulls import PUBLIC
from ndf.contracts import causes, exit_codes, result
from ndf.core import merge_approval

import merge_hub

from .test_ci_cli_target import _bound, _bound_hub, _marks, _merge_cmd, _run, _section

SEND, CHECK, HELD = merge_approval.PLAIN_SEND_MARK, merge_approval.PLAIN_CHECK_MARK, merge_approval.PLAIN_HELD_MARK
GATE_EXIT = exit_codes.first_code(result.GATE)
AUDIT = ("base_drift", "config_drift", "approval_revoked")
RULESET = {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "pytest"}]}}
STRICT_UP_TO_DATE = {
    "type": "required_status_checks",
    "parameters": {**RULESET["parameters"], "strict_required_status_checks_policy": True},
}


def _classic(strict: bool = False) -> dict:
    """必須チェック `pytest` を持ち、必要な承認の無い従来のブランチ保護。"""
    return {
        "requiresStatusChecks": True,
        "requiresStrictStatusChecks": strict,
        "requiredStatusChecks": [{"context": "pytest", "app": None}],
    }


def _approved(monkeypatch, method: str = "direct", commit: str = "squash", **hub_args):  # type: ignore[no-untyped-def]
    """承認を済ませた偽の GitHub と、承認が返すマージのコマンド。保護は `hub_args` が持たなければ、従来の保護。"""
    section = _section(method=method, commit=commit)
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    for key, value in {"classic": _classic(method == "strict"), **hub_args}.items():
        setattr(hub, key, value)
    monkeypatch.setattr(github_queue, "pause", lambda _s: None)
    return hub, _merge_cmd(*bound, method=commit), section


def _checks(hub) -> list[str]:  # type: ignore[no-untyped-def]
    return _marks(hub, CHECK)


def _binding(cmd: list[str]) -> ci_queue_merged.PlainBinding:
    """マージのコマンドの引数から組んだ承認の値。"""
    value = {cmd[i]: cmd[i + 1] for i in range(len(cmd)) if cmd[i].startswith("--") and i + 1 < len(cmd)}
    return ci_queue_merged.PlainBinding(
        int(value["--approval"]), int(value["--presentation"]), value["--approved-config"], value["--method"], "main", merge_hub.HEAD
    )


def _other_check(hub, cmd: list[str], outputs: dict, attributed: bool = False) -> None:  # type: ignore[no-untyped-def]
    """別の実行が書いた突き合わせの記録を足す。承認の値は、マージのコマンドの引数から組む。"""
    b = _binding(cmd)
    body = ci_queue_merged.render_check(b, merge_hub.MERGE_SHA, ci_queue_merged.PlainFound(outputs, [], ()), None, attributed)
    hub.rest("POST", "/repos/o/r/issues/7/comments", {"body": body})


def _reject(hub, section: dict) -> None:  # type: ignore[no-untyped-def]
    _bound(hub, section, "rejected", reask=True)


# --- 受け入れ条件 1・2・3: 保護の形ごとに `merge.commit` の方式でマージする ---------------------------------------------


@pytest.mark.parametrize(
    ("method", "classic", "rules"),
    [
        ("direct", _classic(), []),
        ("direct", None, [RULESET]),
        ("direct", None, []),
        ("strict", _classic(strict=True), []),
        ("strict", None, [STRICT_UP_TO_DATE]),
    ],
    ids=["classic", "ruleset", "unprotected", "strict-classic", "strict-ruleset"],
)
def test_4990_an_approved_merge_is_sent_with_the_declared_method(monkeypatch, capsys, last_result, method, classic, rules) -> None:
    """条件 1・2・3: 承認の値つきの `ndf ci merge` が、`merge.commit` の方式で 1 回だけ要求を送り、終了コード 0 になる。
    送信の記録と突き合わせの記録を 1 件ずつ残し、違いが無ければ `outputs` を持たない。"""
    hub, cmd, _ = _approved(monkeypatch, method, classic=classic, rules_of={"main": rules})
    found = _run(cmd, capsys, last_result)
    assert found["status"] == "ok" and found["metrics"]["merge"] == "merged" and found["metrics"]["approved_by"] == "user"
    assert hub.sent == [("squash", merge_hub.HEAD)] and hub.merged == [7] and "update_ref" not in hub.calls
    assert found["items"] == [{"kind": "pr", "number": 7, "merge_sha": merge_hub.MERGE_SHA}]
    assert len(_marks(hub, SEND)) == 1 and len(_checks(hub)) == 1 and not found.get("outputs")


def test_4990_the_records_are_written_around_the_request(monkeypatch, capsys, last_result) -> None:
    """条件 1: 送信の記録 → 保護つきの照会 → 要求 → 突き合わせの記録の順に打つ。"""
    hub, cmd, _ = _approved(monkeypatch)
    hub.calls.clear()
    _run(cmd, capsys, last_result)
    order = [c for c in hub.calls if c in ("post_comment", "guarded_query", "merge_request")]
    assert order == ["post_comment", "guarded_query", "merge_request", "post_comment"]


# --- 受け入れ条件 6: 食い違いは要求を送らずに `refused` ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "hub_args", "word"),
    [
        ("direct", {"rules_of": {"main": [{"type": "merge_queue", "parameters": {}}]}}, "merge queue"),
        ("direct", {"rules_of": {"main": [STRICT_UP_TO_DATE]}}, "merge.method を strict に"),
        ("direct", {"classic": _classic(strict=True)}, "merge.method を strict に"),
        ("strict", {"classic": _classic()}, "最新"),
        ("strict", {"contains": False}, "含まない"),
        ("direct", {"rules_unreadable": ("main",)}, "規則を読めない"),
    ],
    ids=["queue", "direct-ruleset", "direct-classic", "strict-no-up-to-date", "strict-behind", "unreadable"],
)
def test_4990_a_mismatch_is_refused_before_any_record(monkeypatch, capsys, last_result, method, hub_args, word) -> None:
    hub, cmd, _ = _approved(monkeypatch, method, **hub_args)
    found = _run(cmd, capsys, last_result)
    assert found["kind"] == "refused" and word in found["cause"]["detail"]
    assert hub.sent == [] and "merge" not in hub.calls and _marks(hub, SEND) == []


def test_4990_approved_config_alone_does_not_merge(monkeypatch, capsys, last_result) -> None:
    """`--approved-config` だけの `direct` と保護のある `strict` は、承認に結び付けられないので送らない。規則のある `strict` は規則を読んで
    照らした後に断る（`direct` が規則を読まずに断ることは次のテスト）。"""
    for method in ("direct", "strict"):
        hub, cmd, _ = _approved(monkeypatch, method)
        only = cmd[: cmd.index("--presentation")]
        hub.calls.clear()
        found = _run(only, capsys, last_result)
        assert found["kind"] == "refused" and "--presentation と --approval" in found["cause"]["detail"]
        assert hub.sent == [] and "merge" not in hub.calls and _marks(hub, SEND) == []
        assert ("method_rules" in hub.calls) == (method == "strict")


def test_4990_approved_config_alone_on_direct_is_refused_before_reading_the_rules(monkeypatch, capsys, last_result) -> None:
    """`direct` は規則の内容によらず `--approved-config` だけの呼び出しを断るので、規則を読まずに止める。"""
    hub, cmd, _ = _approved(monkeypatch)
    hub.calls.clear()
    found = _run(cmd[: cmd.index("--presentation")], capsys, last_result)
    assert found["kind"] == "refused" and "--presentation と --approval" in found["cause"]["detail"]
    assert "method_rules" not in hub.calls and "branch_rules" not in hub.calls


@pytest.mark.parametrize("method", ["direct", "strict"])
def test_4990_a_required_method_other_than_the_declared_one_is_refused(monkeypatch, capsys, last_result, method) -> None:
    """`--require-method` の方式が設定の `merge.commit` と違えば、記録を書く前に止める。無ければ設定の方式で送る。"""
    hub, cmd, _ = _approved(monkeypatch, method)
    other = [*cmd]
    other[other.index("--method") + 1] = "rebase"
    found = _run([*other, "--require-method"], capsys, last_result)
    assert found["kind"] == "refused" and "squash" in found["cause"]["detail"] and _marks(hub, SEND) == []
    assert _run(other, capsys, last_result)["status"] == "ok" and hub.sent == [("squash", merge_hub.HEAD)]


def test_4990_a_direct_without_the_approval_values_is_unchanged(monkeypatch, capsys, last_result) -> None:
    """条件 9: 承認の値の無い `direct` は、規則が最新化を求めても今と同じく送り、記録を書かない。"""
    hub, _, _ = _approved(monkeypatch, rules_of={"main": [STRICT_UP_TO_DATE]})
    assert _run(_merge_cmd(method="squash"), capsys, last_result)["status"] == "ok"
    assert hub.merged == [7] and hub.sent == [] and _marks(hub, SEND) == [] and _checks(hub) == []


# --- 受け入れ条件 4: 承認の後の変化は要求を送らない -------------------------------------------------------------------


@pytest.mark.parametrize("while_waiting", [False, True], ids=["before", "while-waiting"])
@pytest.mark.parametrize("change", ["rejected", "presented", "head", "base", "config"])
def test_4990_a_change_after_the_approval_stops_without_a_request(monkeypatch, capsys, last_result, while_waiting, change) -> None:
    hub, cmd, section = _approved(monkeypatch)

    def apply(h) -> None:  # type: ignore[no-untyped-def]
        if change == "rejected":
            _reject(h, section)
        elif change == "presented":
            from ndf.core.branch_strategy import Strategy
            from ndf.domains.release import trail

            trail.present(h, 7, "# 作り直した資料\n" + _material_lines(), Strategy(section), reask=True)
        elif change == "head":
            h.pulls_of[7] = h.pulls_of[7]._replace(head_sha=merge_hub.OTHER)
        elif change == "base":
            h.pulls_of[7] = h.pulls_of[7]._replace(base_ref="other")
            h.files["other"] = h.files["main"]
        else:
            h.files = {"main": (merge_hub.project_text(section) + " ", "c2")}

    if while_waiting:
        done: list[bool] = []

        def once(h) -> None:  # type: ignore[no-untyped-def]
            if not done:
                done.append(True)
                apply(h)

        hub.before_verify = once
    else:
        apply(hub)
    code = ci_cli.main(cmd)
    capsys.readouterr()
    assert code in (GATE_EXIT, causes.exit_code("approval_stale"))
    assert hub.sent == [] and hub.merged == []


def _material_lines() -> str:
    from ndf.core import release_approval

    return "\n".join(release_approval.material_lines(merge_hub.HEAD, "main", "c1"))


def test_4990_a_changed_merger_stops_without_a_request(monkeypatch, capsys, last_result) -> None:
    """条件 4: マージする主体の変更（設定の `merge.actor`）は承認を取り直す。"""
    hub, cmd, section = _approved(monkeypatch)
    changed = {**section, "merge": {**section["merge"], "actor": "human"}}
    hub.files = {"main": (merge_hub.project_text(changed), "c2")}
    assert ci_cli.main(cmd) in (GATE_EXIT, causes.exit_code("approval_stale"), causes.exit_code("refused"))
    assert hub.sent == [] and hub.merged == []


# --- 送信の記録と読み取りの回数 -------------------------------------------------------------------------------------


def _counted(hub) -> dict[str, int]:  # type: ignore[no-untyped-def]
    return {name: hub.calls.count(name) for name in ("comments", "comments_since", "post_comment")}


def test_4990_the_comments_are_read_a_fixed_number_of_times(monkeypatch, capsys, last_result) -> None:
    """承認の検査 1 回、送る直前の再検査 1 回、マージの後 1 回。最初の突き合わせの記録を書いた後は、増えた分を 1 回だけ読む。
    送信の記録を探すための読み直しはしない。"""
    hub, cmd, _ = _approved(monkeypatch)
    hub.calls.clear()
    _run(cmd, capsys, last_result)
    assert _counted(hub) == {"comments": 3, "comments_since": 1, "post_comment": 2}


def test_4990_an_existing_check_is_not_read_back(monkeypatch, capsys, last_result) -> None:
    """マージの後の一覧に同じ承認の記録が既にあれば、自分の記録を書いた後に読まない。"""
    hub, cmd, _ = _approved(monkeypatch)
    hub.merge_replies = [lambda h: _other_check(h, cmd, {"approval_revoked": "unknown"})]
    hub.calls.clear()
    found = _run(cmd, capsys, last_result)
    assert hub.calls.count("comments_since") == 0 and len(_checks(hub)) == 2
    assert found["outputs"] == {"approval_revoked": "unknown"}


def test_4990_a_send_record_is_reused(monkeypatch, capsys, last_result) -> None:
    """断られた後に同じコマンドをもう一度実行しても、送信の記録は 1 件のまま。"""
    hub, cmd, _ = _approved(monkeypatch)

    def refuse(_h) -> None:  # type: ignore[no-untyped-def]
        raise GitHubError("断る", status=409)

    hub.merge_replies = [refuse, refuse]
    for _ in range(2):
        assert ci_cli.main(cmd) != 0
    assert _run(cmd, capsys, last_result)["status"] == "ok"
    assert len(_marks(hub, SEND)) == 1 and len(hub.sent) == 3


def test_4990_a_send_record_that_cannot_be_written_stops(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _approved(monkeypatch, failing_posts=(SEND,))
    found = _run(cmd, capsys, last_result)
    assert found["kind"] == "unknown" and "送信の記録" in found["cause"]["detail"]
    assert hub.sent == [] and "guarded_query" not in hub.calls


def test_4990_a_send_record_changed_by_the_scrub_stops(monkeypatch, capsys, last_result) -> None:
    """公開の書き先で送信の記録の本文が伏せ字で変わるなら、書かずに送らない（承認と照らせない記録を残してマージしない）。"""
    hub, cmd, _ = _approved(monkeypatch)
    hub.visibilities = lambda repos: {r: PUBLIC for r in repos}  # type: ignore[method-assign]
    real = ci_queue_merged.render_send
    monkeypatch.setattr(ci_queue_merged, "render_send", lambda b: f"{real(b)}送り手: someone@example.com\n")
    found = _run(cmd, capsys, last_result)
    assert found["kind"] == "unknown" and "公開範囲の検査" in found["cause"]["detail"]
    assert hub.sent == [] and hub.merged == [] and _marks(hub, SEND) == []


def test_4990_a_branch_named_like_the_local_account_is_written_on_a_public_repository(monkeypatch, capsys, last_result) -> None:
    """公開の書き先で、実行アカウント名とマージ先のブランチ名がどちらも `main` でも、記録の値の欄は伏せずに書いてマージする。"""
    hub, cmd, _ = _approved(monkeypatch)
    hub.visibilities = lambda repos: {r: PUBLIC for r in repos}  # type: ignore[method-assign]
    monkeypatch.setattr(getpass, "getuser", lambda: "main")
    found = _run(cmd, capsys, last_result)
    assert found["status"] == "ok" and hub.merged == [7]
    assert len(_marks(hub, SEND)) == 1 and len(_checks(hub)) == 1
    assert all("承認したマージ先: main" in body for body in (*_marks(hub, SEND), *_checks(hub)))


def test_4990_the_visibility_is_read_once_for_both_records(monkeypatch, capsys, last_result) -> None:
    """送信の記録と突き合わせの記録は、書き先の公開範囲の照会を 1 回で共有する。"""
    hub, cmd, _ = _approved(monkeypatch)
    real, asked = hub.visibilities, []

    def visibilities(repos):  # type: ignore[no-untyped-def]
        asked.append(set(repos))
        return real(repos)

    hub.visibilities = visibilities  # type: ignore[method-assign]
    _run(cmd, capsys, last_result)
    assert len(asked) == 1 and len(_marks(hub, SEND)) == 1 and len(_checks(hub)) == 1


def test_4990_an_unreadable_viewer_stops(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _approved(monkeypatch)
    real = hub.viewer

    def viewer():  # type: ignore[no-untyped-def]
        found = real()
        return found if hub.calls.count("method_rules") == 0 else found._replace(account_id=0)

    hub.viewer = viewer  # type: ignore[method-assign]
    found = _run(cmd, capsys, last_result)
    assert found["kind"] == "unknown" and hub.sent == [] and _marks(hub, SEND) == []


# --- マージの後の突き合わせ -------------------------------------------------------------------------------------------


def test_4990_a_rejection_between_the_last_check_and_the_merge_is_reported(monkeypatch, capsys, last_result) -> None:
    """最後の照会の後・マージの時刻より前の却下は `approval_revoked: true`。"""
    hub, cmd, section = _approved(monkeypatch)
    hub.merge_replies = [lambda h: _reject(h, section)]
    found = _run(cmd, capsys, last_result)
    assert found["outputs"] == {"approval_revoked": True} and "取り消されていた" in found["summary"]


def test_4990_a_config_changed_right_before_the_merge_is_reported(monkeypatch, capsys, last_result) -> None:
    """適用する前のコミットの設定が承認と違えば `config_drift`、`strict` で含まなければ `stale_base`。"""
    hub, cmd, _ = _approved(monkeypatch, "strict")
    hub.head_files = {**hub.head_files, merge_hub.BEFORE_SHA: ("{}", "c9")}
    hub.compare_tip = lambda base, head: (base != merge_hub.BEFORE_SHA, hub.tip)  # type: ignore[method-assign]
    found = _run(cmd, capsys, last_result)
    assert found["outputs"] == {"config_drift": "drift", "stale_base": True}


def _pending(found: dict, keys: tuple[str, ...] = AUDIT) -> dict:
    assert found["status"] == "ok" and all(found["outputs"][k] == "pending" for k in keys), found
    assert "未確定" in found["summary"]
    return found["outputs"]


@pytest.mark.parametrize(
    ("status", "cause"), [(403, "write_failed"), (502, "save_unconfirmed"), (0, "save_unconfirmed")], ids=["4xx", "5xx", "lost"]
)
def test_4990_a_check_that_cannot_be_written_is_pending(monkeypatch, capsys, last_result, status, cause) -> None:
    hub, cmd, _ = _approved(monkeypatch, "strict", failing_posts=(CHECK,), post_status=status)
    outputs = _pending(_run(cmd, capsys, last_result), (*AUDIT, "stale_base"))
    assert outputs["pending_cause"] == cause and outputs["provisional"] == {} and hub.merged == [7]


def test_4990_a_check_that_cannot_be_read_back_is_pending(monkeypatch, capsys, last_result) -> None:
    def fail(_h, how: str) -> None:  # type: ignore[no-untyped-def]
        if how == "comments_since":
            raise GitHubError("読めない")

    hub, cmd, _ = _approved(monkeypatch, on_comments=fail)
    outputs = _pending(_run(cmd, capsys, last_result))
    assert outputs["pending_cause"] == "save_unconfirmed" and "stale_base" not in outputs and len(_checks(hub)) == 1


def test_4990_comments_unreadable_after_the_merge_are_judged_as_unknown(monkeypatch, capsys, last_result) -> None:
    """マージの後にコメントを読めなくても、記録を書いて全ページを読み直せれば、`approval_revoked: unknown` を確定値で返す。"""
    hub, cmd, _ = _approved(monkeypatch)
    left = {"n": 1}

    def fail(h, _how: str) -> None:  # type: ignore[no-untyped-def]
        if h.merged and left["n"]:
            left["n"] -= 1
            raise GitHubError("読めない")

    hub.on_comments = fail
    found = _run(cmd, capsys, last_result)
    assert found["outputs"] == {"approval_revoked": "unknown"} and hub.calls.count("comments_since") == 0


def test_4990_a_rejection_is_judged_from_comments_read_without_their_edits(monkeypatch, capsys, last_result) -> None:
    """マージの後に一覧を読めて編集の情報だけを読めなくても、読めた一覧の却下で `approval_revoked: true` を確定する。"""
    hub, cmd, section = _approved(monkeypatch)
    hub.merge_replies = [lambda h: _reject(h, section)]
    real, left = hub.graphql, {"n": 1}

    def graphql(query, variables):  # type: ignore[no-untyped-def]
        if query == github_rules.COMMENT_EDIT_NODES and hub.merged and left["n"]:
            left["n"] -= 1
            raise GitHubError("編集の情報を読めない")
        return real(query, variables)

    hub.graphql = graphql  # type: ignore[method-assign]
    found = _run(cmd, capsys, last_result)
    assert found["outputs"] == {"approval_revoked": True} and len(_checks(hub)) == 1 and left["n"] == 0


def test_4990_a_judgement_the_send_record_could_change_is_not_saved(monkeypatch, capsys, last_result) -> None:
    """編集の情報を読めず、一覧の送信の記録を経路の証拠に採ると取り消しの判定が変わりうるなら、判定を `provisional` に留め、
    この実行がマージした事実だけを、判定の値を持たない保留の記録で残す（時刻を読めない却下の後に、同じ承認の送信の記録がマージより前に
    書かれた）。照会が戻った後に却下を消してからもう一度実行しても、順番の中でマージ済みを見つけた実行は記録を書かず、取り消しが
    無いとは確定しない。"""
    hub, cmd, section = _approved(monkeypatch)
    rejected: list[int] = []

    def reply(h) -> None:  # type: ignore[no-untyped-def]
        start = h.made
        _reject(h, section)
        rejected.extend((start, h.made))
        h.comments_of[7] = [c._replace(created_at="") if c.comment_id > start else c for c in h.comments_of[7]]
        h.rest("POST", "/repos/o/r/issues/7/comments", {"body": ci_queue_merged.render_send(_binding(cmd))})

    hub.merge_replies = [reply]
    real, left = hub.graphql, {"n": 1}

    def graphql(query, variables):  # type: ignore[no-untyped-def]
        if query == github_rules.COMMENT_EDIT_NODES and hub.merged and left["n"]:
            left["n"] -= 1
            raise GitHubError("編集の情報を読めない")
        return real(query, variables)

    hub.graphql = graphql  # type: ignore[method-assign]
    outputs = _pending(_run(cmd, capsys, last_result))
    assert outputs["pending_cause"] == "unverified" and outputs["provisional"] == {"approval_revoked": "unknown"}
    held = _marks(hub, HELD)
    assert _checks(hub) == [] and len(held) == 1 and hub.merged == [7]
    assert CHECK not in held[0] and "違い:" not in held[0]  # 突き合わせの記録の読み手は、保留の記録を確定の記録として拾わない
    hub.comments_of[7] = [c for c in hub.comments_of[7] if not rejected[0] < c.comment_id <= rejected[1]]
    hub.calls.clear()
    again = _run_again(hub, cmd, capsys, last_result)
    assert again["metrics"]["merge"] == "already" and hub.calls.count("comments_since") == 0
    assert _pending(again)["provisional"] == {"approval_revoked": "unknown"}
    assert _checks(hub) == [] and len(_marks(hub, HELD)) == 1


@pytest.mark.parametrize("when", ["before-reading", "before-writing"])
def test_4990_a_held_result_carries_this_runs_judgement(monkeypatch, capsys, last_result, when) -> None:
    """編集の有無が分からない古い記録のために確定値を返さないとき、`provisional` は候補の記録の値でなく、この実行の判定。"""
    hub, cmd, section = _approved(monkeypatch)

    def earlier(h) -> None:  # type: ignore[no-untyped-def]
        _other_check(h, cmd, {})
        h.edit_unknown = {h.made}
        _other_check(h, cmd, {"config_drift": "drift"})

    def interrupt(h) -> None:  # type: ignore[no-untyped-def]
        _reject(h, section)
        if when == "before-reading":
            earlier(h)
            return

        def between(hh, body: str) -> None:  # type: ignore[no-untyped-def]
            if CHECK in body:
                hh.before_post = None
                earlier(hh)

        h.before_post = between

    hub.merge_replies = [interrupt]
    outputs = _pending(_run(cmd, capsys, last_result))
    assert outputs["pending_cause"] == "unverified" and outputs["provisional"] == {"approval_revoked": True}


def test_4990_a_record_whose_edits_are_unknown_holds_the_result(monkeypatch, capsys, last_result) -> None:
    """編集の有無が分からない先の突き合わせの記録があれば、確定値を返さず、書き足さない。"""
    hub, cmd, _ = _approved(monkeypatch)

    def other(h) -> None:  # type: ignore[no-untyped-def]
        _other_check(h, cmd, {})
        h.edit_unknown = {h.made}

    hub.merge_replies = [other]
    outputs = _pending(_run(cmd, capsys, last_result))
    assert outputs["pending_cause"] == "unverified" and len(_checks(hub)) == 1


@pytest.mark.parametrize("when", ["before-reading", "before-writing"])
def test_4990_the_merging_run_returns_the_first_record(monkeypatch, capsys, last_result, when) -> None:
    """別の実行が主体を確定しない記録を先に書いた（マージの後の読み取りの前・読み取りと書き込みの間）なら、マージした実行も
    その値を返し、自分が確かめた取り消しは `later_confirmed` の真偽値で知らせる。主体を確定した記録は 1 件書く。"""
    hub, cmd, section = _approved(monkeypatch)
    first = {"approval_revoked": "unknown"}

    def interrupt(h) -> None:  # type: ignore[no-untyped-def]
        _reject(h, section)
        if when == "before-reading":
            _other_check(h, cmd, first)
            return

        def between(hh, body: str) -> None:  # type: ignore[no-untyped-def]
            if CHECK in body:
                hh.before_post = None
                _other_check(hh, cmd, first)

        h.before_post = between

    hub.merge_replies = [interrupt]
    found = _run(cmd, capsys, last_result)
    assert found["outputs"] == {"approval_revoked": "unknown", "later_confirmed": {"approval_revoked": True}}
    assert found["outputs"]["later_confirmed"]["approval_revoked"] is True
    assert len(_checks(hub)) == 2 and "最初の記録の後" in found["summary"]


@pytest.mark.parametrize(("status", "key"), [(403, "check_unsaved"), (502, "check_save_unconfirmed")])
def test_4990_a_confirmation_that_cannot_be_saved_is_told(monkeypatch, capsys, last_result, status, key) -> None:
    """先の記録があり、自分の確認の記録を保存できなくても、返す値は先の記録のまま、確かめた違いを知らせる。"""
    hub, cmd, section = _approved(monkeypatch)

    def interrupt(h) -> None:  # type: ignore[no-untyped-def]
        _reject(h, section)
        _other_check(h, cmd, {"approval_revoked": "unknown"})
        h.failing_posts, h.post_status = (CHECK,), status

    hub.merge_replies = [interrupt]
    found = _run(cmd, capsys, last_result)
    assert found["outputs"] == {"approval_revoked": "unknown", "later_confirmed": {"approval_revoked": True}, key: True}


# --- 同じ承認の同時実行と、この実行の要求がマージしたと決められないマージ済み -----------------------------------------


@pytest.mark.parametrize("recorded", [True, False], ids=["recorded", "not-yet"])
def test_4990_a_run_that_finds_the_pull_merged_in_turn_writes_no_check(monkeypatch, capsys, last_result, recorded) -> None:
    """`ALREADY_IN_TURN`: 突き合わせの記録を書かない。記録があればその値、無ければ `pending` で、判定は `provisional` だけ。"""
    hub, cmd, _ = _approved(monkeypatch)

    def merged_by_other(h) -> None:  # type: ignore[no-untyped-def]
        h.land(7, "squash")
        if recorded:
            _other_check(h, cmd, {"config_drift": "drift"}, attributed=True)

    hub.before_verify = merged_by_other
    found = _run(cmd, capsys, last_result)
    assert found["metrics"] == {"merge": "already"} and hub.sent == []
    assert len(_checks(hub)) == (1 if recorded else 0)
    if recorded:
        assert found["outputs"] == {"config_drift": "drift"}
    else:
        outputs = _pending(found)
        assert outputs["provisional"] == {"approval_revoked": "unknown"} and "pending_cause" not in outputs


def test_4990_two_runs_of_one_approval_send_one_request(monkeypatch, capsys, last_result) -> None:
    """同じ承認の 2 実行が重なり、どちらも送信の記録の無い一覧を読むと、送信の記録は 2 件、マージの要求は 1 回。"""
    hub, cmd, _ = _approved(monkeypatch)
    results: list[dict] = []

    def second(h, body: str) -> None:  # type: ignore[no-untyped-def]
        # 先の実行が送信の記録を書く直前に、後の実行を最後まで通す
        if SEND in body:
            h.before_post = None
            results.append(_run(cmd, capsys, last_result))

    hub.before_post = second
    first = _run(cmd, capsys, last_result)
    assert len(_marks(hub, SEND)) == 2 and hub.sent == [("squash", merge_hub.HEAD)] and len(_checks(hub)) == 1
    assert results[0]["metrics"]["merge"] == "merged" and first["metrics"] == {"merge": "already"}
    assert first.get("outputs") == results[0].get("outputs")


def _lost_reply(h) -> None:  # type: ignore[no-untyped-def]
    """要求は受理されてマージされたが、応答が 502 になる。"""
    h.land(7, "squash")
    raise GitHubError("bad gateway", status=502)


def test_4990_a_lost_reply_writes_a_check_that_does_not_name_the_actor(monkeypatch, capsys, last_result) -> None:
    """`ALREADY_SETTLED` で経路の証拠の送信の記録だけがあれば、主体を確定しない記録を 1 件書いて返す。"""
    hub, cmd, _ = _approved(monkeypatch)
    hub.merge_replies = [_lost_reply]
    found = _run(cmd, capsys, last_result)
    assert found["metrics"] == {"merge": "already"} and found["outputs"] == {"approval_revoked": "unknown"}
    assert found["items"][0]["merge_sha"] == merge_hub.MERGE_SHA
    assert len(_checks(hub)) == 1 and "確定していない" in _checks(hub)[0] and "主体は確定していません" in found["summary"]


def test_4990_a_lost_reply_keeps_an_existing_record(monkeypatch, capsys, last_result) -> None:
    """`ALREADY_SETTLED` で同じ承認とマージのコミットの記録があれば、その値を返して書き足さない。"""
    hub, cmd, section = _approved(monkeypatch)

    def reply(h) -> None:  # type: ignore[no-untyped-def]
        _reject(h, section)
        h.land(7, "squash")
        _other_check(h, cmd, {"approval_revoked": "unknown"})
        raise GitHubError("bad gateway", status=502)

    hub.merge_replies = [reply]
    found = _run(cmd, capsys, last_result)
    assert found["outputs"] == {"approval_revoked": "unknown"} and len(_checks(hub)) == 1


def test_4990_a_merge_before_the_send_record_is_not_audited(monkeypatch, capsys, last_result) -> None:
    """マージより後の送信の記録しか無ければ、突き合わせない `ok` で、記録を書かない。"""
    hub, cmd, _ = _approved(monkeypatch)

    def reply(h) -> None:  # type: ignore[no-untyped-def]
        h.land(7, "squash", at=merge_hub.EPOCH - 3600)
        raise GitHubError("bad gateway", status=502)

    hub.merge_replies = [reply]
    found = _run(cmd, capsys, last_result)
    assert found["metrics"] == {"merge": "already"} and not found.get("outputs") and _checks(hub) == []


def test_4990_unreadable_comments_on_a_merged_pull_are_pending(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _approved(monkeypatch)

    def fail(h, _how: str) -> None:  # type: ignore[no-untyped-def]
        if h.merged:
            raise GitHubError("読めない")

    hub.on_comments = fail
    hub.merge_replies = [_lost_reply]
    outputs = _pending(_run(cmd, capsys, last_result))
    assert outputs["provisional"] == {"approval_revoked": "unknown"} and _checks(hub) == [] and "pending_cause" not in outputs


def _run_again(hub, cmd: list[str], capsys, last_result) -> dict:  # type: ignore[no-untyped-def]
    """同じ承認の後の実行が、順番の中でマージ済みを見る（開いた PR を読んだ後にマージ済みになる）。"""
    merged = hub.pulls_of[7]
    hub.pulls_of[7] = merged._replace(merged=False, state="open", merge_sha="")
    hub.before_verify = lambda h: h.pulls_of.__setitem__(7, merged)
    return _run(cmd, capsys, last_result)


def test_4990_a_recorded_revocation_survives_a_deleted_rejection(monkeypatch, capsys, last_result) -> None:
    """主体を確定しない記録を書いた後は、却下のコメントを消しても、後の実行は記録の値を返す。"""
    hub, cmd, section = _approved(monkeypatch)
    before: list[int] = []

    def reply(h) -> None:  # type: ignore[no-untyped-def]
        before.append(h.made)
        _reject(h, section)
        before.append(h.made)
        _lost_reply(h)

    hub.merge_replies = [reply]
    assert _run(cmd, capsys, last_result)["outputs"] == {"approval_revoked": True}
    hub.comments_of[7] = [c for c in hub.comments_of[7] if not before[0] < c.comment_id <= before[1]]
    assert _run_again(hub, cmd, capsys, last_result)["outputs"] == {"approval_revoked": True}
    assert len(_checks(hub)) == 1


def test_4990_a_later_record_does_not_change_the_returned_value(monkeypatch, capsys, last_result) -> None:
    """主体を確定した記録が後から届いても、返す値は最初の記録のままで、確かめた違いは `later_confirmed` の真偽値で知らせる。"""
    hub, cmd, _ = _approved(monkeypatch)
    hub.merge_replies = [_lost_reply]
    assert _run(cmd, capsys, last_result)["outputs"] == {"approval_revoked": "unknown"}
    _other_check(hub, cmd, {"approval_revoked": True}, attributed=True)
    found = _run_again(hub, cmd, capsys, last_result)
    assert found["outputs"] == {"approval_revoked": "unknown", "later_confirmed": {"approval_revoked": True}}
    assert found["outputs"]["later_confirmed"]["approval_revoked"] is True
    assert "マージしたと確かめた記録があります" in found["summary"]
    hub.edit_unknown = {hub.made}
    held = _run_again(hub, cmd, capsys, last_result)
    assert held["outputs"] == {"approval_revoked": "unknown", "later_unconfirmed": True}


def test_4990_an_edited_check_is_not_used_and_is_told(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _approved(monkeypatch)

    def edited(h) -> None:  # type: ignore[no-untyped-def]
        _other_check(h, cmd, {"config_drift": "drift"})
        h.comments_of[7][-1] = h.comments_of[7][-1]._replace(edited=True)

    hub.merge_replies = [edited]
    assert _run(cmd, capsys, last_result)["outputs"] == {"record_edited": True}


def test_4990_each_attempt_rereads_the_approval_once(monkeypatch, capsys, last_result) -> None:
    """結果の分からない要求の後の送り直しは、試行ごとに承認の再検査でコメントを 1 回読む。"""
    hub, cmd, _ = _approved(monkeypatch)

    def lost(_h) -> None:  # type: ignore[no-untyped-def]
        raise GitHubError("bad gateway", status=502)

    hub.merge_replies = [lost]
    hub.calls.clear()
    assert _run(cmd, capsys, last_result)["status"] == "ok"
    assert _counted(hub) == {"comments": 4, "comments_since": 1, "post_comment": 2} and len(hub.sent) == 2


def test_4990_a_refused_request_on_a_merged_pull_writes_no_check(monkeypatch, capsys, last_result) -> None:
    """`ALREADY_REJECTED`: 要求を断られた後にマージ済みを見つけた実行は、記録を書かずに未確定で返す。"""
    hub, cmd, _ = _approved(monkeypatch)

    def refused(h) -> None:  # type: ignore[no-untyped-def]
        h.land(7, "squash")
        raise GitHubError("already merged", status=405)

    hub.merge_replies = [refused]
    found = _run(cmd, capsys, last_result)
    assert found["metrics"] == {"merge": "already"} and _checks(hub) == []
    assert _pending(found)["provisional"] == {"approval_revoked": "unknown"}


@pytest.mark.parametrize("when", ["before-reading", "before-writing"])
def test_4990_a_later_run_returns_what_the_merging_run_returned(monkeypatch, capsys, last_result, when) -> None:
    """別の実行の記録が先にあるとき、マージした実行の `outputs` は、後の実行が返す値と同じになる。"""
    hub, cmd, _ = _approved(monkeypatch)
    first = {"approval_revoked": "unknown"}

    def interrupt(h) -> None:  # type: ignore[no-untyped-def]
        if when == "before-reading":
            _other_check(h, cmd, first)
            return

        def between(hh, body: str) -> None:  # type: ignore[no-untyped-def]
            if CHECK in body:
                hh.before_post = None
                _other_check(hh, cmd, first)

        h.before_post = between

    hub.merge_replies = [interrupt]
    merged = _run(cmd, capsys, last_result)
    again = _run_again(hub, cmd, capsys, last_result)
    assert merged["outputs"] == again["outputs"] == first
