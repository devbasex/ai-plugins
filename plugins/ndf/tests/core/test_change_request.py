"""処理の記録（結果の outputs の `change_request`）の形の確かめと秘匿（`core/change_request.py`。#4431）。

秘匿は、伏せる関数 `Guard` を差し替えるか、本物の `Publisher` の照会（GitHub）だけを差し替えて確かめる。
"""

from __future__ import annotations

import pytest

from ndf import contracts
from ndf.adapters.git import GitError
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.publish import PRIVATE_REF_TEXT, Publisher
from ndf.contracts import internal
from ndf.core import change_request as cr

TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"


def _ok(finding="A を直す", outcome="fixed", **more):
    return {"finding": finding, "outcome": outcome, **more}


def test_fixed_and_reasoned_deferred_pass():
    items, errs = cr.check_items({"items": [_ok(), _ok(outcome="deferred", reason="範囲外")]})
    assert errs == [] and len(items) == 2


def test_guarded_accepts_withheld_deferred_without_reason():
    held = {"finding": None, "outcome": "deferred", "reason": None, "withheld": True}
    items, errs = cr.check_items({"items": [held]}, guarded=True)
    assert errs == [] and items == [held]


def test_empty_or_missing_items_are_errors():
    assert cr.check_items({"items": []})[1]
    assert cr.check_items({})[1]
    assert cr.check_items("x")[1]


def test_missing_outcome_and_unknown_outcome_are_errors():
    assert cr.check_items({"items": [{"finding": "A"}]})[1]
    assert cr.check_items({"items": [_ok(outcome="done")]})[1]


def test_deferred_without_reason_is_an_error():
    assert cr.check_items({"items": [_ok(outcome="deferred")]})[1]
    assert cr.check_items({"items": [_ok(outcome="deferred", reason="")]})[1]


def test_raw_withheld_is_an_error_but_guarded_withheld_fixed_passes():
    assert cr.check_items({"items": [_ok(withheld=True)]})[1]
    held = {"finding": None, "outcome": "fixed", "reason": None, "withheld": True}
    assert cr.check_items({"items": [held]}, guarded=True)[1] == []


def test_guarded_non_withheld_item_still_needs_finding_and_reason():
    assert cr.check_items({"items": [_ok(finding="")]}, guarded=True)[1]
    assert cr.check_items({"items": [_ok(outcome="deferred")]}, guarded=True)[1]


def _mask(texts):
    return [t.replace(TOKEN, "[伏せた]").replace("secret-org/private", "[非公開]") for t in texts]


def test_guard_items_masks_finding_and_reason():
    items = [_ok(finding=f"{TOKEN} を直す", outcome="deferred", reason="secret-org/private の件")]
    got = cr.guard_items(items, _mask)
    assert TOKEN not in str(got) and "secret-org/private" not in str(got)
    assert got[0]["outcome"] == "deferred" and "withheld" not in got[0]


def test_guard_items_withholds_when_the_lookup_fails():
    got = cr.guard_items([_ok(), _ok(outcome="deferred", reason="理由")], lambda texts: None)
    assert got == [
        {"finding": None, "outcome": "fixed", "reason": None, "withheld": True},
        {"finding": None, "outcome": "deferred", "reason": None, "withheld": True},
    ]


def test_errors_never_quote_the_input():
    secret = "架空の非公開の本文"
    bad = [_ok(finding={secret: secret}), _ok(reason={secret: 1}), _ok(outcome=secret), _ok(**{secret: 1}), secret]
    for raw in [*({"items": [item]} for item in bad), {"items": [_ok()], secret: secret}]:
        errs = cr.check_items(raw)[1]
        assert errs and secret not in str(errs)


SCHEMA = internal.CONTEXT + "#/$defs/change_request"
HELD = {"finding": None, "outcome": "deferred", "reason": None, "withheld": True}


@pytest.mark.parametrize(
    ("items", "valid"),
    [
        ([_ok(), _ok(reason=None), _ok(outcome="deferred", reason="範囲外"), HELD, {**HELD, "outcome": "fixed"}], True),
        ([], False),
        ([{"finding": "A"}], False),
        ([_ok(outcome="done")], False),
        ([_ok(finding=" ")], False),
        ([_ok(outcome="deferred")], False),
        ([_ok(outcome="deferred", reason=" ")], False),
        ([{**HELD, "withheld": False}], False),
        ([{**HELD, "finding": "A"}], False),
        ([{k: v for k, v in HELD.items() if k != "reason"}], False),
    ],
)
def test_the_saved_schema_and_check_items_agree(items, valid):
    assert (contracts.schema_errors({"items": items}, SCHEMA) == []) is valid
    assert (cr.check_items({"items": items}, guarded=True)[1] == []) is valid


