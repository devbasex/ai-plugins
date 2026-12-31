"""`ndf run` の作業場所づくりの前のディスクの空きの確認と、足りないときに空きを作る手順（#5799）。

空きの確認は `ndf.core.disk_space`（#5008）で、作業場所の保存先と記録の保存先を確かめる。下限を下回れば、次の順に空きを作り、
そのつど確かめ直す。消すのはスクリプトで、NDF が作ったものだけ（AI に消させない・`/persistent/ai` などは対象外）。

1. マージ済み・クローズ済みの作業場所とブランチを消す（`ndf worktree sweep`。#5766）
2. 動いているプロセスが使っていない古いバージョンのプラグインのキャッシュと venv を消す（今のバージョンと 1 つ前は残す。`stale`・#5890）
3. uv のキャッシュを `uv cache prune` で縮める（uv の既定のキャッシュと、NDF の `uv-cache`）
4. `ndf-run-*` の tmux のサーバーで、記録上どの Issue も流していないものを閉じる（`stale`・#5890）

それでも足りなければ `Failed` で止め、理由（空き・下限・確かめたディレクトリ・空けた量）を記録の `disk` と理由の文に残す。
止めた Issue の作業場所は再開に使うので消さない（このモジュールは作業場所を作る前にだけ呼ばれる）。
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Optional
from shutil import which

from ndf.contracts import limits
from ndf.core import disk_space, places
from ndf.domains.run import report, stale, trackers
from ndf.domains.run.flow import Job
from ndf.domains.run.outside import Failed
from ndf.domains.worktree import sweep

Run = Callable[..., subprocess.CompletedProcess[str]]
PRUNE_LIMITS = "worktree.uv-prune"


def _read_disk(dirs: Sequence[Path], main: Path) -> disk_space.Checked:
    try:
        return disk_space.check(dirs, main)
    except disk_space.FloorInvalid as exc:
        raise Failed(f"ディスクの空きの下限の設定が正しくないので作業場所を作らない: {exc}") from exc


def _free_sum(checked: disk_space.Checked) -> float:
    return sum(r.free_gib for r in checked.readings)


def prune_uv_cache(main: Path, run: Optional[Run] = None) -> list[str]:
    """uv の既定のキャッシュと、在れば NDF の `uv-cache` を `uv cache prune` で縮める。返すのは失敗の文。"""
    if which("uv") is None:
        return ["uv が無いので uv のキャッシュを縮めない"]
    run = run or subprocess.run
    envs = [{k: v for k, v in os.environ.items() if k != "UV_CACHE_DIR"}]
    try:
        own = places.resolve("uv-cache", main)
    except places.PlaceError:
        own = None  # NDF のキャッシュの場所が無いリポジトリでは既定のキャッシュだけ縮める
    if own is not None and own.is_dir():
        envs.append({**envs[0], "UV_CACHE_DIR": str(own)})
    return [e for e in (_prune_one(main, env, run) for env in envs) if e is not None]


def _prune_one(main: Path, env: dict[str, str], run: Run) -> Optional[str]:
    """`env` のキャッシュで `uv cache prune` を 1 回打つ。失敗の文か None。"""
    try:
        done = run(["uv", "cache", "prune"], cwd=str(main), env=env, capture_output=True, text=True, check=False,
                   timeout=limits.seconds(PRUNE_LIMITS))  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"uv cache prune を打てない: {exc}"
    return None if done.returncode == 0 else f"uv cache prune が {done.returncode} で終わった: {done.stderr.strip()[-500:]}"


def ensure_room(job: Job, dirs: Sequence[Path]) -> list[str]:
    """空きを確かめ、足りなければ空きを作る。足りれば警告の文を返し、作っても足りなければ `Failed`。"""
    checked = _read_disk(dirs, job.main)
    notes = disk_space.unreadable_lines(checked)
    job.data.pop("disk", None)  # 前に止めたときの記録を残さない
    if not checked.low:
        return notes
    before, tried = _free_sum(checked), []
    cleaners: list[tuple[str, Callable[[], list[str]]]] = [
        ("マージ済み・クローズ済みの作業場所とブランチを消す", lambda: _sweep_merged(job)),
        ("古いバージョンのプラグインのキャッシュと venv を消す", lambda: stale.clean_old_versions()),
        ("uv のキャッシュを縮める", lambda: prune_uv_cache(job.main)),
        ("Issue を流していない tmux のサーバーを閉じる", lambda: stale.close_idle_servers(job.main, job.folder)),
    ]
    for label, clean in cleaners:
        job.say(f"{disk_space.stop_reason(checked.low, '空きを作る')} → {label}")
        notes += clean()
        tried.append(label)
        checked = _read_disk(dirs, job.main)
        if not checked.low:
            job.say(f"空きが戻った（{_free_sum(checked) - before:.1f} GiB 空けた）")
            return notes
    freed = round(_free_sum(checked) - before, 1)
    job.save(disk={"items": disk_space.disk_items(checked), "dirs": [str(d) for d in dirs], "freed_gib": freed, "tried": tried})
    shown = "・".join(str(d) for d in dirs)
    raise Failed(f"{disk_space.stop_reason(checked.low, '作業場所を作らない')} 確かめたディレクトリ: {shown}。空けた量: {freed:.1f} GiB")


def _sweep_merged(job: Job) -> list[str]:
    try:
        in_use = partial(report.branch_in_use, job.folder, main=job.main)
        closed = trackers.closed_tickets(job.main, job.outside.pull_reader)
        return sweep.kept_notes(sweep.sweep(job.main, job.outside.pull_reader(), in_use, job.main, closed=closed))
    except Exception as exc:  # noqa: BLE001 外部コマンド: 片付けに失敗しても、次の手順で空きを作る
        return [f"空きを作る片付けに失敗した: {exc}"]
