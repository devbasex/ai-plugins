"""scripts/classify_page_role.py の採点と primary の選び方を、ブラウザを起動せずに確かめる。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from unittest.mock import MagicMock

import classify_page_role
import pytest

_PLAN_SKELETON = Path(__file__).resolve().parents[2] / "playwright-planning" / "scripts" / "plan_skeleton.py"

# form 要素の中に入力欄 3 つとボタン 1 つ。h1 は無い
JOIN_ROLES = {"textbox": 3, "button": 1, "form": 1}


def scores(roles: dict[str, int], url: str) -> dict[str, float]:
    return {s.role: s.score for s in classify_page_role._score_from_dom(roles, url)}


@pytest.fixture
def classify(monkeypatch: pytest.MonkeyPatch):
    """ブラウザを、role の集計とラベルの有無だけを返す偽物に替えて classify を呼ぶ。"""

    def run(url: str, roles: dict[str, int], labels: tuple[str, ...] = ()) -> dict:
        page = MagicMock()
        page.goto.return_value.status = 200
        page.evaluate.return_value = roles
        page.get_by_label.side_effect = lambda pat: MagicMock(count=lambda: sum(bool(pat.search(text)) for text in labels))
        sync_playwright = MagicMock()
        browser = sync_playwright.return_value.__enter__.return_value.chromium.launch.return_value
        browser.new_context.return_value.new_page.return_value = page
        monkeypatch.setattr(classify_page_role, "sync_playwright", sync_playwright)
        return classify_page_role.classify(url)

    return run


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("/items?q=shoes", {"search": 1.0}),
        ("/items?query=shoes", {"search": 1.0}),
        ("/items?page=2&q=shoes", {"search": 1.0}),
        ("/items?q=", {"search": 1.0}),
        ("/items?faq=1", {}),
        # path とクエリの両方が当たっても、1 つの規則は 1 回だけ数える
        ("/search?q=shoes", {"search": 1.0}),
        # path の規則は、クエリの有無と中身に左右されない
        ("/cart?ref=1", {"cart": 1.5}),
        ("/items?next=/login", {}),
        ("/items?/login=1", {}),
        ("/items", {}),
        ("", {"lp": 1.0}),
    ],
)
def test_url_score(target: str, expected: dict[str, float]):
    assert scores({}, f"https://example.com{target}") == expected


@pytest.mark.parametrize(
    ("roles", "expected"),
    [
        ({"textbox": 2, "button": 1}, {"auth": 0.5}),
        (JOIN_ROLES, {"form": 1.0, "auth": 0.5}),
        ({"row": 5, "listitem": 5}, {"list": 2.5}),
        ({"row": 4, "listitem": 4, "article": 2}, {}),
        ({"searchbox": 1}, {"search": 1.5}),
        ({"dialog": 1}, {"modal": 1.5}),
        ({"heading_1": 1, "button": 1}, {"item": 0.7}),
    ],
)
def test_dom_score(roles: dict[str, int], expected: dict[str, float]):
    assert scores(roles, "https://example.com/join") == expected


def test_dom_and_url_scores_are_summed_and_sorted():
    signals = classify_page_role._score_from_dom(JOIN_ROLES, "https://example.com/login")
    assert [(s.role, s.score) for s in signals] == [("auth", 2.0), ("form", 1.0)]


def test_login_labels_promote_existing_auth_to_primary(classify):
    result = classify("https://example.com/join", JOIN_ROLES, ("Email", "Password"))
    assert (result["primary_role"], result["primary_score"]) == ("auth", 1.5)
    assert [(a["role"], a["score"]) for a in result["alternates"]] == [("form", 1.0)]


def test_login_labels_do_not_outrank_higher_score_when_auth_is_new(classify):
    result = classify("https://example.com/items", {"row": 5, "listitem": 5}, ("Email", "Password"))
    assert (result["primary_role"], result["primary_score"]) == ("list", 2.5)
    assert [(a["role"], a["score"]) for a in result["alternates"]] == [("auth", 2.0)]


def test_email_label_alone_does_not_add_auth_score(classify):
    result = classify("https://example.com/join", JOIN_ROLES, ("Email",))
    assert (result["primary_role"], result["primary_score"]) == ("form", 1.0)


def test_result_shape(classify):
    assert classify("https://example.com/join", JOIN_ROLES, ("Email", "Password")) == {
        "url": "https://example.com/join",
        "status": 200,
        "primary_role": "auth",
        "primary_score": 1.5,
        "primary_evidence": ["textbox×3 + button", "Email + Password label 検出"],
        "alternates": [{"role": "form", "score": 1.0, "evidence": ["textbox×3 + form"]}],
        "role_counts": JOIN_ROLES,
    }


def test_join_classification_is_accepted_by_plan_skeleton(classify, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    spec = importlib.util.spec_from_file_location("plan_skeleton", _PLAN_SKELETON)
    plan_skeleton = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plan_skeleton)
    path = tmp_path / "classifications.json"
    path.write_text(json.dumps([classify("https://example.com/join", JOIN_ROLES, ("Email", "Password"))]), encoding="utf-8")

    assert plan_skeleton.main(["--classification", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["role"] == "auth"