class StubHub:
    """公開範囲の照会だけを差し替えた GitHub（`Publisher` は本物を使う）。"""

    repo = "acme/target"

    def __init__(self, down=False):
        self.down, self.asked = down, []

    def visibilities(self, repos):
        self.asked.append(sorted(repos))
        if self.down:
            raise GitHubError("down")
        return {r: "PUBLIC" if r == "acme/open" else "PRIVATE" for r in repos}


def _guarded(hub, items):
    return cr.guard_items(items, cr.publisher_guard(Publisher(hub, frozenset()), {"core/worker.py"}.__contains__))


@pytest.mark.parametrize("ref", ["secret-org/private", "https://github.com/secret-org/private/issues/7", "secret-org/private#7"])
def test_publisher_guard_hides_private_references_in_finding_and_reason(ref):
    got = _guarded(StubHub(), [_ok(finding=f"{ref} を直す", outcome="deferred", reason=f"{ref} と acme/open の件")])
    assert got == [{"finding": f"{PRIVATE_REF_TEXT} を直す", "outcome": "deferred", "reason": f"{PRIVATE_REF_TEXT} と acme/open の件"}]


def test_publisher_guard_hides_a_whole_reference_overlapping_a_secret_without_asking():
    hub = StubHub()
    url = f"https://github.com/secret-org/{TOKEN}/issues/7"
    got = str(_guarded(hub, [_ok(finding=f"{url} を直す", outcome="deferred", reason=f"{url} と {TOKEN}")]))
    assert hub.asked == [] and not any(t in got for t in (TOKEN, "secret-org", "issues/7"))


def test_guard_items_looks_up_the_whole_record_at_once():
    hub = StubHub()
    got = _guarded(hub, [_ok(finding="acme/open#1"), _ok(finding="b/two#2", outcome="deferred", reason="c/three#3"), _ok(finding="C")])
    assert hub.asked == [["acme/open", "b/two", "c/three"]]
    assert got == [
        {"finding": "acme/open#1", "outcome": "fixed"},
        {"finding": PRIVATE_REF_TEXT, "outcome": "deferred", "reason": PRIVATE_REF_TEXT},
        {"finding": "C", "outcome": "fixed"},
    ]


def test_publisher_guard_withholds_only_the_items_that_needed_the_failed_lookup():
    hub = StubHub(down=True)
    got = _guarded(
        hub, [_ok(finding="acme/open#1"), _ok(finding="core/worker.py を直す"), _ok(outcome="deferred", reason="acme/open の件")]
    )
    assert got == [
        {"finding": None, "outcome": "fixed", "reason": None, "withheld": True},
        {"finding": "core/worker.py を直す", "outcome": "fixed"},
        {"finding": None, "outcome": "deferred", "reason": None, "withheld": True},
    ]
    assert len(hub.asked) == 1


def test_publisher_guard_does_not_ask_github_about_paths():
    hub = StubHub()
    got = _guarded(hub, [_ok(finding="core/worker.py を直す", outcome="deferred", reason="docs/internal-roadmap.md の件")])
    assert got == [{"finding": "core/worker.py を直す", "outcome": "deferred", "reason": f"{PRIVATE_REF_TEXT} の件"}]
    assert hub.asked == []


def test_tracked_path_knows_both_ends_of_files_but_not_vendored_repositories():
    class Repo:
        calls = 0

        def run_bytes(self, *args):
            self.calls += 1
            rows = [
                "100644 a 0\tplugins/ndf/src/core/worker.py",
                "100644 b 0\tvendor/org/repo/a.go",
                "160000 c 0\torg/sub",
                "100644 d 0\tREADME.md",
            ]
            return "\0".join([*rows, ""]).encode()

    repo = Repo()
    is_path = cr.tracked_path(repo)
    assert [n for n in ("core/worker.py", "plugins/ndf", "org/repo", "org/sub", "and/or") if is_path(n)] == [
        "core/worker.py",
        "plugins/ndf",
    ]
    assert repo.calls == 1


def test_tracked_path_knows_nothing_when_git_fails():
    class Broken:
        def run_bytes(self, *args):
            raise GitError("down")

    assert not cr.tracked_path(Broken())("core/worker.py")
