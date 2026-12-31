"""`ndf settings upgrades`: NDF の新しいバージョンへの対応の項目を示し、済んだ対応を `.ndf/upgrades.json` に記録する（#6855）。

    ndf settings upgrades [--root <リポジトリ>]                              残る項目の手順と、--apply で書くものを示す（書かない）
    ndf settings upgrades --apply <ハッシュ>                                 旧いキーを書き換え、済みと当てはまらない項目をまとめて記録する
    ndf settings upgrades --done <ID>                                       手順で対応した項目を、済んだかを確かめてから記録する
    ndf settings upgrades --decline <ID> --reason <理由>                     行わないと決めた項目を、理由とともに記録する

書く設定は旧いキーの書き換え（`migration`）だけである。ほかの項目の値は、手順を読んだ AI か人が決めて書く。利用者が書いた値には触れない。
項目ごとに記録するので、途中で止まっても、次は残りだけが出る。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import identity
from ndf.contracts import result, settings_renames
from ndf.core import settings as core
from ndf.core import upgrades
from ndf.core.canonical_digest import sha256_of
from ndf.domains.settings import migration, scopes, write

TOOL = scopes.TOOL
# 下位のコマンドの名前
NAME = "upgrades"
UNREADABLE = (*migration.UNREADABLE, upgrades.UpgradeError, core.SettingsError, write.Refused)


def _roots_of(root: Path) -> tuple[Path, Path]:
    """作業場所とメインディレクトリ。リポジトリの外なら `SettingsError`。"""
    opened = scopes.opened_at(root)
    if opened.top is None or opened.main is None:
        raise core.SettingsError("git のリポジトリの外なので、対応を記録する所が無い")
    return opened.top, opened.main


def _repo_at(top: Path) -> upgrades.Repo:
    repo = upgrades.folder_repo(top)
    return repo._replace(old_keys=lambda: settings_renames.any_old_keys(repo.read))


def _upgrade_item(found: upgrades.Found) -> dict[str, Any]:
    """結果 JSON の 1 件。手順は、これから対応する項目にだけ載せる（済んだ項目で出力を増やさない）。"""
    item, row = found.item, found.recorded
    out: dict[str, Any] = {"kind": "upgrade", "id": item.id, "state": found.state, "recorded": row is not None, "since": item.since}
    if row is not None and "reason" in row:
        out["reason"] = row["reason"]
    if found.state == upgrades.OPEN:
        out |= {"gain": item.gain, "steps": item.steps, "approval": item.approval}
    if found.state == upgrades.ELSEWHERE:
        out |= {"gain": item.gain, "elsewhere": item.elsewhere}
    return out


def _settled_unrecorded(found: list[upgrades.Found]) -> dict[str, str]:
    """今の設定から、済みか当てはまらないと決まり、まだ記録していない項目の ID → 判定。"""
    return {f.item.id: f.state for f in found if f.recorded is None and f.state in upgrades.SETTLED}


def _planned(top: Path) -> tuple[list[migration.Target], list[upgrades.Found], Optional[str]]:
    """旧いキーの書き換え・項目ごとの判定・`--apply` で書くもののハッシュ（無ければ None）。"""
    changed = [t for t in migration.read_targets(top) if t.patch]
    found = upgrades.survey_items(_repo_at(top))
    marks = _settled_unrecorded(found)
    digest = sha256_of({"patches": migration.patch_rows(changed), "marks": marks}) if changed or marks else None
    return changed, found, digest


def _listing(top: Path) -> dict[str, Any]:
    changed, found, digest = _planned(top)
    left = sum(f.state == upgrades.OPEN for f in found)
    items = [*migration.patch_items(changed), *map(_upgrade_item, found)]
    metrics = {**scopes.stamp(), "open": left}
    if digest is None:
        return result.result(TOOL, result.OK, f"残る項目は {left} 件" if left else "残る項目は無い", items, metrics)
    summary = (
        f"残る項目は {left} 件。--apply で、旧いキーを {len(changed)} 件のファイルで書き換え（差分は items）、"
        f"済みか当てはまらない項目 {len(_settled_unrecorded(found))} 件を記録する"
    )
    routes = {"approved": result.command(TOOL, NAME, "--root", str(top), "--apply", digest)}
    return result.result(TOOL, result.GATE, summary, items, {**metrics, "digest": digest}, routes=routes)


def _put_rows(top: Path, main: Path, rows: Mapping[str, Mapping[str, Any]]) -> None:
    """記録に行を足す（同じ ID は置き換え、ほかの行は知らない ID も残す）。同じ判定と理由の行は書き直さない。

    書いた後の `_listing` が読むものを先に読み、読めない設定があれば書く前に止まる。"""
    _planned(top)
    version = identity.version_of(identity.ROOT)

    def with_rows(before: upgrades.Record) -> upgrades.Record:
        fresh = {k: {**row, "ndf_version": version} for k, row in rows.items() if not _same_decision(before.items.get(k), row)}
        return before._replace(items=with_fresh(before.items, fresh)) if fresh else before

    change_record(top, main, with_rows)


def with_fresh(rows: Mapping[str, Any], fresh: Mapping[str, Any]) -> dict[str, Any]:
    """`rows` に `fresh` を足し、名前の順に並べたもの（同じ名前は置き換える）。"""
    return dict(sorted({**rows, **fresh}.items()))


def change_record(top: Path, main: Path, change: Callable[[upgrades.Record], upgrades.Record]) -> None:
    """記録を排他の中で読み、`change` が返した中身に置き換える。変わらなければ書かない。"""
    path = top / core.SETTINGS_DIR / upgrades.RECORD
    with write.settings_lock(path, main):
        before = upgrades.whole_record(upgrades.folder_repo(top))
        after = change(before)
        if after != before:
            path.parent.mkdir(exist_ok=True)
            write.replace_file(path, write.settings_text(after.written()))


def _same_decision(before: Optional[Mapping[str, Any]], row: Mapping[str, Any]) -> bool:
    return before is not None and {k: v for k, v in before.items() if k != "ndf_version"} == dict(row)


def apply(top: Path, main: Path, digest: str) -> dict[str, Any]:
    """示したものと同じときだけ、旧いキーを書き換え、済みと当てはまらない項目を記録する。書くものが無ければ何も変えない。"""
    changed, _found, now = _planned(top)
    if now is None:
        return _listing(top)
    if now != digest:
        return result.stopped(TOOL, "refused", f"示した内容（{digest[:12]}…）と今の内容が違う。ndf settings upgrades で示し直す")
    if changed and (got := migration.write_targets(changed))["status"] != result.OK:
        return got
    _put_rows(top, main, {k: {"state": s} for k, s in _settled_unrecorded(upgrades.survey_items(_repo_at(top))).items()})
    return _listing(top)


def _item_named(name: str) -> upgrades.Item:
    item = next((i for i in upgrades.all_items() if i.id == name), None)
    if item is None:
        raise write.Refused("invalid", f"知らない項目: {name}。項目の ID は ndf settings upgrades が返す")
    return item


def done(top: Path, main: Path, name: str) -> dict[str, Any]:
    """項目を済みと記録する。今の設定で済んでいなければ断る。設定から決められない項目（`record_only`）は、打った人の判断で記録する。"""
    item = _item_named(name)
    if not item.record_only and not upgrades.is_done(item, _repo_at(top)):
        wanted = f"{'・'.join(item.set_any)} のどれも書いていない" if item.set_any else "旧いキーが残っている"
        raise write.Refused("refused", f"{name} はまだ済んでいない（{wanted}）。行わないなら --decline と --reason で記録する")
    _put_rows(top, main, {name: {"state": upgrades.DONE}})
    return _listing(top)


def decline(top: Path, main: Path, name: str, reason: Optional[str]) -> dict[str, Any]:
    """項目を行わないと、理由とともに記録する。"""
    _item_named(name)
    if reason is None or not reason.strip():
        raise write.Refused("invalid", "行わない理由を --reason で書く")
    _put_rows(top, main, {name: {"state": upgrades.DECLINED, "reason": reason.strip()}})
    return _listing(top)


def run(root: Path, digest: Optional[str], finished: Optional[str], declined: Optional[str], reason: Optional[str]) -> dict[str, Any]:
    """引数に当たる操作を 1 つ行う。設定か記録を読めなければ、何も書かずに止まる。"""
    try:
        top, main = _roots_of(root)
        if digest is not None:
            return apply(top, main, digest)
        if finished is not None:
            return done(top, main, finished)
        if declined is not None:
            return decline(top, main, declined, reason)
        return _listing(top)
    except UNREADABLE as exc:
        kind = exc.kind if isinstance(exc, write.Refused) else "invalid"
        return result.stopped(TOOL, kind, str(exc))
