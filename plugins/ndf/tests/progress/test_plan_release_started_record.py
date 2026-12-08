"""開始の記録（`release_assembly_started`）の読み方の今の振る舞い（I-002 の前の固定）。

読む側は 3 か所ある: `release_settle._started_of`（`ready` の世代の記録を探す）、`release_assemble.phase` の `watched`
（同じ世代の記録の `prs` があるか）、`release_assemble._bundle_sent`（`prs` の番号の集合）。
"""

from __future__ import annotations

import pytest

from ndf.progress import lane
from ndf.progress.plan import RELEASE_KIND, RELEASE_READY
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import release_settle as rs

H1, H2 = "1" * 40, "2" * 40


def _req(key, kind, **body):
    return lane.Request(key, None, {"kind": kind, **body}, "理由")


def _ready(generation=1):
    return _req("request-2", RELEASE_READY, generation=generation, batch=["request-1"])


def _view(ready, assemblies):
    reqs = {"request-1": _req("request-1", RELEASE_KIND), ready.key: ready}
    return lane.PlanView("m", "p", lane.RUNNING, (), {}, None, requests=reqs, assemblies=tuple(assemblies))


def _started(generation, **extra):
    return {"generation": generation, "batch": ["request-1"], "level": "", **extra}


# --- _started_of: ready の世代の記録を探す ------------------------------------------------------------


def test_started_of_picks_the_record_of_the_ready_generation_not_the_last():
    first, second = _started(1, prs=[f"3@{H1}"]), _started(2, prs=[f"4@{H2}"])
    ready = _ready(1)
    assert rs._started_of(_view(ready, [first, second]), ready) is first


def test_started_of_is_none_without_a_record_of_the_generation():
    ready = _ready(3)
    assert rs._started_of(_view(ready, [_started(1), _started(2)]), ready) is None
    assert rs._started_of(_view(ready, []), ready) is None


def test_started_of_takes_the_first_record_when_a_generation_repeats():
    first, again = _started(1, prs=[f"3@{H1}"]), _started(1, prs=[f"4@{H2}"])
    ready = _ready(1)
    assert rs._started_of(_view(ready, [first, again]), ready) is first


# --- phase の watched: 同じ世代の記録の prs があるか ---------------------------------------------------


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"prs": [f"3@{H1}"]}, True),
        ({"prs": []}, False),
        ({"prs": None}, False),
        ({}, False),
    ],
)
def test_watched_follows_the_prs_of_the_ready_generation(extra, expected):
    view = _view(_ready(1), [_started(1, **extra)])
    assert ra.phase(view)["watched"] is expected


def test_watched_reads_the_ready_generation_not_the_last_record():
    view = _view(_ready(1), [_started(1, prs=[f"3@{H1}"]), _started(2)])
    assert ra.phase(view)["watched"] is True
    view = _view(_ready(2), [_started(1, prs=[f"3@{H1}"]), _started(2)])
    assert ra.phase(view)["watched"] is False


def test_watched_is_false_without_a_record_of_the_ready_generation():
    view = _view(_ready(3), [_started(1, prs=[f"3@{H1}"])])
    assert ra.phase(view)["watched"] is False


def test_watched_reads_the_first_record_when_a_generation_repeats():
    view = _view(_ready(1), [_started(1), _started(1, prs=[f"3@{H1}"])])
    assert ra.phase(view)["watched"] is False


# --- 番号の集合: _pinned_numbers と _bundle_sent が同じ記録から同じ番号を読む ------------------------------


@pytest.mark.parametrize(
    ("started", "numbers"),
    [
        (_started(1, prs=[f"3@{H1}", f"12@{H2}"]), {3, 12}),
        (_started(1, prs=[]), set()),
        (_started(1), set()),
        (None, set()),
    ],
)
def test_pinned_numbers_of_the_ready_generation(started, numbers):
    ready = _ready(1)
    view = _view(ready, [] if started is None else [started])
    assert rs._pinned_numbers(rs._started_of(view, ready)) == numbers


def test_bundle_sent_accepts_only_branches_within_the_prs_numbers():
    started = _started(1, prs=[f"3@{H1}", f"12@{H2}"])
    assert ra._bundle_sent("release/bundle-3-12", started) is True
    assert ra._bundle_sent("release/bundle-3", started) is True
    assert ra._bundle_sent("release/bundle-3-13", started) is False
    # まとめの PR の書式でないブランチ（版上げの PR）は prs を読まずに真
    assert ra._bundle_sent("release/v1.0.1", _started(1)) is True
