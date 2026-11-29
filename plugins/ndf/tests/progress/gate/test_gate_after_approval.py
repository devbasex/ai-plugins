"""承認の後に変わった対象: 文書だけならリリース承認ゲートを出し直さない（#3020）・承認で見た head を引く口（#2147）。"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from types import SimpleNamespace

import pytest

from ndf.core import route
from ndf.progress import gate, invoke, model, run
from ndf.progress.gate import asking, rechecking

pytestmark = pytest.mark.usefixtures("design_gate_in_the_design_stage")

BY = "human:reviewer"


def _approve(st, tid, q, head, key="k-release", value="approved", body=None):
    return gate.answer(st, tid, gate.Answer(q.id, value, "出してよい", BY, key, seen=gate.Target(head=head, body=body)))


# （提示した対象の「本番へ反映されるか」（None は提示した対象が無く分からない）・リリースのプランへ差し込む承認の head
# （None は文書だけの追加でも承認の head を繰り上げず、待ちへ戻す））
@pytest.mark.parametrize(
    ("production", "injected"), [(False, "h2"), (None, "h1"), (True, None)], ids=["not-production", "unknown", "production"]
)
def test_a_docs_only_range_after_the_release_approval_does_not_ask_again(st, new_table, release_question, flow, env, production, injected):
    tid = new_table()
    q = release_question(tid)
    if production is None:
        _approve(st, tid, q, "h1")
    else:
        shown = replace(q, target=gate.Target("h1", None, "o/r", q.pr, "main", production))  # 工程の対象の PR を見た回答
        gate.write_material(st.root, run.read(st, tid), shown)
        presentation = asking.read_presented(st.root, q).presentation
        seen = gate.Target(head="h1", presentation=presentation)
        gate.answer(st, tid, gate.Answer(q.id, "approved", "出してよい", BY, "k-release", seen=seen))
    moved = lambda q, **_: gate.Target(head="h2")  # noqa: E731
    why = gate.recheck(st, tid, moved, lambda seen, now: (seen, now) == ("h1", "h2"))
    if injected is None:
        assert why is not None and "対象が変わった" in why
        flow.turn(tid)  # 未了に戻した読み手役のステップを打ち直してから待つ（#4446）
        new = gate.waiting(run.read(st, tid))
        assert new is not None and new.id != q.id and new.gate == "release"
        # 質問を出し直した後は、前の承認の head を返さない
        assert gate.approved_head(run.read(st, tid), "release", st.root) is None
        return
    assert why is not None and "文書だけ" in why
    assert run.decide(run.read(st, tid)).action == run.Action.CONSUME
    # マージの側が照らす head は、出し直さずに進めた今の head
    assert gate.approved_head(run.read(st, tid), "release", st.root) == "h2"
    assert gate.approved_head(run.read(st, tid), "release") == "h1"
    # リリースのプランの `ndf ci merge --approved-head` へ差し込む値
    called = []
    spy = replace(env, invoker=lambda r, *a: called.append(r) or env.invoker(r, *a))
    flow.turn(tid, spy)
    got = invoke._fill_production_gate(route.templates()["release"], called[0])
    assert got["approved_head"] == injected


@pytest.mark.parametrize(("body", "docs"), [("b1", False), ("b2", True)], ids=["code-range", "changed-body"])
def test_a_range_with_code_or_a_changed_body_after_the_release_approval_asks_again(st, new_table, release_question, flow, body, docs):
    tid = new_table()
    old = release_question(tid)
    _approve(st, tid, old, "h1", body="b1")
    # 本文が変わっていれば、加わった範囲が文書だけでも出し直す
    why = gate.recheck(st, tid, lambda q, **_: gate.Target(head="h2", body=body), lambda seen, now: docs)
    assert why is not None and "対象が変わった" in why
    flow.turn(tid)  # 未了に戻した読み手役のステップを打ち直してから待つ（#4446）
    new = gate.waiting(run.read(st, tid))
    assert new is not None and new.id != old.id and new.gate == "release"


def test_the_design_gate_asks_again_even_for_docs_only(st, new_table, flow):
    tid = new_table()
    flow.turn(tid)
    q = gate.waiting(run.read(st, tid))
    _approve(st, tid, q, "h1")
    gate.recheck(st, tid, lambda q, **_: gate.Target(head="h2"), lambda seen, now: True)
    flow.turn(tid)
    assert gate.waiting(run.read(st, tid)) is not None


def _commit(repo, name, text):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    cmd = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", name]
    subprocess.run(cmd, check=True)
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def test_git_docs_only_splits_the_range_like_the_sprint_diff_and_needs_the_behavior_docs(repo):
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "project.json").write_text('{"docs": {"behavior": ["**/skills/**/*.md"]}}')
    base = _commit(repo, "src/a.py", "x = 1\n")
    doc = _commit(repo, "docs/a.md", "# a\n")
    skill = _commit(repo, "skills/s/SKILL.md", "# s\n")
    code = _commit(repo, "src/b.py", "y = 2\n")
    docs_only = gate.git_docs_only(repo)
    assert docs_only(base, doc) is True
    assert docs_only(doc, skill) is False  # 振る舞いを決める文書
    assert docs_only(skill, code) is False
    assert docs_only(code, base) is False  # 祖先でない
    assert docs_only("0" * 40, doc) is False  # 読めない
    # 振る舞いを決める文書の設定が無ければ、文書だけの範囲でも出し直す
    (repo / ".ndf" / "project.json").write_text("{}")
    _commit(repo, ".ndf/project.json", "{}")
    assert gate.git_docs_only(repo)(base, doc) is False


def test_git_docs_only_counts_the_old_name_of_code_renamed_to_markdown(repo):
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "project.json").write_text('{"docs": {"behavior": []}}')
    base = _commit(repo, "src/a.py", "x = 1\n")
    subprocess.run(["git", "-C", str(repo), "mv", "src/a.py", "src/a.md"], check=True)
    renamed = _commit(repo, "docs/a.md", "# a\n")
    assert gate.git_docs_only(repo)(base, renamed) is False


def test_the_approved_head_is_the_head_seen_by_the_last_release_answer(st, repo, new_table, capsys, release_question):
    tid = new_table()
    q = release_question(tid)
    assert gate.approved_head(run.read(st, tid), "release") is None
    _approve(st, tid, q, "h1")
    assert gate.approved_head(run.read(st, tid), "release") == "h1"
    assert gate.approved_head(run.read(st, tid), "design") == "d1"
    assert gate.main(["head", tid]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["metrics"]["head"] == "h1"


def test_there_is_no_approved_head_after_a_rejection(st, new_table, release_question):
    tid = new_table()
    _approve(st, tid, release_question(tid), "h1", value="rejected")
    assert gate.approved_head(run.read(st, tid), "release") is None
    assert model.gate_label("release")


def test_a_service_answer_that_is_not_counted_is_no_approval_even_after_a_human_one(st, new_table, release_question):
    # #3959 の決定 3: リリース承認ゲートの service:mvv の回答は承認にしない。前の人の承認へさかのぼらない
    tid = new_table()
    _approve(st, tid, release_question(tid), "h1")
    v = run.read(st, tid)
    payload = {"answer": "approved", "step": "release-gate", "kind": "listen", "notes": None, "by": model.MVV_SERVICE,
               "gate": "release", "gate_id": "x", "seen": {"head": "h2", "material_sha256": None}, model.MVV_KEY: {"holds": []}}  # fmt: skip
    run._write(st, tid, model.EventDraft(run.ANSWERED, run.CONDUCTOR, "デプロイ", reason="古い NDF", payload=payload, rev=v.rev))
    assert gate.approved_head(run.read(st, tid), "release") is None


# --- head ごとの承認資料と引き継ぎ（#3959。`seen_material`） -------------------------------------------------------


def _material(st, q, head, text="資料 A\n"):
    """head `head` の承認資料を置き、sha256 を返す（head が None なら更新前の名前 `<質問の id>.md`）。"""
    path = gate.material_path(st.root, replace(q, target=gate.Target(head)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return gate.material_sha256(path)


def _hub(head):
    return SimpleNamespace(
        pull=lambda n: SimpleNamespace(head_sha=head, body="本文", title="題", merged=False, head_ref="sprint/x", cross_repository=False)
    )


DOCS_ONLY = lambda seen, now: (seen, now) == ("hA", "hB")  # noqa: E731
CARRIED, MOVED = "文書だけ", "対象が変わった"

# （資料を置いた head（None は更新前の名前）・回答にハッシュを持つか・承認の後の変化・今の head・結果の文（None は対象が変わっていない）・
#   material_sha256 が読んだ資料の head（"old" は更新前の名前））
SEEN = {
    "docs-only-new-head-unseen": ("hA", True, None, "hB", CARRIED, ["hA"]),
    "docs-only-new-head-shown": ("hA", True, "shown", "hB", CARRIED, ["hA"]),
    "docs-only-old-name": (None, True, None, "hB", CARRIED, ["old"]),
    "docs-only-material-rewritten": ("hA", True, "rewrite", "hB", MOVED, ["hA"]),
    "docs-only-old-name-rewritten": (None, True, "rewrite", "hB", MOVED, ["old"]),
    "docs-only-material-gone": ("hA", True, "gone", "hB", MOVED, []),
    "same-head": ("hA", True, None, "hA", None, ["hA"]),
    "same-head-old-name-rewritten": (None, True, "rewrite", "hA", "承認資料の sha256", ["old"]),
    "no-hash-same-head": ("hA", False, None, "hA", None, []),
    "no-hash-moved-head": ("hA", False, None, "hC", "head の SHA", []),
}


@pytest.mark.parametrize("case", SEEN.values(), ids=SEEN.keys())
def test_the_recheck_compares_only_the_material_the_answerer_saw(st, repo, new_table, release_question, flow, monkeypatch, case):
    placed, hashed, change, now, expect, reads = case
    tid = new_table()
    q = release_question(tid)
    sha = _material(st, q, placed)
    seen = gate.Target(head="hA", material=sha if hashed else None)
    gate.answer(st, tid, gate.Answer(q.id, "approved", "出してよい", BY, "k-seen", seen=seen))
    path = gate.material_path(st.root, replace(q, target=gate.Target(placed)))
    if change == "shown":
        _material(st, q, "hB", "別の人が表示した資料 B\n")
    elif change == "rewrite":
        path.write_text("書き換えた資料\n", encoding="utf-8")
    elif change == "gone":
        path.unlink()
    read = []
    real = rechecking.material_sha256
    monkeypatch.setattr(rechecking, "material_sha256", lambda p: read.append(p.name) or real(p))
    why = gate.recheck(st, tid, gate.github_observe(repo, st.root, lambda: _hub(now)), DOCS_ONLY)
    assert why is None if expect is None else (why is not None and expect in why), why
    assert read == [f"{q.id}.md" if r == "old" else f"{q.id}-{r}.md" for r in reads]
    if expect == CARRIED:
        assert gate.approved_head(run.read(st, tid), "release", st.root) == "hB"
    if expect is not None and expect != CARRIED:
        flow.turn(tid)  # 未了に戻した読み手役のステップを打ち直してから待つ（#4446）
        assert gate.waiting(run.read(st, tid)) is not None
    if expect == "head の SHA":
        assert "sha256" not in why


@pytest.mark.parametrize(
    ("judged", "question_pr", "seen", "now", "kept"),
    [
        (5, 5, "h1", "h1", True),
        # 同じコミットを指す別の PR へ承認の対象が変わった。head が同じでも、判定した PR が違えば人へ改めて質問する
        (5, 6, "h1", "h1", False),
        (None, 5, "h1", "h1", False),
        (5, None, "h1", "h1", False),
        (True, 1, "h1", "h1", False),
        (5, 5, "h1", "h2", False),
        (5, 5, None, "h1", False),
        (5, 5, "h1", None, False),
    ],
)
def test_a_service_answer_needs_both_the_judged_pr_and_head_to_match(judged, question_pr, seen, now, kept):
    # #3959: MVV 判定で設計承認ゲートを省いた回答は、判定した PR の番号と head の両方が今の質問と同じときだけ読む
    q = gate.Question("q", "t", "設計", "design-gate", "design", ("approved",), question_pr)
    payload = {"by": model.MVV_SERVICE, model.MVV_KEY: {"pr": judged, "head": seen}}
    got = rechecking._judged_elsewhere(payload, q, gate.Target(head=seen), gate.Target(head=now))
    assert (got is None) is kept
