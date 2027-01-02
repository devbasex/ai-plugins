"""`ndf run` の、テスト手順書とマニュアルが伝わるかを確かめて直す工程（`read_guides`。#7193）。`steps.ACTIONS` から選ばれる。

1 回に行うのは次の 3 つで、伝わらない所が無くなるか、工程の `rounds` の回数に達したら終わる。最後の回に残った所は直さず、PR の本文に残す。

1. 文書 1 本ごとに、事情を知らない新しい AI に読ませ、何をする資料か・どの順で何をするか・何が出ればよいかを回答させる。
   作業場所を読めると Issue の経緯やほかの文書に当たるので、その文書と画像だけを写した場所で起動する
2. 別の AI が、その回答を、書いた AI が返した意図と比べ、伝わらなかった所を返す
3. 文書を書いた AI が、その所を直す

直した後の回で読ませるのは、直した文書のうち、前の回で伝わらなかった見出しの所だけにし、そこが伝わるようになったかだけを比べる（`guide_parts`。#8130）。

文書が無ければ AI を呼ばない。読ませるのは、まだ読ませていない文書と、前に読ませたときから中身・画像・意図のどれかが変わった文書だけにする。
工程が実行し直されたときも同じで、読み直さない文書は、前の回答から見つけた伝わらない所をそのまま結果に残す（#8107）。
CI の失敗や衝突を直して戻ってきたときは、読み終えた文書は変わっていても読み直さない（文書のレビューと同じ。#8109）。
実装からやり直すかモードを切り替えた後は、すべて読み直す（`guides.answer_record` が前の結果を捨てる）。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import Git
from ndf.domains.run import guide_parts, guides, reviews
from ndf.domains.run.docs import note_written
from ndf.domains.run.flow import REPAIR_KINDS, Job, definition_file

# Markdown の画像のリンク先（`![説明](パス "題")`）
_IMAGE = re.compile(r"!\[[^\]]*\]\(<?([^)>\s]+)")
Guide = Mapping[str, Any]


class Reading(NamedTuple):
    """AI に読ませる文書 1 本と、その中の読ませる所。`asked` は、直した後の回で伝わるようになったかを見る、前の回の指摘。"""

    guide: Guide
    parts: Sequence[guide_parts.Part]
    asked: Sequence[str] = ()

    @property
    def text(self) -> str:
        return "".join(p.text for p in self.parts)


def read_guides(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """書いた文書を読ませ、伝わらない所を直させる。結果（回数・指摘・文書ごとの読んだ中身・そのときまでに直した回数）は記録の `guides` の `read` に残す。"""
    found = job.data.get(guides.KEY)
    if found is None or not found["written"]:
        job.skip()
        return
    written = found["written"]
    now = _guide_hashes(job.tree, written)
    past = _past_read(found)
    repaired = sum(job.data[f"{kind}s"] for kind in REPAIR_KINDS)
    if repaired > past["repaired"]:  # 直して戻ってきた。読み終えた文書は、今の中身で読ませたものとして扱う
        seen = {path: now[path] for path in past["seen"] if path in now}
    else:
        seen = _same_hashes(past["seen"], now)
    rows = [row for row in past["gaps"] if row["path"] in seen]
    read = {**past, "seen": seen, "repaired": repaired, "gaps": rows}
    if seen == now:
        job.save(**{guides.KEY: {**found, "read": read}})
        job.skip()
        return
    todo = [Reading(g, guide_parts.split(_guide_text(job.tree, g))) for g in written if g["path"] not in seen]
    _read_rounds(job, step, todo, now, read)


def _read_rounds(job: Job, step: Mapping[str, Any], todo: Sequence[Reading], now: Mapping[str, str], read: Mapping[str, Any]) -> None:
    """`todo` を読ませ、伝わらない所を直させて読ませ直す。1 回ごとに、始める前の結果 `read` へ重ねて記録に残す。`now` は文書の今のハッシュ値。"""
    found = job.data[guides.KEY]
    written, rows = found["written"], read["gaps"]
    for here in range(1, step["rounds"] + 1):
        gaps = _gaps(job, step, todo)
        rows = [*rows, *({"path": gap["path"], "body": gap["body"], "fixed": False} for gap in gaps)]
        todo = []
        if gaps and here < step["rounds"]:
            before, texts = now, {g["path"]: _guide_text(job.tree, g) for g in written}
            _fix(job, step, gaps)
            now = _guide_hashes(job.tree, written)
            todo = _rereads(job.tree, [g for g in written if now[g["path"]] != before[g["path"]]], texts, gaps)
        again = {reading.guide["path"] for reading in todo}
        rows = [{**row, "fixed": row["fixed"] or row["path"] in again} for row in rows]
        seen = {path: digest for path, digest in now.items() if path not in again}
        job.save(**{guides.KEY: {**found, "read": {**read, "seen": seen, "rounds": max(here, read["rounds"]), "gaps": rows}}})
        if not todo:
            break


def _rereads(tree: Path, changed: Sequence[Guide], texts: Mapping[str, str], gaps: Sequence[Mapping[str, Any]]) -> list[Reading]:
    """直して変わった文書 `changed` のうち、指摘 `gaps` のあったものの、読ませ直す所。`texts` は直す前の中身。"""
    out = []
    for guide in changed:
        mine = [g for g in gaps if g["path"] == guide["path"]]
        headings = {h for g in mine for h in g["headings"]}
        parts = guide_parts.to_reread(texts[guide["path"]], _guide_text(tree, guide), headings) if mine else []
        if parts:
            out.append(Reading(guide, parts, [g["body"] for g in mine]))
    return out


def _guide_text(tree: Path, guide: Guide) -> str:
    return (tree / guide["path"]).read_text(encoding="utf-8")


def _past_read(found: Mapping[str, Any]) -> Mapping[str, Any]:
    """前に読ませた結果。まだ読ませていないか、`seen` が全部の文書で 1 つのハッシュ値だった旧い記録なら、何も読ませていない値。"""
    read = found["read"]
    if read is None or not isinstance(read["seen"], dict):
        return {"seen": {}, "repaired": 0, "rounds": 0, "gaps": []}
    return {"repaired": 0, **read}  # 直した回数を持たない旧い記録は、1 度も直さずに読ませたものとして扱う


def _same_hashes(seen: Mapping[str, str], now: Mapping[str, str]) -> dict[str, str]:
    """読ませたときのハッシュ値 `seen` のうち、今のハッシュ値 `now` と同じ文書の分。"""
    return {path: digest for path, digest in seen.items() if now.get(path) == digest}


def _guide_hashes(tree: Path, written: Sequence[Guide]) -> dict[str, str]:
    """文書のパス → 読ませた回答と比べた結果を左右するもの（文書の中身・貼った画像・意図）のハッシュ値。"""
    return {g["path"]: _guide_hash(tree, g) for g in written}


def _guide_hash(tree: Path, guide: Guide) -> str:
    text = _guide_text(tree, guide)
    images = [(link, hashlib.sha256(source.read_bytes()).hexdigest()) for link, source in _images(tree, guide["path"], text)]
    return hashlib.sha256(json.dumps([text, images, _intent(guide)], ensure_ascii=False).encode()).hexdigest()


def _intent(guide: Guide) -> dict[str, Any]:
    """書いた AI が返した意図（狙い・手順・よい状態）。"""
    return {k: guide[k] for k in ("purpose", "steps", "good")}


def _gaps(job: Job, step: Mapping[str, Any], readings: Sequence[Reading]) -> list[dict[str, Any]]:
    """文書を 1 本ずつ読ませ、回答を意図と比べて、伝わらなかった所（`path`・`headings`・`body`）を返す。"""
    told = [_comparison_row(r, _read_fresh(job, step, r)) for r in readings]
    asked = {**step, **step["compare"]}
    prompt = job.prompt(asked, told=json.dumps(told, ensure_ascii=False, indent=2))
    answer, spent, account = job.outside.decide(prompt, job.tree, asked, definition_file(asked["schema"]))
    job.charge(spent, account)
    return list(answer["gaps"])


def _comparison_row(reading: Reading, answer: Mapping[str, Any]) -> dict[str, Any]:
    """比べる AI へ渡す文書 1 本の分。迷った所には、写した文のある見出しを添える。"""
    unclear = [{**u, "headings": [p.heading for p in reading.parts if u["quote"] in p.text]} for u in answer["unclear"]]
    told = {
        "path": reading.guide["path"],
        "headings": [p.heading for p in reading.parts],
        "intent": _intent(reading.guide),
        "answer": {**answer, "unclear": unclear},
    }
    return {**told, "asked": reading.asked} if reading.asked else told


def _read_fresh(job: Job, step: Mapping[str, Any], reading: Reading) -> dict[str, Any]:
    """事情を知らない AI に文書 1 本（直した後は、その中の読ませ直す所）を読ませた回答。"""
    text = reading.text
    scope = contracts.load_text(definition_file("read_guides_part.md")) if reading.asked else ""
    prompt = job.prompt(step, guide_rules=guides.guide_rules(), scope=scope, text=text)
    with tempfile.TemporaryDirectory(prefix="ndf-guide-") as made:
        room = Path(made).resolve()
        _copy_images(job.tree, reading.guide["path"], text, room)
        answer, spent, account = job.outside.decide(prompt, room, step, definition_file(step["schema"]))
    job.charge(spent, account)
    return answer


def _images(tree: Path, path: str, text: str) -> list[tuple[str, Path]]:
    """文書 `path` が貼った、作業場所の中にある画像の、文書に書いたパスと実物の組。"""
    base = (tree / path).parent
    found = [(link, (base / link).resolve()) for link in dict.fromkeys(_IMAGE.findall(text))]
    return [(link, source) for link, source in found if source.is_file() and source.is_relative_to(tree.resolve())]


def _copy_images(tree: Path, path: str, text: str, room: Path) -> None:
    """文書 `path` が貼った画像を、文書に書いたパスのまま開けるように `room` へ写す。文書より上の階層を指す画像は、名前だけで置く。"""
    for link, source in _images(tree, path, text):
        target = (room / link).resolve()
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
