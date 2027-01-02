"""`ndf discover`（課題発見。#6576）: 4 つの観点で調べ、根拠のそろった問題だけを起票し、そろわない候補を理由とともに報告に載せる。
開いた Issue・「やらない」で閉じた Issue と同じ問題を起票せず、1 回の起票の数・秒・費用の上限で止まり、公開リポジトリではセキュリティの弱点を
公開の Issue に書かない。外の口（git・AI・GitHub）は偽物に差し替える。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import httpx
import pytest
from ndf.adapters import github
from ndf.domains.queue import discover_cli as dc
from ndf.domains.queue import discover_materials as dm
from ndf.domains.queue import discover_run as dr
from ndf.domains.run import criteria_marks, discovered, remeasure, report
from ndf.domains.run.ai import Failed
from ndf.domains.run.spend import Spend


def cand(title: str = "CI の lint が毎回依存を入れ直す", **more: Any) -> dict[str, Any]:
    """そろった候補。`more` で項目を差し替える。"""
    base = {
        "title": title,
        "body": "lint のジョブが毎回依存を入れ直し、1 回 4 分かかる",
        "grounds": [{"kind": "file_line", "text": ".github/workflows/ci.yml:41 で毎回 uv sync"}],
        "mvv": [{"item": "Value 5", "how": "CI の待ちが減る"}],
        "outlook": "1 回 4 分 → 1 分",
        "paths": [".github/workflows/ci.yml"],
        "axes": {"U": "開発者", "I": "CI だけ", "A": "無し", "S": "変わらない"},
        "key": title,
        "security": False,
        "improvement": False,
        "remeasure": None,
    }
    return {**base, **more}


def holds(index: int, **more: Any) -> dict[str, Any]:
    return {"index": index, "verdict": dr.HOLDS, "issue": None, "reason": "ci.yml:41 に uv sync がある", "security": False, **more}


class Outside:
    """偽の外の口。`found` は観点ごとに調べる AI が返す候補、`verdicts` は確かめる AI の判定（無ければすべて成り立つ）。"""

    def __init__(self, found: Optional[Mapping[str, list[dict[str, Any]]]] = None) -> None:
        self.found = dict(found or {})
        self.verdicts: Optional[list[dict[str, Any]]] = None
        self.files = {".github/workflows/ci.yml": 50, "src/app.py": 10}
        self.place_files = {".github": [".github/workflows/ci.yml"], "src": ["src/app.py", "src/b.py"]}
        self.rows: list[dict[str, Any]] = []
        self.is_public: Any = True
        self.filed: list[tuple[str, str]] = []
        self.private: list[dict[str, Any]] = []
        self.looked: list[tuple[str, str]] = []
        self.shown: list[list[str]] = []  # 調べる AI に渡った変更ファイルの一覧（呼んだ順）
        self.checked: list[dict[str, Any]] = []
        self.check_seconds: Optional[float] = None
        self.usd = 0.0
        self.since: dict[str, Optional[str]] = {}
        self.phase: Optional[str] = "initial"
        self.accountability: list[dict[str, Any]] = []
        self.conditions: list[list[str]] = []
        self.given: dict[str, str] = {}  # 観点 → 調べる AI に渡った材料
        self.week_rows: list[dict[str, Any]] = []  # 週ごとの MVV の数値と前の週との差（`report.per_week`）
        self.counted: Any = []  # 起票した Issue の観点ごとの数（例外なら読めない）

    def ref(self, number: int) -> str:
        return f"#{number}"

    def places(self) -> list[str]:
        return sorted(self.place_files)

    def head(self) -> str:
        return "c2"

    def changed(self, place: str, since: Optional[str]) -> list[str]:
        self.since[place] = since
        return [] if since == "c2" else list(self.place_files[place])

    def has_line(self, path: str, line: int) -> bool:
        return path in self.files and 1 <= line <= self.files[path]

    def mvv_items(self) -> Optional[set[str]]:
        return dr.mvv_items("## Value\n\n1. **人の判断**\n2. **安く**\n5. **速く**\n")

    def environments(self) -> list[str]:
        return ["nd-factory"]

    def materials(self, aspect: str, seconds: float) -> str:
        return f"{aspect} の材料"

    def weeks(self) -> list[dict[str, Any]]:
        return list(self.week_rows)

    def counts(self) -> list[dict[str, Any]]:
        if isinstance(self.counted, Exception):
            raise self.counted
        return list(self.counted)

    def look(self, aspect: str, place: str, changed: Sequence[str], materials: str, seconds: float) -> tuple[list[dict[str, Any]], Spend]:
        self.looked.append((aspect, place))
        self.shown.append(list(changed))
        self.given[aspect] = materials
        return [dict(c) for c in self.found.get(aspect, [])], Spend(self.usd)

    def check(
        self, candidates: Sequence[Mapping[str, Any]], known: Sequence[Mapping[str, Any]], seconds: float
    ) -> tuple[list[dict[str, Any]], Spend]:
        self.checked = [dict(c) for c in candidates]
        self.check_seconds = seconds
        verdicts = self.verdicts if self.verdicts is not None else [holds(c["index"]) for c in candidates]
        return verdicts, Spend(self.usd)

    def marked(self) -> list[dict[str, Any]]:
        """開いた Issue と「やらない」で閉じた Issue（GitHub が絞って返す。完了で閉じた Issue は渡さない）。"""
        opened = [r for r in self.rows if r["state"] == "open"]
        closed = [r for r in self.rows if r["state"] == "closed" and r["state_reason"] == "not_planned"]
        return [*dr.marked_rows(opened, dr.OPEN), *dr.marked_rows(closed, dr.NOT_PLANNED)]

    def public(self) -> bool:
        if isinstance(self.is_public, Exception):
            raise self.is_public
        return bool(self.is_public)

    def rules(self) -> tuple[Optional[str], list[dict[str, Any]]]:
        return self.phase, self.accountability

    def file(self, title: str, body: str, conditions: Sequence[str]) -> int:
        self.filed.append((title, body))
        self.conditions.append(list(conditions))
        return 100 + len(self.filed)

    def private_keys(self) -> frozenset[str]:
        return frozenset(c["key"] for c in self.private)

    def keep_private(self, candidate: Mapping[str, Any]) -> None:
        self.private.append(dict(candidate))


def budget(count: int = 3, seconds: float = 1800, usd: float = 5, ticks: Optional[list[float]] = None) -> dr.Budget:
    clock = iter(ticks) if ticks is not None else None
    return dr.Budget(count, seconds, usd, (lambda: next(clock)) if clock is not None else (lambda: 0.0))


def run(
    folder: Path, outside: Outside, aspects: Sequence[str] = tuple(dr.ASPECTS), by: str = "human", got: Optional[dr.Budget] = None,
    place: Optional[str] = None,
) -> dict[str, Any]:  # fmt: skip
    return dr.discover(folder, outside, aspects, place, by, got or budget())


def _row(number: int, key: str, state: str = "open", reason: Optional[str] = None, title: str = "前の問題") -> dict[str, Any]:
    return {"number": number, "title": title, "state": state, "state_reason": reason, "body": f"本文\n\n{dr.MARK.format(key=key)}\n"}


# --- 4 つの観点と、そろわない候補 ----------------------------------


def test_人が呼ぶと_4_つの観点で調べ_根拠のそろった問題だけを起票し_そろわない候補は理由とともに報告に載る(tmp_path: Path) -> None:
    outside = Outside({
        "development": [cand()],
        "design": [cand("根拠の無い候補", grounds=[])],
        "bug": [cand("行の無い根拠", grounds=[{"kind": "file_line", "text": "src/app.py:999"}])],
        "nonfunctional": [
            cand("MVV の無い候補", mvv=[]),
            cand("MVV に無い項目", mvv=[{"item": "Value 99", "how": "効く"}]),
            cand("見込みの無い候補", outlook=" "),
        ],
    })  # fmt: skip
    got = run(tmp_path, outside)
    assert [a for a, _p in outside.looked] == list(dr.ASPECTS)  # 4 つの観点を全部調べる
    assert [t for t, _b in outside.filed] == ["課題発見: CI の lint が毎回依存を入れ直す"]
    body = outside.filed[0][1]
    assert ".github/workflows/ci.yml:41" in body and "Value 5" in body and "1 回 4 分 → 1 分" in body and "<!-- ndf-discover key=" in body
    dropped = {d["title"]: d["reason"] for d in got["metrics"]["discover"]["dropped"]}
    assert dropped == {
        "根拠の無い候補": dr.NO_EVIDENCE,
        "行の無い根拠": f"{dr.NO_EVIDENCE}（src/app.py:999 が無い）",
        "MVV の無い候補": dr.NO_MVV,
        "MVV に無い項目": dr.NO_MVV,
        "見込みの無い候補": dr.NO_OUTLOOK,
    }
    assert [c["title"] for c in outside.checked] == ["CI の lint が毎回依存を入れ直す"]  # そろった候補だけを確かめる
    assert "起票 1（#101）・落とした 5（根拠が無い 2・MVV の項目が無い 2・見込みが無い 1）" in got["summary"]


def test_確かめで成り立たない候補と判定の無い候補は起票しない(tmp_path: Path) -> None:
    outside = Outside({"bug": [cand("a"), cand("b"), cand("c")]})
    outside.verdicts = [holds(0), {**holds(1), "verdict": dr.REFUTES, "reason": "行に無い"}]
    got = run(tmp_path, outside, ["bug"])
    assert [t for t, _b in outside.filed] == ["課題発見: a"]
    assert [(d["title"], d["reason"]) for d in got["metrics"]["discover"]["dropped"]] == [("b", dr.REFUTED), ("c", dr.REFUTED)]


def test_成り立った割合と秒と費用を結果と_1_行に出し_確かめた候補が無ければ割合を出さない(tmp_path: Path) -> None:
    outside = Outside({"bug": [cand("a"), cand("b"), cand("c"), cand("根拠の無い候補", grounds=[])]})
    outside.verdicts = [holds(0), holds(1), {**holds(2), "verdict": dr.REFUTES}]
    outside.usd = 0.75
    got = run(tmp_path, outside, ["bug"], got=budget(count=1, ticks=[0, 0, 0, 0, 12.5]))
    discovered = got["metrics"]["discover"]
    # 根拠の無い候補は確かめに渡らないので数えず、起票の数の上限で落とした b は成り立ったに数える
    assert (discovered["filed"], discovered["checked"], discovered["held"]) == ([101], 3, 2)
    assert "確かめで成り立った 2/3（67%）・12.5 秒・1.50 USD" in got["summary"]
    empty = run(tmp_path, Outside(), ["bug"], place="src")
    assert empty["metrics"]["discover"]["checked"] == 0 and "成り立った" not in empty["summary"]


def test_差分の最も大きい場所を調べ_差分の無い観点は_AI_を呼ばない(tmp_path: Path) -> None:
    outside = Outside({"bug": [cand()]})
    run(tmp_path, outside, ["bug"])
    assert outside.looked == [("bug", "src")]  # 2 ファイル変わった src を選ぶ
    saved = json.loads((tmp_path / dr.RECORD).read_text(encoding="utf-8"))
    assert saved["places"]["bug:src"]["commit"] == "c2"  # 調べたコミットを残す
    saved["places"][f"bug:{'.github'}"] = {"commit": "c2", "at": saved["at"]}
    (tmp_path / dr.RECORD).write_text(json.dumps(saved), encoding="utf-8")
    outside.looked = []
    got = run(tmp_path, outside, ["bug"])
    assert outside.looked == [] and "調べる所が無い" in got["summary"]


def test_初回でも文書の最も多い場所でなく_設計のほかの観点はコードのある場所を調べる(tmp_path: Path) -> None:
    outside = Outside()
    outside.place_files = {
        "docs": [f"docs/{n}.md" for n in range(5)] + ["docs/terms/a.json"],
        "docs/app/detail/api.md": ["src/api.py", "src/db.py", "docs/app/fragments/detail/api/00100.md"],
    }
    run(tmp_path, outside)
    assert dict(outside.looked) == {
        "design": "docs",  # 設計は文書も数える
        "bug": "docs/app/detail/api.md",
        "nonfunctional": "docs/app/detail/api.md",
        "development": "docs/app/detail/api.md",
    }


class Moving(Outside):
    """コミットが進む偽の外の口。`diffs` は調べたコミット → そこからの差分。"""

    def __init__(self, files: Sequence[str]) -> None:
        super().__init__()
        self.place_files = {"src": list(files)}
        self.commit = "c1"
        self.diffs: dict[str, list[str]] = {}

    def head(self) -> str:
        return self.commit

    def changed(self, place: str, since: Optional[str]) -> list[str]:
        return list(self.place_files[place]) if since is None else list(self.diffs.get(since, []))


def _rest(got: Mapping[str, Any]) -> list[int]:
    return [row["rest"] for row in got["metrics"]["discover"]["looked"]]


@pytest.mark.parametrize("place", [None, "src"])
def test_200_件を超えた場所は_渡さなかったファイルを次の回に先に渡し_渡し終えた後は差分だけを渡す(
    tmp_path: Path, place: Optional[str]
) -> None:
    names = [f"src/{n:03}.py" for n in range(250)]
    outside = Moving(names)
    assert _rest(run(tmp_path, outside, ["bug"], place=place)) == [50]
    outside.commit, outside.diffs = "c2", {"c1": ["src/000.py", "src/249.py"]}
    outside.place_files["src"].remove("src/240.py")  # 残りのうち消えたファイルは渡さない
    assert _rest(run(tmp_path, outside, ["bug"], place=place)) == [0]
    outside.commit, outside.diffs = "c3", {"c1": names, "c2": ["src/001.py"]}
    run(tmp_path, outside, ["bug"])
    left = [n for n in names[200:] if n != "src/240.py"]
    assert outside.shown == [names[:200], [*left, "src/000.py"], ["src/001.py"]]


def test_残りが_200_件を超える間は_全部を渡し終えるまで調べ続ける(tmp_path: Path) -> None:
    names = [f"src/{n:03}.py" for n in range(450)]
    outside = Moving(names)
    assert [_rest(run(tmp_path, outside, ["bug"])) for _ in range(4)] == [[250], [50], [0], []]
    assert [p for shown in outside.shown for p in shown] == names


@pytest.mark.parametrize("count", [1, 200])
def test_200_件以下の場所は_1_回で全部を渡し_次の回に残さない(tmp_path: Path, count: int) -> None:
    outside = Moving([f"src/{n:03}.py" for n in range(count)])
    assert _rest(run(tmp_path, outside, ["bug"])) == [0]
    saved = json.loads((tmp_path / dr.RECORD).read_text(encoding="utf-8"))
    assert saved["places"]["bug:src"] == {"commit": "c1", "at": saved["at"]}
    run(tmp_path, outside, ["bug"])
    assert outside.shown == [outside.place_files["src"]]
    run(tmp_path, outside, ["bug"], place="src")  # 人が絞った場所は、残りが無ければ場所の全部を渡す
    assert outside.shown[-1] == outside.place_files["src"]


def _repo(tmp_path: Path, files: Mapping[str, str]) -> Path:
    repo = tmp_path / "repo"
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    git_sandbox.sh(repo, "init", "-q", "-b", "main", identity=True)
    git_sandbox.sh(repo, "add", "-A", identity=True)
    git_sandbox.sh(repo, "commit", "-q", "-m", "base", identity=True)
    return repo


def test_場所は詳細設計書の_covers_による機能のユニットで_受け持たれないファイルは根の直下のディレクトリになる(tmp_path: Path) -> None:
    head = '---\ncovers:\n  - "src/api/**"\n---\n# API\n'
    repo = _repo(
        tmp_path,
        {
            "docs/app/fragments/detail/api/00100.md": head,
            "docs/app/fragments/design/00100.md": "# 設計\n",
            "src/api/route.py": "x = 1\n",
            "src/cli.py": "x = 1\n",
            ".github/workflows/ci.yml": "on: push\n",
            "README.md": "# r\n",
        },
    )
    outside = dr.RealOutside(repo)
    assert outside.places() == [".", ".github", "docs", "docs/app/detail/api.md", "src"]
    assert outside.changed("docs/app/detail/api.md", None) == ["docs/app/fragments/detail/api/00100.md", "src/api/route.py"]
    assert outside.changed("src", None) == ["src/cli.py"]  # 機能のユニットが受け持つファイルは入れない


def test_covers_の無いリポジトリでは場所が根の直下のディレクトリになる(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# a\n", "src/app.py": "x = 1\n", "README.md": "# r\n"})
    outside = dr.RealOutside(repo)
    assert outside.places() == [".", "docs", "src"]
    assert outside.changed("src", None) == ["src/app.py"]
    assert outside.changed("src", outside.head()) == []  # 調べたコミットから差分が無い


# --- 改善の測り直し（#6713） ----------------------------------

FASTER = {
    "metric": "ndf run --report の lead_seconds_median（直近の 1 週）",
    "value": "3600 秒",
    "environment": "nd-factory",
}


def _filed_criteria(outside: Outside) -> list[str]:
    return criteria_marks.open_criteria(outside.filed[0][1])


@pytest.mark.parametrize(
    "body",
    [
        "lint が遅い",
        "lint が遅い\n\n## 受け入れ条件\n\n- [ ] 依存を入れ直さない\n\n## 補足\n\n無し\n",
    ],
)
def test_起票した改善の受け入れ条件に_測り直す日数と数値を書いた_check_の行が付く(tmp_path: Path, body: str) -> None:
    outside = Outside({"development": [cand(body=body, improvement=True, remeasure=FASTER)]})
    run(tmp_path, outside, ["development"])
    work, row = _filed_criteria(outside)  # 直すことの条件も残り、測り直しだけの Issue にしない
    assert not remeasure.is_remeasure(work)
    assert row.startswith("check: nd-factory: リリースから 14 日後に、")
    assert FASTER["metric"] in row and FASTER["value"] in row


@pytest.mark.parametrize(("aspect", "improvement"), [("development", False), ("bug", True)])
def test_不具合の直しには測り直しの行を付けない(tmp_path: Path, aspect: str, improvement: bool) -> None:
    outside = Outside({aspect: [cand(improvement=improvement, remeasure=FASTER)]})
    run(tmp_path, outside, [aspect])
    assert len(outside.filed) == 1 and "check:" not in outside.filed[0][1]


@pytest.mark.parametrize(
    "asked",
    [
        None,
        {**FASTER, "metric": " "},
        {**FASTER, "value": ""},
        {**FASTER, "environment": "local-dev", "metric": ""},
    ],
)
def test_測り直す数値の無い改善は起票しない(tmp_path: Path, asked: Optional[dict[str, str]]) -> None:
    outside = Outside({"development": [cand(improvement=True, remeasure=asked)]})
    got = run(tmp_path, outside, ["development"])
    assert outside.filed == [] and got["metrics"]["discover"]["dropped"][0]["reason"] == dr.NO_METRIC


@pytest.mark.parametrize("environment", ["local-dev", "名前: 無し", ""])
def test_設定に無い環境の改善には_check_の行を書かず_マージの前に測る条件を付ける(tmp_path: Path, environment: str) -> None:
    outside = Outside({"development": [cand(improvement=True, remeasure={**FASTER, "environment": environment})]})
    run(tmp_path, outside, ["development"])
    body = outside.filed[0][1]
    _work, row = _filed_criteria(outside)
    assert "check:" not in body and not remeasure.is_remeasure(row)
    assert row.startswith("マージの前に、`ndf run` の作業場所で ") and FASTER["metric"] in row and FASTER["value"] in row


# --- 重複 ----------------------------------


def test_開いた_Issue_とキーが同じ候補は起票しない(tmp_path: Path) -> None:
    outside = Outside({"development": [cand()]})
    outside.rows = [_row(50, dr.key_of({**cand(), "aspect": "development"}))]
    got = run(tmp_path, outside, ["development"])
    assert outside.filed == [] and outside.checked == []
    assert got["metrics"]["discover"]["dropped"][0]["reason"] == f"{dr.DUPLICATE}（#50）"


def test_やらないで閉じた_Issue_とキーが同じ候補は_再検討条件に当たると理由つきで判定されたときだけ起票する(tmp_path: Path) -> None:
    key = dr.key_of({**cand(), "aspect": "development"})
    outside = Outside({"development": [cand()]})
    outside.rows = [_row(60, key, "closed", "not_planned")]
    got = run(tmp_path, outside, ["development"])  # 確かめる AI が成り立つとだけ言っても、同じ問題なので起票しない
    assert outside.filed == [] and outside.checked[0]["closed_same"] == 60
    assert got["metrics"]["discover"]["dropped"][0]["reason"] == f"{dr.DUPLICATE}（#60）"
    outside.verdicts = [{**holds(0), "verdict": dr.RECONSIDER, "issue": 60, "reason": " "}]
    run(tmp_path, outside, ["development"], place="src")
    assert outside.filed == []  # 理由の無い再検討は通さない
    outside.verdicts = [{**holds(0), "verdict": dr.RECONSIDER, "issue": 60, "reason": "依存のバージョンが変わり、再検討条件に当たる"}]
    run(tmp_path, outside, ["development"], place="src")
    assert len(outside.filed) == 1 and "#60 の再検討条件に当たる" in outside.filed[0][1]


def test_言い換えの重複は確かめる_AI_の判定で落とし_完了で閉じた_Issue_は照らさない(tmp_path: Path) -> None:
    key = dr.key_of({**cand(), "aspect": "development"})
    outside = Outside({"development": [cand(), cand("別の言い方", key="other")]})
    outside.rows = [_row(70, key, "closed", "completed")]  # 完了で閉じた不具合の再発は起票する
    outside.verdicts = [holds(0), {**holds(1), "verdict": dr.SAME, "issue": 80}]
    got = run(tmp_path, outside, ["development"])
    assert [t for t, _b in outside.filed] == ["課題発見: CI の lint が毎回依存を入れ直す"]
    assert got["metrics"]["discover"]["dropped"] == [{"aspect": "development", "title": "別の言い方", "reason": f"{dr.DUPLICATE}（#80）"}]
    assert outside.marked() == []


# --- 上限 ----------------------------------


def test_起票の数の上限で止まり_残りは上限を超えたで落とす(tmp_path: Path) -> None:
    outside = Outside({"bug": [cand("a"), cand("b"), cand("c")]})
    got = run(tmp_path, outside, ["bug"], got=budget(count=2))
    assert [t for t, _b in outside.filed] == ["課題発見: a", "課題発見: b"]
    assert got["metrics"]["discover"]["dropped"] == [{"aspect": "bug", "title": "c", "reason": f"{dr.OVER_LIMIT}（起票の数 2 件）"}]


def test_秒の上限に当たると先の観点を調べず_それまでの候補だけを確かめる(tmp_path: Path) -> None:
    outside = Outside({"design": [cand("a")], "bug": [cand("b")]})
    # 始め 0 秒・設計の前 10 秒・設計の残り 10 秒・不具合の前 2000 秒（上限 1800）・確かめの前 2000 秒・終わり
    got = run(tmp_path, outside, ["design", "bug"], got=budget(ticks=[0, 10, 10, 2000, 2000, 2000, 2000]))
    assert outside.looked == [("design", "src")]
    discovered = got["metrics"]["discover"]
    assert discovered["errors"] == ["不具合 を調べない（上限を超えた: 秒の上限 1800 秒）"]
    assert [c["title"] for c in outside.checked] == ["a"]  # 調べ終えた設計の候補は確かめる AI に渡す
    assert outside.check_seconds == 1800 / len(dr.ASPECTS)  # 秒を越えていても、確かめには観点 1 つ分の秒を残す
    assert [t for t, _b in outside.filed] == ["課題発見: a"] and discovered["dropped"] == []


def test_費用の上限に当たると次の_AI_を呼ばない(tmp_path: Path) -> None:
    outside = Outside({"design": [cand("a")], "bug": [cand("b")]})
    outside.usd = 3.0
    got = run(tmp_path, outside, ["design", "bug"], got=budget(usd=5))
    assert len(outside.looked) == 2 and outside.checked == []  # 2 回で 6 USD。確かめる AI は呼ばない
    assert {d["reason"] for d in got["metrics"]["discover"]["dropped"]} == {f"{dr.OVER_LIMIT}（費用の上限 5 USD。確かめていない）"}
    assert got["metrics"]["discover"]["usd"] == 6.0


def test_調べる_AI_が失敗しても_ほかの観点を続ける(tmp_path: Path) -> None:
    class Failing(Outside):
        def look(
            self, aspect: str, place: str, changed: Sequence[str], materials: str, seconds: float
        ) -> tuple[list[dict[str, Any]], Spend]:
            if aspect == "design":
                raise Failed("回答が無い", spent=Spend(0.5))
            return super().look(aspect, place, changed, materials, seconds)

    outside = Failing({"bug": [cand()]})
    got = run(tmp_path, outside, ["design", "bug"])
    assert len(outside.filed) == 1 and "設計 × src を調べられない: 回答が無い" in got["metrics"]["discover"]["errors"]


def test_GitHub_の_Issue_を読めなければ調べる_AI_を呼ばずに止まり_起票の無かった回として記録を進める(tmp_path: Path) -> None:
    class Unreadable(Outside):
        def marked(self) -> list[dict[str, Any]]:
            raise github.GitHubError("HTTP 401")

    outside = Unreadable({"design": [cand()]})
    got = run(tmp_path, outside, ["design"], by="plan")
    assert outside.looked == [] and outside.checked == [] and outside.filed == []  # 費用の掛かる AI を呼ばない
    body = got["metrics"]["discover"]
    assert body["errors"] == ["Issue を読めないので調べない（GitHubError: HTTP 401）"] and body["usd"] == 0
    assert "止まった所: Issue を読めない" in got["summary"]
    saved = dr.read_discover_record(tmp_path)
    assert (saved["empty"], saved["turn"], saved["places"]) == (1, 0, {}) and saved["at"]  # 間隔は延び、観点の順と場所は進めない


# --- 回の記録（呼ぶ時期の材料） ----------------------------------


def test_起票の無かった回が続くと数え_起票があれば戻し_計画からの呼び出しは観点を順に回す(tmp_path: Path) -> None:
    outside = Outside()
    assert dr.plan_aspect(dr.read_discover_record(tmp_path)) == "design"
    run(tmp_path, outside, ["design"], by="plan")
    run(tmp_path, outside, ["bug"], by="human")  # 人の呼び出しは順を進めないが、前回の時刻は進める
    saved = dr.read_discover_record(tmp_path)
    assert (saved["empty"], saved["turn"], saved["by"]) == (2, 1, "human") and saved["at"]
    assert dr.plan_aspect(saved) == "bug"
    outside.found = {"bug": [cand()]}
    run(tmp_path, outside, ["bug"], by="plan", place="src")
    assert dr.read_discover_record(tmp_path)["empty"] == 0


# --- セキュリティ ----------------------------------


@pytest.mark.parametrize("flag", ["look", "check"])
def test_公開リポジトリではセキュリティの弱点を公開の_Issue_に書かず_非公開で残して件数だけを出す(tmp_path: Path, flag: str) -> None:
    secret = cand("トークンがログに出る", key="token-log", security=flag == "look")
    outside = Outside({"bug": [secret, cand()]})
    outside.verdicts = [holds(0, security=flag == "check"), holds(1)]
    got = run(tmp_path, outside, ["bug"])
    assert [t for t, _b in outside.filed] == ["課題発見: CI の lint が毎回依存を入れ直す"]
    assert [p["title"] for p in outside.private] == ["トークンがログに出る"]
    assert got["metrics"]["discover"]["private"] == 1 and "非公開で残した 1" in got["summary"]
    assert "トークン" not in json.dumps(got, ensure_ascii=False)  # 結果（--status と知らせの元）に中身を出さない


def test_公開範囲を読めなければ公開として扱い_非公開のリポジトリでは_Issue_にする(tmp_path: Path) -> None:
    outside = Outside({"bug": [cand(security=True)]})
    outside.is_public = github.GitHubError("読めない")
    run(tmp_path, outside, ["bug"])
    assert outside.filed == [] and len(outside.private) == 1
    outside = Outside({"bug": [cand(security=True)]})
    outside.is_public = False
    run(tmp_path, outside, ["bug"], place="src")
    assert len(outside.filed) == 1


def test_公開リポジトリの弱点はセキュリティアドバイザリーの下書きに起票と同じ本文で書く(tmp_path: Path) -> None:
    outside = Outside({"bug": [cand("トークンがログに出る", key="token-log", security=True)]})
    run(tmp_path, outside, ["bug"])
    payload = dr.advisory_payload(outside.private[0])
    assert payload["summary"] == "課題発見: トークンがログに出る"
    assert ".github/workflows/ci.yml:41" in payload["description"] and "<!-- ndf-discover key=" in payload["description"]


class Advisories:
    """偽の GitHub のセキュリティアドバイザリー。`status` が 200 でなければ、読み書きをその状態で断る。"""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.rows: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/o/r/security-advisories"
        if self.status != 200:
            return httpx.Response(self.status, json={"message": "断る"})
        if request.method == "POST":
            self.rows.append({**json.loads(request.content), "state": "draft"})
            return httpx.Response(201, json=self.rows[-1])
        found = [r for r in self.rows if r["state"] == request.url.params["state"]]
        at = int(request.url.params.get("after", "0"))  # 1 ページ 1 件で、続きは Link のカーソルで送る
        more = {"link": f'<{request.url.copy_merge_params({"after": str(at + 1)})}>; rel="next"'} if at + 1 < len(found) else {}
        return httpx.Response(200, json=found[at : at + 1], headers=more)


def _found_again(folder: Path, advisories: Advisories, found: Sequence[dict[str, Any]]) -> tuple[Outside, dict[str, Any]]:
    """`found` を見つけた 1 回。非公開で残す所と読み返す所だけを、回ごとに作り直した本物の外の口にする。"""
    real = dr.RealOutside(folder)
    real._hub = github.GitHub("o/r", github.client(auth="t", transport=httpx.MockTransport(advisories)))

    class Kept(Outside):
        def private_keys(self) -> frozenset[str]:
            return real.private_keys()

        def keep_private(self, candidate: Mapping[str, Any]) -> None:
            real.keep_private(candidate)

    outside = Kept({"bug": list(found)})
    return outside, run(folder, outside, ["bug"], place="src")


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(dr, "discover_folder", lambda _main: tmp_path)
    return tmp_path


def _leak(**more: Any) -> dict[str, Any]:
    grounds = [{"kind": "file_line", "text": "src/app.py:3 でトークンを出す"}]
    return cand("トークンがログに出る", key="token-log", body="トークンの値が残る", grounds=grounds, security=True, **more)


@pytest.mark.parametrize("status", [200, 403, 404])
def test_非公開で残した弱点と同じキーの候補は重複で落として増やさず_起票の無かった回に数える(folder: Path, status: int) -> None:
    advisories = Advisories(status)
    other = _leak(paths=["src/b.py"])
    _found_again(folder, advisories, [other, _leak()])
    assert dr.read_discover_record(folder)["empty"] == 0
    outside, got = _found_again(folder, advisories, [_leak(), other])
    path = folder / dr.PRIVATE
    kept = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    assert (len(advisories.rows), len(kept)) == ((2, 0) if status == 200 else (0, 2))
    assert outside.checked == []  # 確かめる AI の費用を使わない
    assert got["metrics"]["discover"]["private"] == 0 and dr.read_discover_record(folder)["empty"] == 1


@pytest.mark.parametrize("more", [{}, {"grounds": [{"kind": "file_line", "text": "src/app.py:999 でトークンを出す"}]}])
def test_非公開で残した弱点と同じキーで落とした候補は_件数と重複の理由だけを出す(folder: Path, more: dict[str, Any]) -> None:
    advisories = Advisories()
    _found_again(folder, advisories, [_leak()])
    outside, got = _found_again(folder, advisories, [{**_leak(), **more}, cand()])
    assert got["metrics"]["discover"]["dropped"] == [{"aspect": "bug", "title": dr.HIDDEN_TITLE, "reason": dr.DUPLICATE}]
    assert "落とした 1（重複 1）" in got["summary"]
    assert len(outside.filed) == 1  # 弱点でない候補は起票する
    said = json.dumps([got, outside.filed], ensure_ascii=False)  # 結果（--status と知らせの元）と公開の Issue
    assert "トークン" not in said and "token-log" not in said and "src/app.py" not in said


@pytest.mark.parametrize("state", ["published", "closed"])
def test_下書きが片付いた後に同じキーの弱点を見つけたら_もう一度非公開で残す(folder: Path, state: str) -> None:
    advisories = Advisories()
    _found_again(folder, advisories, [_leak()])
    advisories.rows[0]["state"] = state
    outside, got = _found_again(folder, advisories, [_leak()])
    assert [r["state"] for r in advisories.rows] == [state, "draft"] and outside.filed == []
    assert got["metrics"]["discover"]["private"] == 1 and got["metrics"]["discover"]["dropped"] == []


def test_非公開で残した弱点を権限のほかの理由で読めなければ_調べる_AI_を呼ばずに止まる(folder: Path) -> None:
    outside, got = _found_again(folder, Advisories(401), [_leak()])
    assert outside.looked == [] and got["metrics"]["discover"]["errors"][0].startswith("非公開で残した弱点 を読めないので調べない")


# --- 観点の材料（#6602） ----------------------------------


def test_開発と非機能の観点にだけ_スクリプトが集めた材料を渡す(tmp_path: Path) -> None:
    outside = Outside()
    run(tmp_path, outside)
    assert outside.given == {
        "design": "",
        "bug": "",
        "nonfunctional": "nonfunctional の材料",
        "development": f"development の材料\n{dm.worse_text(None)}",
    }


# 終わった週（2025-W50）で、着手からマージまでの中央値と費用の中央値が前の週より悪くなり、手戻り率は良くなった
WEEKS = [
    {"week": "2025-W49", "lead_seconds_median": 3000, "usd_median": 1.0, "rework_rate": 0.2},
    {
        "week": "2025-W50",
        "lead_seconds_median": 3600,
        "usd_median": 1.5,
        "rework_rate": 0.1,
        "compared_with": "2025-W49",
        "change": {"lead_seconds_median": 600, "usd_median": 0.5, "rework_rate": -0.1},
    },
]


def test_開発の材料に前の週より悪くなった_MVV_の数値を渡し_渡した週は回の記録に残して_2_度渡さない(tmp_path: Path) -> None:
    outside = Outside()
    outside.week_rows = WEEKS
    run(tmp_path, outside, ["development"], place=".github")
    given = outside.given["development"]
    assert "前の週より悪くなった MVV の数値（2025-W50。前の週 2025-W49 と比べて）" in given
    assert "着手からマージまでの中央値（秒） = 3600（+600）・費用の中央値（USD） = 1.5（+0.5）" in given
    assert "手戻り率" not in given  # 良くなった数値は渡さない
    assert dr.read_discover_record(tmp_path)[dr.DUG] == "2025-W50"
    run(tmp_path, outside, ["development"], place=".github")
    assert outside.given["development"].endswith(dm.worse_text(None))  # 同じ週は 2 度渡さない
    assert dm.worse_week(WEEKS, "2025-W50") is None  # 2025-W50 はまだ終わっていない
    assert dm.worse_week(WEEKS[:1], "2025-W51") is None  # 比べる週が無い


def test_開発を調べられなかった回は悪くなった週を渡した週として残さない(tmp_path: Path) -> None:
    class Failing(Outside):
        def look(
            self, aspect: str, place: str, changed: Sequence[str], materials: str, seconds: float
        ) -> tuple[list[dict[str, Any]], Spend]:
            raise Failed("回答が無い", spent=Spend(0.5))

    outside = Failing()
    outside.week_rows = WEEKS
    run(tmp_path, outside, ["development"], place=".github")
    assert dr.read_discover_record(tmp_path)[dr.DUG] is None


def test_開発の材料は_CI_のジョブごとの所要と失敗と_ndf_run_の止まった_Issue_を並べる() -> None:
    def job(seconds: float, conclusion: str) -> dict[str, Any]:
        return {"workflow": "CI", "job": "lint", "seconds": seconds, "conclusion": conclusion, "limit": 10}

    text = dm.ci_text([job(60, "success"), job(120, "failure"), job(90, "success")])
    assert text == "- CI CI / lint: 直近 3 回の所要の中央値 90 秒（上限 10 分）・失敗 1 回・時間切れ 0 回"
    assert dm.ci_text([]) == "- CI の実行の記録が無い"

    def item(name: str, result: str, usd: float, stopped: int = 0) -> dict[str, Any]:
        return {
            "name": name,
            "result": result,
            "usd": usd,
            "usd_estimated": 0,
            "breakdown": {k: 0 for k in report.KINDS} | {"stopped": stopped},
        }

    stops = dm.stops_text([item("#1", "done", 1), item("#2", "stopped", 2, 300), item("#3", "stopped_by_user", 1)])
    assert "記録 3 件のうち止まった実行 2 件（費用 3 USD）・止まりの時間の合計 300 秒" in stops
    assert "#2（stopped）・#3（stopped_by_user）" in stops


def test_非機能の材料は設定の計測のコマンドの出力を秘密を伏せて渡し_設定が無ければそう書く() -> None:
    project = {"materials": {"code_measures": [{"name": "応答", "command": "make bench"}]}}
    assert dm.code_measures(project) == [{"name": "応答", "command": "make bench"}]
    assert dm.code_measures({"materials": {"unknown": "未定"}}) == [] and dm.code_measures({}) == []
    text = dm.measures_text([{"name": "応答", "code": 0, "output": "p95 120ms\nGH_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123456789\n"}])
    assert "計測 応答（終了コード 0）" in text and "p95 120ms" in text and "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in text
    assert dm.measures_text([]) == "- 設定の計測のコマンド（materials.code_measures）が無い"


def test_開発の材料に設定の失敗の記録のパスと履歴で変更の多いファイルが入る(tmp_path: Path) -> None:
    """#7446: 本物の git の履歴と設定から、`RealOutside.materials()` までを通す。文書と、もう無いファイルは並べない。"""
    project = json.dumps({"materials": {"failures": ["docs/incidents.md", "docs/retro/"]}})
    repo = _repo(tmp_path, {".ndf/project.json": project, "src/hot.py": "x = 0\n", "src/cold.py": "x = 0\n", "src/gone.py": "x = 0\n"})
    for n in (1, 2):
        (repo / "src/hot.py").write_text(f"x = {n}\n", encoding="utf-8")
        (repo / "README.md").write_text(f"# {n}\n", encoding="utf-8")
        (repo / "src/gone.py").unlink(missing_ok=True)
        git_sandbox.sh(repo, "add", "-A", identity=True)
        git_sandbox.sh(repo, "commit", "-q", "-m", f"c{n}", identity=True)
    rows = [line.strip() for line in dr.RealOutside(repo).materials("development", 1).splitlines()]
    assert "- docs/incidents.md" in rows and "- docs/retro/" in rows
    assert [r for r in rows if r.startswith("- src/")] == ["- src/hot.py: 3 本", "- src/cold.py: 1 本"]
    assert not any("README.md" in r for r in rows)


