"""健全さの見張りの `handoff-history`（#7346）: 引継ぎの履歴が上限を超えたら、今も効くものだけを残して掃除する。

履歴は一時の Git のリポジトリに置き、AI の回答と Issue の開閉は偽物で渡す。"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.queue import health, health_handoff_history, history, shape
from ndf.domains.records import cli as records_cli
from ndf.domains.records import handoff
from ndf.domains.run.spend import Spend
from ndf.domains.worktree.allocations import COMPACT_STAMP

from .test_queue_health import Watching, _clone, _measure, _observe, _row_of, _set  # noqa: F401 fixture も持ち込む

ITEM = "handoff-history"
HEAD = "---\npurpose: 見守る\nwrapper: none\nwritten_at: 2026-12-27T10:00+09:00\nstatus: active\nissues: []\n---\n"
DECISION = "- 人の決定: 掃除は人に問わない。理由: 毎回の確認が手間になるため"
OPEN = "- #12 の残り: バックアップの期限を試す（履歴には「#12 は閉じた」とある）"
KNOWLEDGE = "- 知見: 再起動の前に待ちを張り直すと、事象を取りこぼさない"
DONE = "- 済んだ経過: 12 月 20 日に 3 本を流した"
CLOSED = "- #34 の承認待ち"
SAMPLE = f"# 履歴\n\n## 決定\n\n{DECISION}\n{OPEN}\n{KNOWLEDGE}\n\n## 経過\n\n{DONE}\n{CLOSED}\n"
FILL = "- 済んだ経過の細目 " + "あ" * 400 + "\n"
Reply = Callable[[str], dict[str, Any]]


def _id_of(prompt: str, text: str) -> int:
    found = re.search(rf"^\[(\d+)\] {re.escape(text[:30])}", prompt, re.MULTILINE)
    assert found is not None
    return int(found[1])


def _drop(*texts: str, reason: str = "done") -> Reply:
    """`texts` と `FILL` を消すと回答する AI。"""

    def reply(prompt: str) -> dict[str, Any]:
        fill = [int(n) for n in re.findall(r"^\[(\d+)\] - 済んだ経過の細目", prompt, re.MULTILINE)]
        named = [{"id": _id_of(prompt, text), "reason": reason} for text in texts]
        return {"drop": [*named, *({"id": n, "reason": "done"} for n in fill)], "shorten": []}

    return reply


class Desk:
    """引継ぎの保存先と、呼ばれた AI。"""

    def __init__(self, main: Path) -> None:
        self.main, self.folder = main, main / ".ndf/handoff"
        self.prompts: list[str] = []
        self.reply: Reply = _drop(DONE, CLOSED)
        self.closed: dict[int, bool] = {12: False, 34: True}
        self.folder.mkdir(parents=True)

    def call(self, prompt: str, *_rest: Any) -> tuple[dict[str, Any], Spend, None]:
        self.prompts.append(prompt)
        return self.reply(prompt), Spend(0.5), None

    def write(self, name: str, text: str, kb: float = 0) -> Path:
        path = self.folder / name
        path.write_text(text + FILL * int(kb * 1024 / len(FILL.encode()) + 1 if kb else 0), encoding="utf-8")
        return path

    def memo(self, name: str = "a", text: str = "## 次にやること\n") -> Path:
        return self.write(f"{name}.md", HEAD + text)

    def row(self, **chosen: Any) -> dict[str, Any]:
        """掃除の設定だけで 1 回測る。"""
        _set(self.main, {**{name: {"enabled": False} for name in health.health_items()}, ITEM: {"enabled": True, **chosen}})
        return _row_of(_measure(self.main), ITEM)

    def backups(self) -> list[Path]:
        return sorted((places.resolve("ndf-run", self.main) / health_handoff_history.BACKUP).glob("*"))


@pytest.fixture(name="desk")
def _desk(clone: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    desk = Desk(clone)
    tracker = SimpleNamespace(is_closed=lambda number: desk.closed[number])
    monkeypatch.setattr(health_handoff_history, "call_ai", desk.call)
    monkeypatch.setattr(health_handoff_history.trackers, "open_tracker", lambda *_a: tracker)
    return desk


def test_上限を超えたら人に問わずに掃除し_超えなければ_AI_を呼ばない(desk: Desk) -> None:
    desk.memo()
    path = desk.write("a-history.md", SAMPLE, kb=30)
    row = desk.row()
    assert (row["over"], row["fixed"], desk.prompts, desk.backups()) == (False, None, [], [])
    desk.write("a-history.md", SAMPLE, kb=33)
    row = desk.row()
    assert (row["over"], len(desk.prompts), row["fixed"]["usage"]["usd"]) == (False, 1, 0.5)
    assert path.stat().st_size < 1024


def test_掃除の後に決定と理由_終わっていない作業_知見が残り_済んだ経過が消える(desk: Desk) -> None:
    desk.memo()
    path = desk.write("a-history.md", SAMPLE, kb=33)
    desk.row()
    assert path.read_text() == f"# 履歴\n\n## 決定\n\n{DECISION}\n{OPEN}\n{KNOWLEDGE}\n\n"  # 中身の無くなった見出しも消える
    assert "- #12: 開いている\n- #34: 閉じている" in desk.prompts[0]


@pytest.mark.parametrize(("closed", "left"), [(True, False), (False, True), (None, True)])
def test_閉じたことを理由に消すのは_実物が閉じているときだけ(desk: Desk, closed: Optional[bool], left: bool) -> None:
    desk.closed = {12: False} if closed is None else {12: False, 34: closed}  # 読めない番号も残す
    desk.memo()
    path = desk.write("a-history.md", SAMPLE, kb=33)
    desk.reply = _drop(CLOSED, reason="closed-only")
    desk.row()
    assert (CLOSED in path.read_text()) is left


def test_短くする指定は_短くなるときだけ使う(desk: Desk) -> None:
    desk.memo()
    path = desk.write("a-history.md", SAMPLE, kb=33)

    def reply(prompt: str) -> dict[str, Any]:
        texts = {DONE: "- 12/20 に流した", DECISION: DECISION + "（足した文）"}
        return {**_drop()(prompt), "shorten": [{"id": _id_of(prompt, old), "text": new} for old, new in texts.items()]}

    desk.reply = reply
    desk.row()
    assert "- 12/20 に流した\n" in path.read_text() and "足した文" not in path.read_text() and DECISION in path.read_text()


def test_掃除の前の全文を戻せ_期限を過ぎたバックアップは消える(desk: Desk) -> None:
    desk.memo()
    before = desk.write("a-history.md", SAMPLE, kb=33).read_bytes()
    desk.row()
    (made,) = desk.backups()
    assert (made / "a-history.md").read_bytes() == before
    now = datetime.now(timezone.utc)
    for days in (13, 15):
        made.with_name(f"{(now - timedelta(days=days)).strftime(COMPACT_STAMP)}-a").mkdir()
    desk.row()
    assert [now.strftime("%Y%m%d"), (now - timedelta(days=13)).strftime("%Y%m%d")] == [p.name[:8] for p in reversed(desk.backups())]


def test_バックアップは一覧に出ず_次の掃除で履歴として読まれない(desk: Desk, capsys: pytest.CaptureFixture[str]) -> None:
    desk.memo()
    desk.write("a-history.md", SAMPLE, kb=33)
    desk.row()
    assert records_cli.main(["--cwd", str(desk.main), "handoff", "list"]) == 0
    assert [memo["name"] for memo in json.loads(capsys.readouterr().out)["items"]] == ["a.md"]
    desk.write("a-history.md", "- 新しい項目\n", kb=33)
    desk.reply = _drop()
    desk.row()
    assert len(desk.prompts) == 2 and DONE not in desk.prompts[1]


def test_読んだ後に書き足された項目は_掃除の後も残る(desk: Desk) -> None:
    desk.memo()
    path = desk.write("a-history.md", SAMPLE, kb=33)

    def reply(prompt: str) -> dict[str, Any]:
        with path.open("a", encoding="utf-8") as f:
            f.write("- 後から移した項目\n")
        return _drop(DONE, CLOSED)(prompt)

    desk.reply = reply
    desk.row()
    assert "- 後から移した項目" in path.read_text() and DECISION in path.read_text() and DONE not in path.read_text()


def test_書く直前に履歴が変わっていたら_読み直してやり直す(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.memo()
    path = desk.write("a-history.md", SAMPLE, kb=33)
    keep, late = health_handoff_history._keep_backup, ["- 直前に移した項目\n"]

    def keep_then_append(folder: Path, files: Any) -> None:
        keep(folder, files)
        if late:
            with path.open("a", encoding="utf-8") as f:
                f.write(late.pop())

    monkeypatch.setattr(health_handoff_history, "_keep_backup", keep_then_append)
    desk.row()
    assert "- 直前に移した項目" in path.read_text() and DONE not in path.read_text()
    assert "- 直前に移した項目" in (desk.backups()[0] / "a-history.md").read_text()


def test_何本もある履歴を_1_本にまとめ_本体の指す名前だけを直す(desk: Desk) -> None:
    told = "## 次にやること\n\n履歴は `.ndf/handoff/a-history-2.md` と `old-history.md` にある（`done/a-history-2.md` は別）\n"
    body = desk.memo(text=told)
    desk.write("a-history.md", SAMPLE, kb=20)
    desk.write("a-history-2.md", "- 人の決定その 2: リリースは週に 1 回\n", kb=10)
    desk.write("old-history.md", "- 人の決定その 3: 色は青\n", kb=5)
    others = [
        desk.memo("a-b"),
        desk.write("a-b-history.md", "- ほかの会話の履歴\n"),
        desk.memo("a-history-bug"),  # 名に history を含む、別の会話の本体
        desk.write("lost-history.md", "- だれのものか分からない履歴\n"),
        desk.write("notes.txt", "メモ"),
    ]
    before = {path: path.read_bytes() for path in others}
    desk.row()
    merged = (desk.folder / "a-history.md").read_text()
    assert all(text in merged for text in (DECISION, "人の決定その 2: リリースは週に 1 回", "人の決定その 3: 色は青"))
    assert {p.name for p in desk.folder.iterdir()} == {"a.md", "a-history.md", *(p.name for p in others)}
    assert body.read_text() == HEAD + told.replace("handoff/a-history-2.md", "handoff/a-history.md").replace(
        "old-history.md", "a-history.md"
    )
    assert {path: path.read_bytes() for path in others} == before


def test_履歴が_1_本なら本体を変えない(desk: Desk) -> None:
    body = desk.memo(text="## 次にやること\n\n履歴は a-history.md\n")
    before = body.read_bytes()
    desk.write("a-history.md", SAMPLE, kb=33)
    desk.row()
    assert body.read_bytes() == before


def test_終わった文書の履歴は掃除しない(desk: Desk) -> None:
    memo = desk.memo()
    memo.write_text(memo.read_text().replace("active", "done"))
    desk.write("a-history.md", SAMPLE, kb=33)
    assert handoff.live_histories(desk.folder) == []


def test_上限に収まらなければ決定を残して超えた量を出し_変わるまで_AI_を呼び直さない(desk: Desk) -> None:
    decisions = "".join(f"- 人の決定 {n}: {'い' * 100}\n" for n in range(20))
    desk.memo()
    path = desk.write("a-history.md", decisions, kb=33)
    desk.reply = _drop()
    row = desk.row(target=2)
    assert path.read_text().strip() == decisions.strip()
    over = path.stat().st_size / 1024 - 2
    assert row["over"] and f"上限を {over:,.1f} KB 超えている" in row["note"]
    desk.row(target=2)
    assert len(desk.prompts) == 1


def test_設定の上限を超えたときに掃除が始まる(desk: Desk) -> None:
    desk.memo()
    desk.write("a-history.md", SAMPLE, kb=10)
    desk.row(target=12)
    assert desk.prompts == []
    desk.row(target=8)
    assert len(desk.prompts) == 1
    desk.write("a-history.md", SAMPLE, kb=40)
    desk.row(target=50)
    assert len(desk.prompts) == 1


def test_掃除に失敗すれば履歴を変えずに理由を出す(desk: Desk) -> None:
    desk.memo()
    path = desk.write("a-history.md", SAMPLE, kb=33)
    before = path.read_bytes()

    def refuse(prompt: str) -> dict[str, Any]:
        raise health_handoff_history.Failed("利用上限", spent=Spend(0.2))

    desk.reply = refuse
    row = desk.row()
    assert path.read_bytes() == before and row["over"]
    assert "利用上限" in row["fixed"]["said"] and row["fixed"]["usage"]["usd"] == 0.2


def test_大きい履歴は分けて聞き_使用量を足す(desk: Desk) -> None:
    desk.memo()
    path = desk.write("a-history.md", SAMPLE, kb=200)
    desk.reply = lambda prompt: _drop(*([DONE] if DONE in prompt else []))(prompt)
    row = desk.row()
    assert (len(desk.prompts), row["fixed"]["usage"]["usd"]) == (2, 1.0)
    assert DECISION in path.read_text() and path.stat().st_size < 1024


def test_掃除した時刻と前後の大きさが状態に出て_超えたままでも起票しない(desk: Desk) -> None:
    desk.memo()
    desk.write("a-history.md", "- 人の決定: " + "い" * 1000 + "\n", kb=33)
    desk.reply = _drop()
    desk.row(target=1)
    row = desk.row(target=1)  # 掃除した次の測りでも出る
    world, entry = Watching(row), shape.new_entry()
    _observe(world, entry)
    said = entry[health.KEY]["said"]
    assert re.search(r"a の履歴は \d{4}-\d\d-\d\d \d\d:\d\d に掃除した（3\d\.\d KB → 2\.9 KB）", said)
    assert "上限を 1.9 KB 超えている" in said and world.filed == []


def test_掃除に使った_AI_の量を計画の履歴に残す(desk: Desk) -> None:
    desk.memo()
    desk.write("a-history.md", SAMPLE, kb=33)
    world, entry = Watching(desk.row()), shape.new_entry()
    _observe(world, entry)
    (kept,) = entry[history.ENDED]
    assert (kept.kind, kept.usage["usd"]) == (history.HEALTH, 0.5)


def test_囲みのコードと続きの行は_1_つの項目のまま扱う(desk: Desk) -> None:
    desk.memo()
    text = "- 知見: 打つもの\n\n  ```bash\n# 見出しではない\n- 項目ではない\n  ```\n\n  続き\n- 次\n"
    path = desk.write("a-history.md", text, kb=33)
    desk.reply = _drop()
    desk.row()
    assert path.read_text().rstrip() == text.rstrip() and "[1] - 次" in desk.prompts[0]
