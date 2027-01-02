"""`ndf run` の、テスト手順書とマニュアルが伝わるかを確かめて直す工程（`read_guides`。#7193）。`steps.ACTIONS` から選ばれる。

1 回に行うのは次の 3 つで、伝わらない所が無くなるか、工程の `rounds` の回数に達したら終わる。最後の回に残った所は直さず、PR の本文に残す。

1. 文書 1 本ごとに、事情を知らない新しい AI に読ませ、何をする資料か・どの順で何をするか・何が出ればよいかを回答させる。
   作業場所を読めると Issue の経緯やほかの文書に当たるので、その文書と画像だけを写した場所で起動する
2. 別の AI が、その回答を、書いた AI が返した意図と比べ、伝わらなかった所を返す
3. 文書を書いた AI が、その所を直す

文書が無ければ AI を呼ばない。1 度読ませた文書は、CI の失敗や衝突を直して戻ってきても、中身が変わっていても読み直さない（文書のレビューと同じ。#8109）。
実装からやり直すかモードを切り替えた後は読み直す（`guides.answer_record` が前の結果を捨てる）。
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.domains.run import guides, reviews
from ndf.domains.run.docs import note_written
from ndf.domains.run.flow import Job, definition_file

# Markdown の画像のリンク先（`![説明](パス "題")`）
_IMAGE = re.compile(r"!\[[^\]]*\]\(<?([^)>\s]+)")
Guide = Mapping[str, Any]


def read_guides(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """書いた文書を読ませ、伝わらない所を直させる。結果（回数・指摘・読ませた文書のパス `seen`）は記録の `guides` の `read` に残す。"""
    found = job.data.get(guides.KEY)
    if found is None or not found["written"]:
        job.skip()
        return
    past = found["read"] or {"seen": [], "rounds": 0, "gaps": []}
    written = [g for g in found["written"] if g["path"] not in past["seen"]]
    if not written:
        job.skip()
        return
    unread = {g["path"] for g in written}
    rows: list[dict[str, Any]] = [gap for gap in past["gaps"] if gap["path"] not in unread]
    for here in range(1, step["rounds"] + 1):
        gaps = _gaps(job, step, written)
        fixes = bool(gaps) and here < step["rounds"]
        rows += [{**gap, "fixed": fixes} for gap in gaps]
        if not fixes:
            break
        _fix(job, step, gaps)
    seen = [g["path"] for g in found["written"]]
    job.save(**{guides.KEY: {**found, "read": {"seen": seen, "rounds": max(here, past["rounds"]), "gaps": rows}}})


def _gaps(job: Job, step: Mapping[str, Any], written: Sequence[Guide]) -> list[dict[str, str]]:
    """文書を 1 本ずつ読ませ、回答を意図と比べて、伝わらなかった所（`path`・`body`）を返す。"""
    told = [
        {"path": g["path"], "intent": {k: g[k] for k in ("purpose", "steps", "good")}, "answer": _read_fresh(job, step, g)} for g in written
    ]
    asked = {**step, **step["compare"]}
    prompt = job.prompt(asked, told=json.dumps(told, ensure_ascii=False, indent=2))
    answer, spent, account = job.outside.decide(prompt, job.tree, asked, definition_file(asked["schema"]))
    job.charge(spent, account)
    return list(answer["gaps"])


def _read_fresh(job: Job, step: Mapping[str, Any], guide: Guide) -> dict[str, Any]:
    """事情を知らない AI に文書 1 本を読ませた回答。"""
    text = (job.tree / guide["path"]).read_text(encoding="utf-8")
    prompt = job.prompt(step, guide_rules=guides.guide_rules(), text=text)
    with tempfile.TemporaryDirectory(prefix="ndf-guide-") as made:
        room = Path(made).resolve()
        _copy_images(job.tree, guide["path"], text, room)
        answer, spent, account = job.outside.decide(prompt, room, step, definition_file(step["schema"]))
    job.charge(spent, account)
    return answer


def _copy_images(tree: Path, path: str, text: str, room: Path) -> None:
    """文書 `path` が貼った、作業場所の中の画像を、文書に書いたパスのまま開けるように `room` へ写す。文書より上の階層を指す画像は、名前だけで置く。"""
    base = (tree / path).parent
    for link in dict.fromkeys(_IMAGE.findall(text)):
        source, target = (base / link).resolve(), (room / link).resolve()
        if source.is_file() and source.is_relative_to(tree.resolve()):
            target = target if target.is_relative_to(room) else room / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)


def _fix(job: Job, step: Mapping[str, Any], gaps: Sequence[Mapping[str, str]]) -> None:
    """文書を書いた AI に、伝わらなかった所を直させる。直した文書は、後の文書の検査に掛かる。"""
    git = Git(job.tree)
    git.run("add", "-A")
    before = git.run("write-tree").strip()
    asked = {**step, **step["fix"]}
    lines = "\n".join(f"- {g['path']}: {g['body']}" for g in gaps)
    answer = job.outside.ask(
        job.prompt(asked, worktree=job.tree, guide_rules=guides.guide_rules(), gaps=lines), job.tree, job.talk_step(asked)
    )
    job.charge(answer.spent, answer.account, answer.talk)
    git.run("add", "-A")
    note_written(job, git, before)


def guides_note(data: Mapping[str, Any]) -> str:
    """PR の本文に載せる、書いた文書・書かなかった理由・キャプチャを取れなかった理由・読ませた結果。文書の工程を通っていなければ空。"""
    found = data.get(guides.KEY)
    if found is None:
        return ""
    if not found["written"]:
        return reviews.redacted_lines(f"テスト手順書とマニュアル: 書いていない（{_one_line(found['reason'])}）") + "\n\n"
    rows = [f"- {g['kind']}: `{g['path']}`" for g in found["written"]]
    if found["reason"]:
        rows.append(f"- 書かなかったものの理由: {_one_line(found['reason'])}")
    if found["no_capture"]:
        rows.append(f"- 画面のキャプチャは取れなかった: {_one_line(found['no_capture'])}")
    read = found["read"]
    if read is not None:
        rows.append(
            f"- 事情を知らない AI に読ませた: {read['rounds']} 回。" + ("伝わらなかった所:" if read["gaps"] else "伝わらない所は無い")
        )
        rows += [f"  - `{g['path']}`: {_one_line(g['body'])} → {'直した' if g['fixed'] else '直さずに残した'}" for g in read["gaps"]]
    return reviews.redacted_lines("\n".join(["テスト手順書とマニュアル:", *rows])) + "\n\n"


def _one_line(text: str) -> str:
    return " ".join(text.split())