def test_失敗の記録の設定も変更も無ければ_開発の材料にそう書く() -> None:
    assert dm.failures_text({"materials": {"unknown": "未定"}}) == dm.failures_text({}) == "- 設定の失敗の記録（materials.failures）が無い"
    assert "は無い" in dm.hot_files_text({}, ["src/app.py"])


def test_本物の外の口は起票した_Issue_を観点ごとに数える(tmp_path: Path) -> None:
    """#6614: GitHub の HTTP だけを偽物にし、本物の `RealOutside.counts()` から `discovered` の関数までを通す。"""
    seen: list[httpx.Request] = []
    body = discovered.HEADING.format(name="不具合")

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"body": body, "state": "open", "state_reason": None}])

    outside = dr.RealOutside(tmp_path)
    outside._hub = github.GitHub("o/r", github.client(auth="t", transport=httpx.MockTransport(handler)))
    got = {row["aspect"]: row["total"] for row in outside.counts()}
    assert got == {"design": 0, "bug": 1, "nonfunctional": 0, "development": 0}
    assert [r.url.path for r in seen] == ["/repos/o/r/issues"] and seen[0].url.params["labels"] == discovered.LABEL


def test_本物の外の口は設定にある計測のコマンドだけを作業場所で打つ(tmp_path: Path) -> None:
    outside = dr.RealOutside(tmp_path)
    got = outside._measured([{"name": "数", "command": "echo 42"}, {"name": "落ちる", "command": "exit 3"}], 30)
    assert [(g["name"], g["code"], g["output"].strip()) for g in got] == [("数", 0, "42"), ("落ちる", 3, "")]
    assert outside._measured([{"name": "数", "command": "echo 42"}], 0)[0]["code"] is None  # 秒が無ければ打たない


