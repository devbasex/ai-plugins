"""Codex の相手役の単価表（#2944）。"""

from __future__ import annotations

from datetime import timedelta


from ndf.adapters import experiment_rows
from ndf.adapters import model_choice as mc

DEFAULT = experiment_rows.codex_prices()["default_model"]


def test_every_price_row_has_the_four_prices():
    table = experiment_rows.codex_prices()
    assert DEFAULT in table["models"] and table["source"].startswith("https://") and table["fetched"]
    assert all(set(p) == {"input", "cached_input", "cache_write", "output"} for p in table["models"].values())


def test_an_unpriced_row_of_a_model_that_is_priced_now_is_not_counted():
    """単価表に後から載ったモデルは、割り付けの `uniform` の判定と report の表示に数えない。"""
    where = mc.Where("r", "review", "codex", "k")
    now = mc.utc_now()
    assign = {"kind": "assign", "at": now.isoformat(), "assign_id": "a1", **where.__dict__}
    rows = [assign, *({"kind": "unpriced", "assign_id": "a1", "model": m} for m in (DEFAULT, "no-such-model"))]
    assert experiment_rows.unpriced_models(rows, where, now - timedelta(days=1)) == ["no-such-model"]
