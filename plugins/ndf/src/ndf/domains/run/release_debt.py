"""バージョンを出した後の、負債とフィーチャートグルの測定と起票（`ndf run --release` の終わり。#5800・#6710）。

バージョンは出し済みなので、どの失敗でも止めずに理由を返す。
"""

from __future__ import annotations

from typing import Any

from ndf.adapters import github
from ndf.core import places
from ndf.core.sub_repository import read_rule
from ndf.domains.release import gather, ndf_settings
from ndf.domains.run import debt, debt_audit, flag_debt, trackers
from ndf.domains.run.release_base import Run


# 負債を測らなかった理由（`skipped`）
UNCHOSEN = "メインリポジトリの設定（queue.sub_patrols）が、このサブリポジトリの負債の測定を選んでいないので、測らず起票しない"


def debt_row(run: Run, filed: trackers.Tracker, version: str, pull: github.Pull) -> dict[str, Any]:
    """出した後の負債の測定（`_check_debt`・`_check_flags`）の結果。サブリポジトリでは、計画が残した
    決まり（`read_rule`。メインリポジトリの設定）が負債の測定を選んでいなければ、測らず起票もしない（#7103・#7270）。

    バージョンは出し済みなので、決まりを読めなくても止めずに理由を返す。"""
    try:
        if read_rule(places.resolve("ndf-run", run.git.workdir())) is False:
            return {"skipped": UNCHOSEN}
    except (OSError, ValueError) as exc:
        return {"error": f"サブリポジトリかを読めないので測らない: {exc}"}
    return {**_check_debt(run, filed, version, pull), **_check_flags(run, filed, version, pull)}


def _check_debt(run: Run, filed: trackers.Tracker, version: str, pull: github.Pull) -> dict[str, Any]:
    """前のバージョンから `version`（版上げの PR のマージ）までの負債を測り、超えたらリファクタリングの Issue を起票する。測ったマージを測りの記録に残す。

    バージョンは出し済みなので、測れなくても止めずに理由を返す。前のバージョンが分からなければ測らず、起票もしない（#6682）。"""
    try:
        gather.fetch(run.git, run.remote, run.target)
        until, published = pull.merge_sha, gather.RemoteTags(run.git, run.remote)
        store = run.store(run.git.workdir())
        since = gather.measured_prev(run.git, store, run.formats, run.unit, f"{until}^1", published)
        if since is None:
            return {"skipped": debt.UNKNOWN_PREV}
        settings = ndf_settings.load_at(run.git, until).debt
        measured = debt.measure_span(run.git, since, until, settings, run.strategy.production, run.formats)
        reasons = debt.exceeded(measured, settings)
        out = {
            "net_lines": measured.net,
            "complex": len(measured.after.complex_functions(settings["max_complexity"])),
            "duplicates": len(measured.after.blocks),
            "hot": measured.hot[:5],
            "unmeasured": [g._asdict() for g in measured.after.gaps],
            "exceeded": reasons,
            "issue": "",
        }
        if reasons:
            commits = run.git.run("rev-list", "--count", f"{since}..{until}").strip()
            span = f"{run.unit.name} の前のバージョン（{since[:12]}）から v{version}（{until[:12]}）までの {commits} コミット"
            stopped = debt_audit.stopped_places(places.resolve("ndf-run", run.git.workdir()))
            text = debt.body(measured, reasons, span, settings, debt.refactoring_bugs(run.hub, measured.pulls), stopped)
            if text:
                out["issue"] = _file_debt(run, filed, version, text, until)
            else:
                out["unfiled"] = debt.NOTHING_TO_REDUCE
        # 巡回の測りがこの版上げのマージから続けて比べる（#6685）
        debt.write_measured(places.resolve("ndf-run", run.git.workdir()), until, debt.RELEASED, out["issue"])
        return out
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、出したバージョンの結果は返す
        return {"error": f"{type(exc).__name__}: {exc}"}


def _check_flags(run: Run, filed: trackers.Tracker, version: str, pull: github.Pull) -> dict[str, Any]:
    """`version` までに外す時機を過ぎたフィーチャートグルを数えて起票し、負債の結果に足す `flags` を返す。無ければ空（#6710）。

    `_check_debt` が版上げのマージを取得した後に呼ぶ。負債を測れなくても数え、数えられなくても止めずに理由を `flags_error` に返す。"""
    try:
        flags = flag_debt.read_flags(run.git, pull.merge_sha, run.unit.dir)
        if not flags:
            return {}
        named = ((run.formats.version_of_tag(run.unit.name, t), t) for t in gather.RemoteTags(run.git, run.remote).names())
        commits = {v: f"{t}^{{commit}}" for v, t in named if v is not None} | {version: pull.merge_sha}
        found = flag_debt.due_flags(flags, version, commits, lambda v: gather.committed_at(run.git, commits[v]))
        rows = flag_debt.file_due(filed, found, version, gather.committed_at(run.git, pull.merge_sha))
        return {"flags": rows} if rows else {}
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、出したバージョンの結果は返す
        return {"flags_error": f"{type(exc).__name__}: {exc}"}


def _file_debt(run: Run, filed: trackers.Tracker, version: str, text: str, until: str) -> str:
    """負債のリファクタリングの Issue の URL。同じユニットの版上げの題か巡回の題の開いた Issue があれば起票せず、題と本文を最新の測定で
    書き直し、測りの差をコメントに残す。`ndf run` が流している最中の Issue なら、書き直さずにコメントだけ足す。無ければ起票する（#6534・#6685）。"""
    title = debt.TITLE.format(unit=run.unit.name, version=version)
    row = debt.latest_open((row for row in filed.open_rows() if filed.is_mine(row)), run.unit.name)
    if row is None:
        return filed.file(title, text, gather.committed_at(run.git, until))
    return debt.rewrite_open(filed, row, debt.Rewrite(title, text), debt.running_by_lock(run.git, run.remote))