# --- 着手の条件（#6602） ----------------------------------


def test_着手の条件は初期開発では付けず_ほかのフェーズでは開発者が選ぶ条件と説明責任のオーナーの条件を付ける(tmp_path: Path) -> None:
    outside = Outside({"development": [cand()]})
    run(tmp_path, outside, ["development"])
    assert outside.conditions == [[]]  # 初期開発
    outside.phase, outside.conditions = "operating", []
    outside.accountability = [{"paths": [".github/**"], "owner": "情報システム部", "control": "変更管理"}]
    run(tmp_path, outside, ["development"], place=".github")
    assert len(outside.conditions[0]) == 2 and "開発者が選ぶ" in outside.conditions[0][0]
    assert "情報システム部" in outside.conditions[0][1] and "変更管理" in outside.conditions[0][1]
    assert dr.start_conditions(None, []) == [
        "human: 作るなら開発者が選ぶ（選ぶなら行頭にチェックを付ける）"
    ]  # フェーズが無ければ運用中と同じ


# --- 結果の見え方（#6602） ----------------------------------


def test_起票した_Issue_を観点ごとに完了_やらない_開いているで数えて割合を出す(tmp_path: Path) -> None:
    outside = Outside({"bug": [cand("a", key="a"), cand("b", key="b"), cand("c", key="c")], "development": [cand("d", key="d")]})
    run(tmp_path, outside, ["bug", "development"], got=budget(count=4))
    states = [("closed", "completed"), ("closed", "not_planned"), ("open", None), ("closed", None)]
    rows = [{"body": body, "state": s, "state_reason": r} for (_t, body), (s, r) in zip(outside.filed, states)]
    rows.append({"body": "観点の無い本文", "state": "open", "state_reason": None})
    got = {r["aspect"]: r for r in discovered.discovered_counts(rows)}
    assert (got["bug"]["completed"], got["bug"]["not_planned"], got["bug"]["open"], got["bug"]["total"]) == (1, 1, 1, 3)
    assert got["bug"]["open_rate"] == 0.333 and got["development"]["completed"] == 1  # 理由の無い閉じ方は完了に数える
    assert got["design"]["total"] == 0 and got["design"]["completed_rate"] is None


