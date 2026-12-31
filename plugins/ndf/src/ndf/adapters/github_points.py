"""GitHub の GraphQL の点数の記録と、上限で断られたことの共有（#7856）。

- 要求ごとに 1 行を、書き込みの順番の記録（`write_gate`）と同じ保存先の `graphql-points/<UTC の日付>.jsonl` へ足す。持つのは時刻・`ndf` の
  サブコマンド・用途（アダプターの外でいちばん近い呼び手の関数の名前）・点数・断られたかだけで、クエリ・変数・応答・誤りの文は書かない
- 点数は、クエリに `rateLimit { cost }` を足して GitHub から読む。mutation には足せず、失敗した応答にも無いので、その行の点数は null にする
- 上限で断られたら `graphql-refused.json` に時刻を残す。残りの点数の表示は、断られている間も 0 にならないことがあるので使わない。
  消すのは、Issue を読む照会が通ったと確かめた計画の見張り（`queue.connection_world`）だけである
- 記録を読み書きできなくても、GitHub の要求は止めない
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from ndf import slot_pool
from ndf.adapters import write_gate
from ndf.adapters.github_limits import GRAPHQL, GitHubError
from ndf.adapters.run_log import diag
from ndf.contracts import limits

POINTS_DIR, REFUSED_FILE = "graphql-points", "graphql-refused.json"
# 点数を読む選択の別名（呼び手の選択と重ならない名前にし、応答から外してから返す）
COST = "ndfCost"
_MUTATION = re.compile(r"\s*mutation\b")
UNKNOWN = "不明"


def state_folder() -> Path:
    """記録の保存先。"""
    return write_gate.gate_path().parent


def with_cost(query: str) -> str:
    """クエリ `query` に、点数を読む選択を足した文。mutation はそのまま。"""
    return query if _MUTATION.match(query) else query.replace("{", f"{{ {COST}: rateLimit {{ cost }} ", 1)


class Meter:
    """1 回の要求の点数。GitHub が返さなければ None。"""

    points: Optional[int] = None

    def take(self, data: Any) -> None:
        """応答の `data` から点数の選択を外し、点数を覚える。"""
        found = data.pop(COST, None) if isinstance(data, dict) else None
        self.points = found["cost"] if found is not None else None


@contextmanager
def measured_request(folder: Path) -> Iterator[Meter]:
    """中で送る 1 回の要求を `folder` に記録する。送り出す前の失敗と、読み込みの期限切れ（`Expired`）は記録しない。"""
    meter, purpose = Meter(), _caller()
    try:
        yield meter
    except GitHubError as exc:
        if not exc.unsent:
            _write_points_row(folder, purpose, meter.points, is_refused=exc.quota == GRAPHQL)
        raise
    _write_points_row(folder, purpose, meter.points, is_refused=False)


def _caller() -> str:
    """アダプターの外でいちばん近い呼び手の、モジュールと関数の名前。"""
    frame = sys._getframe(1)
    while frame is not None:
        module = frame.f_globals["__name__"]
        if module.startswith("ndf.") and not module.startswith("ndf.adapters."):
            name = frame.f_code.co_qualname.split(".<locals>")[0]
            return f"{module.removeprefix('ndf.').removeprefix('domains.')}.{name}"
        frame = frame.f_back
    return UNKNOWN


def _running_subcommand() -> str:
    """このプロセスの `ndf` のサブコマンド。`ndf` として起動していなければ「不明」（ほかのプログラムの引数は書かない）。"""
    is_ndf = Path(sys.argv[0]).parts[-2:] == (__name__.split(".")[0], "__main__.py")
    return sys.argv[1] if is_ndf and len(sys.argv) > 1 else UNKNOWN


def _write_points_row(folder: Path, purpose: str, points: Optional[int], is_refused: bool) -> None:
    now = datetime.now(UTC)
    row = {
        "at": now.isoformat(timespec="milliseconds"),
        "command": _running_subcommand(),
        "purpose": purpose,
        "points": points,
        "refused": is_refused,
    }
    path = folder / POINTS_DIR / f"{now.date().isoformat()}.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            _drop_old_days(path.parent, now.date())
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        if is_refused:
            slot_pool.write_json(folder / REFUSED_FILE, {"at": now.isoformat()})
    except OSError as exc:
        diag(f"GraphQL の点数の記録を書けない（続ける）: {folder}: {exc}", kind="github_points")


def _drop_old_days(points_dir: Path, today: date) -> None:
    """保持の日数を超えた日のファイルを消す。"""
    oldest = today - timedelta(seconds=limits.seconds("run-log.keep"))
    for path in points_dir.glob("*.jsonl"):
        if path.stem < oldest.isoformat():
            path.unlink(missing_ok=True)


def refused_at(folder: Path) -> Optional[str]:
    """GraphQL の要求が最後に上限で断られた時刻。通ると確かめた後なら None。"""
    found = slot_pool.read_json(folder / REFUSED_FILE)
    return None if found is None else str(found["at"])


def clear_refused(folder: Path, at: str) -> None:
    """時刻 `at` に断られた後に、要求が通ったと残す。確かめの間に新しく断られていれば、消さない。"""
    if refused_at(folder) == at:
        (folder / REFUSED_FILE).unlink(missing_ok=True)


def totals(folder: Path, since: datetime) -> list[dict[str, Any]]:
    """`since` から後の、サブコマンドと用途ごとの合計。点数の多い順（同じなら要求の多い順）。
    `request_count` は要求の数、`refused` は上限で断られた数、`unmeasured` は断られていないが GitHub が点数を返さなかった数。"""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for row in _requests_since(folder, since):
        key = (row["command"], row["purpose"])
        total = found.setdefault(
            key, {"command": key[0], "purpose": key[1], "points": 0, "request_count": 0, "refused": 0, "unmeasured": 0}
        )
        total["points"] += 0 if row["points"] is None else row["points"]
        total["request_count"] += 1
        total["refused"] += row["refused"]
        total["unmeasured"] += row["points"] is None and not row["refused"]
    return sorted(found.values(), key=lambda t: (-t["points"], -t["request_count"], t["command"], t["purpose"]))


def _requests_since(folder: Path, since: datetime) -> Iterator[dict[str, Any]]:
    since = since.astimezone(UTC)
    for path in sorted((folder / POINTS_DIR).glob("*.jsonl")):
        if path.stem < since.date().isoformat():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if datetime.fromisoformat(row["at"]) >= since:
                yield row
