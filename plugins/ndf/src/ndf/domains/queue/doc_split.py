"""`ndf supervisor` が、衝突しやすい文書を断片で管理する形へ切り替える Issue を作る（#6837）。AI は呼ばない。

`queue.doc-split` の間隔ごとに計画のリポジトリを見て（`doc_split_world.look_docs`）、断片になっていない対象の文書があれば Issue を 1 件作る。
起票した Issue はほかの Issue と同じく流してよい範囲へ入れ（`filed`）、差分の棚卸しに順位を付けさせ、判断へ出来事として渡す。PR はそのリポジトリの
ふつうの検査と承認を通る。次のどれかに当たれば作らず、理由を計画の `DOC_SPLIT` の `said` に残す（`--status` の `doc_split`）。

- 設定で切ってある・対象の文書が無い
- 前に作った切り替えの Issue が開いている（ほかのマシンが作ったものも含む）
- 開いている PR が多い（待つ PR のすべてと衝突する）
- 前の Issue に載せた文書だけが残る（Issue を閉じても切り替わらなかった文書を、繰り返し起票しない）
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf import contracts
from ndf.contracts import limits
from ndf.domains.queue.doc_split_world import ASSEMBLE, POLICY, TITLE_HEAD, SplitLook, SplitTarget
from ndf.domains.queue.filed import note_filed
from ndf.domains.queue.shape import DISCOVER_RANKS
from ndf.domains.records import doc_parts
from ndf.domains.run import record

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 計画のリポジトリの項目: 最後に見た時刻（`at`）・見た結果の文（`said`）・載せた文書ごとの Issue の番号（`issues`）
DOC_SPLIT = "doc_split"
BODY = "workflow/queue/doc_split_issue.md"
DAY = 24 * 3600
# まとめの文書の置き方の指示（まだ決まっていないリポジトリで選ばせる 2 つと、今の置き方を保つもの）
MODES = "workflow/queue/doc_split_modes.json"


def _split_issue(look: SplitLook, chosen: Sequence[SplitTarget], left: int) -> tuple[str, str]:
    """切り替えの Issue の題と本文。`left` は次の Issue に回す文書の数。"""
    more = f" ほか {len(chosen) - 1} 件" if len(chosen) > 1 else ""
    modes = contracts.load_json(MODES)
    fresh_mode = modes[doc_parts.RELEASE if look.releases else doc_parts.UNTRACKED]
    body = contracts.load_text(BODY).format(
        days=f"{limits.seconds(POLICY) / DAY:g}",
        base=look.base,
        pulls=limits.value(POLICY, "pulls"),
        conflicts=limits.value(POLICY, "conflicts"),
        rows="\n".join(f"| `{t.path}` | {t.pulls} | {t.conflicts} | {t.how} |" for t in chosen),
        later=f"\nPR が大きくなりすぎないよう、残りの {left} 件はこの Issue が閉じた後の別の Issue で切り替える。\n" if left else "",
        mode=fresh_mode if look.keep is None else modes["keep"].format(mode=look.keep),
    )
    return f"{TITLE_HEAD}{chosen[0].path}{more}", body


def _passed_text(look: SplitLook) -> str:
    return "".join(f" / {path}: {why}" for path, why in look.passed)


def _file_if_needed(world: World, main: str, issues: dict[str, int]) -> tuple[str, Optional[int]]:
    """切り替えが必要なら Issue を作り、載せた文書を `issues` に足す。見た結果の文と、作った Issue の番号（作らなければ None）を返す。"""
    look = world.split_look(main)
    if look.off:
        return "設定の workflow.split_docs で切ってある", None
    fresh = [t for t in look.targets if t.path not in issues]
    if not look.targets:
        return f"切り替えの必要な文書が無い{_passed_text(look)}", None
    if (number := world.split_open(main)) is not None:
        return f"切り替えの Issue #{number} が開いている", None
    if not fresh:
        asked = "・".join(f"{t.path}（#{issues[t.path]}）" for t in look.targets)
        return f"前の Issue で切り替わらなかった文書だけが残っている: {asked}", None
    waiting, most = world.open_pull_count(main), int(limits.value(POLICY, "pending"))
    if waiting > most:
        return f"開いている PR が {waiting} 本あるので、{most} 本以下になるまで始めない（対象の文書 {len(fresh)} 件）", None
    apart = [t for t in fresh if t.how != ASSEMBLE]  # まとめの文書の置き方に合わせる文書は、設定 1 つでまとめて済むので数えない
    later = {t.path for t in apart[int(limits.value(POLICY, "count")) :]}
    chosen = [t for t in fresh if t.path not in later]
    number = world.umbrella(main, *_split_issue(look, chosen, len(later)))
    issues.update({t.path: number for t in chosen})
    return f"{len(chosen)} 件の文書を切り替える Issue #{number} を作った{_passed_text(look)}", number


def _looked_lately(kept: Mapping[str, Any]) -> bool:
    if kept["at"] is None:
        return False
    return (datetime.now(timezone.utc) - datetime.fromisoformat(kept["at"])).total_seconds() < limits.value(POLICY, "interval")


def observe_split(world: World, main: str, entry: dict[str, Any], paused: bool = False) -> list[str]:
    """間隔がたっていれば文書を見て、必要なら切り替えの Issue を作る（中断の間 `paused` と、計画から外す途中は見ない）。判断へ渡す出来事を返す。"""
    kept = entry.get(DOC_SPLIT)  # 前のバージョンの計画は項目を持たない
    if kept is None:
        kept = {"at": None, "said": None, "issues": {}}
    if entry["leaving"] or paused or _looked_lately(kept):
        return []
    issues, number = dict(kept["issues"]), None
    try:
        said, number = _file_if_needed(world, main, issues)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git・GitHub のどの失敗でも、計画は止めずに次の間隔で見直す
        said = f"衝突しやすい文書を見られない: {type(exc).__name__}: {exc}"
        print(f"{main} の{said}", file=sys.stderr, flush=True)
    entry[DOC_SPLIT] = {"at": record.now(), "said": said, "issues": issues}
    if number is None:
        return []
    note_filed(entry, [number])  # 周の終わりに流してよい範囲へ入れる（#6683）
    entry[DISCOVER_RANKS] = sorted({*entry[DISCOVER_RANKS], number})  # 課題発見と同じ差分の棚卸しに順位を付けさせる
    return [f"衝突しやすい文書を断片へ切り替える Issue #{number} を作った（ほかの Issue と同じく、待機へ入れるかを決める）"]