def test_回の結果に起票した_Issue_の観点ごとの数を添え_読めなければ理由を残して結果は出す(tmp_path: Path) -> None:
    outside = Outside({"bug": [cand()]})
    outside.counted = discovered.discovered_counts(
        [{"body": discovered.HEADING.format(name="不具合"), "state": "open", "state_reason": None}]
    )
    got = run(tmp_path, outside, ["bug"])["metrics"]["discover"]
    assert {r["aspect"]: r["open"] for r in got[dr.COUNTS]}["bug"] == 1
    outside.counted = github.GitHubError("HTTP 401")
    got = run(tmp_path, outside, ["bug"])["metrics"]["discover"]
    assert got[dr.COUNTS] is None and "観点ごとの数を読めない" in got["errors"][0]


def test_観点ごとの数の知らせの_1_行は観点ごとに直った_やらない_開いているの数と割合を並べる() -> None:
    rows = [
        {"body": discovered.HEADING.format(name="不具合"), "state": s, "state_reason": r}
        for s, r in (("closed", "completed"), ("closed", "not_planned"), ("open", None), ("open", None))
    ]
    line = discovered.counts_line(discovered.discovered_counts(rows))
    assert line == (
        "課題発見が起票した Issue: 設計 0 件 / 不具合 4 件（直った 1（25%）・やらない 1（25%）・開いている 2（50%））"
        " / 非機能 0 件 / 開発 0 件"
    )


