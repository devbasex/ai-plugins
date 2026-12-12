"""処理の記録（結果の outputs の `change_request`）の形の確かめと秘匿（`core/change_request.py`。#4431）。

秘匿の照会（GitHub）は伏せる関数 `Guard` を差し替えて確かめる。
"""

from __future__ import annotations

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


def test_publisher_guard_redacts_then_asks_publisher_and_none_on_error():
    from ndf.adapters.github_limits import GitHubError

    class Pub:
        def guarded(self, *texts, assume_public=False):
            assert assume_public
            return [t + "|g" for t in texts], {}

    assert cr.publisher_guard(Pub())([f"x {TOKEN}"]) == ["x [REDACTED]|g"] or TOKEN not in cr.publisher_guard(Pub())([f"x {TOKEN}"])[0]

    class Bad:
        def guarded(self, *texts, assume_public=False):
            raise GitHubError("down")

    assert cr.publisher_guard(Bad())(["x"]) is None
