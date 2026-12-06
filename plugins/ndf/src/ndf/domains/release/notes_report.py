"""`release-steps` の `notes`・`notes-check`・`publish` の結果の組み立て（#4882）。"""

from __future__ import annotations

from ndf.contracts import result
from ndf.domains.release import notes, notes_decide, tagging


def created_count(made: list[tagging.Made]) -> int:
    return sum(1 for m in made if m.result == tagging.CREATED)


def publish_stopped(tool: str, exc: tagging.PublishStopped) -> dict:
    """公開の停止の結果（止まったコミット・作った件数・再実行の打ち方。伏せ字の当たりは値を出さない）。"""
    detail = (
        f"コミット {exc.revision} で公開を止めた（このコミットのタグと GitHub Release は作っていない。前のコミットで {created_count(exc.made)} 件作った）: "
        f"{exc}。原因を直し、この公開を起動した workflow の実行を再実行する（`gh run rerun <実行の番号> --failed`。"
        "workflow_dispatch の step=publish は使わない）"
    )
    if exc.hits:
        detail += (
            "。当たった値が版上げの PR の本文にあるなら本文を直さず（コミットの値と合わなくなる）、release の手順の"
            "「止まったバージョンの変更点の届け方」に従う（書き写す文は `ndf release-steps notes-check` で確かめる）"
        )
    items = [m.item() for m in exc.made]
    items += [{"kind": "redacted", "unit": unit, "line": line, "rule": rule} for unit, line, rule in exc.hits]
    return result.stopped(tool, exc.kind, detail, items=items)


def rebuilt(tool: str, number: int, got: notes.Rebuilt) -> dict:
    """組み直しの結果（単位ごとの項目と、承認し直しの知らせ）。"""
    items = [{"kind": "unit", "name": n.unit, "version": n.version, "pulls": list(n.pulls), "notes_sha256": n.sha256} for n in got.notes]
    outputs = {"changed": got.changed, "head": got.head, "approval_reset": got.approval_reset}
    detail = (
        f"#{number} の変更点を組み直した（{got.head[:12]}）" if got.changed else f"#{number} の変更点は含む PR の本文と同じで、何も変えない"
    )
    if got.approved:
        detail = f"{detail}。{notes_decide.reset_notice(got.approved)}"
    return result.result(tool, result.OK, detail, items, outputs=outputs)


def body_unwritten(tool: str, exc: notes.BodyUnwritten) -> dict:
    """組み直しでコミットを足した後に本文を書けなかった停止（`outputs` は成功したときと同じ値を持つ）。"""
    detail = f"{exc}。{notes_decide.reset_notice(exc.approved)}" if exc.approved else str(exc)
    return result.stopped(tool, "github", detail, outputs={"changed": True, "head": exc.head, "approval_reset": exc.approval_reset})


def redaction_checked(tool: str, hits: list[tuple[int, str]]) -> dict:
    """`notes-check` の結果（伏せ字の規則に当たった行と規則。値は出さない）。"""
    if not hits:
        return result.result(tool, result.OK, "伏せ字の規則に当たる所は無い（秘密の環境変数の値は、打つ環境にあるものだけを調べた）")
    items = [{"kind": "redacted", "line": line, "rule": rule} for line, rule in hits]
    return result.stopped(tool, "precondition", f"伏せ字の規則に当たる所が {len(items)} 件ある。値を除いて打ち直す", items=items)