# --- 計画が読む結果 ----------------------------------


def test_計画は結果_JSON_から起票と落とした候補を読み_落ちた回は理由を読む(tmp_path: Path) -> None:
    got = run(tmp_path, Outside({"bug": [cand()]}), ["bug"])
    (tmp_path / dr.OUT).write_text(json.dumps(got, ensure_ascii=False) + "\n", encoding="utf-8")
    ended = dr.discover_ended(tmp_path)
    assert (ended["filed"], ended["error"], ended["summary"]) == ([101], None, got["summary"])
    (tmp_path / dr.OUT).write_text("", encoding="utf-8")
    (tmp_path / dr.ERR).write_text("Traceback\nKeyError: x\n", encoding="utf-8")
    assert "KeyError: x" in dr.discover_ended(tmp_path)["error"]


def test_エントリポイントは人の呼び出しで_4_つ_計画の呼び出しで順に回す_1_つの観点を調べ_結果_JSON_を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = Outside({"bug": [cand()]})
    monkeypatch.setattr(dr.places, "main_dir", lambda _cwd: tmp_path)
    monkeypatch.setattr(dr, "discover_folder", lambda _main: tmp_path)
    monkeypatch.setattr(dr, "RealOutside", lambda _main: outside)
    assert dc.main([]) == 0
    assert [a for a, _p in outside.looked] == list(dr.ASPECTS)
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (got["tool"], got["status"], got["metrics"]["discover"]["filed"]) == ("discover", "ok", [101])
    outside.looked = []
    assert dc.main([dr.PLAN]) == 0
    assert [a for a, _p in outside.looked] == ["design"]  # 順に回す最初の観点


# NOTE: 現状固定（#6522 のリファクタリングの前に、今の出力を記録した）。
@pytest.mark.parametrize(
    ("more", "mvv", "expected"),
    [
        ({}, {"Value 5"}, None),
        ({}, None, None),
        ({"grounds": [{"kind": "file_line", "text": " "}]}, None, dr.NO_EVIDENCE),
        ({"grounds": [{"kind": "file_line", "text": "行の形でない"}]}, None, f"{dr.NO_EVIDENCE}（行の形でない が無い）"),
        ({"grounds": [{"kind": "other", "text": "行の形でない"}]}, None, None),
        ({"mvv": [{"item": "Value 5", "how": " "}]}, None, dr.NO_MVV),
        ({}, {"Mission"}, dr.NO_MVV),
        ({"title": " "}, None, dr.NO_OUTLOOK),
        ({"axes": {"U": "開発者", "I": "", "A": "無し", "S": "変わらない"}}, None, dr.NO_OUTLOOK),
        ({"paths": [" "]}, None, dr.NO_OUTLOOK),
    ],
)
def test_lacking_reason_current_behavior(more: dict[str, Any], mvv: Optional[set[str]], expected: Optional[str]) -> None:
    assert dr.lacking_reason(cand(**more), Outside(), mvv) == expected
