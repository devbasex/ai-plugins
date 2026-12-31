"""runner 内蔵の Core Web Vitals (Web Vitals) 計測モジュール。

Core Web Vitals は Google が定義する「ユーザ体感パフォーマンス指標」群で、
本モジュールは以下の 4 指標を計測する:

- **LCP** (Largest Contentful Paint): 最大コンテンツ描画時間 (体感ロード速度)
- **CLS** (Cumulative Layout Shift): 累積レイアウトずれ量 (視覚的安定性)
- **TTFB** (Time To First Byte): 初バイト到達時間 (サーバ応答速さ)
- **longest_task** (Long Tasks API): 観測した最長タスクのミリ秒値 (応答性代理指標)

`scripts/check_cwv.py` (CLI) はこのモジュールの薄いラッパで、runner からは
`measure_page(page)` を直接呼び出して `EvidenceCollectors.web_vitals_metrics` に
格納する。

page_role が `lp / list / dashboard` のとき runner が自動実行する
(config.web_vitals.auto_roles で上書き可能)。

注意:
- INP は実 user 入力ベースの指標であり Playwright で完全再現は不可能。
  `longest_task_ms` (50ms 超を 1 件以上検出) を「応答性低下の代理指標」として記録
  するが、INP の代わりにはならない。
- 計測は page.evaluate で 5 秒間 PerformanceObserver を回す ため、testcase の
  最後 (全 step 実行後) に呼ぶこと。
"""

from __future__ import annotations

from typing import Any

from playwright.sync_api import Page


# web.dev 公式閾値 (75 percentile 基準)
THRESHOLDS: dict[str, dict[str, float]] = {
    "lcp_ms": {"good": 2500, "poor": 4000},
    "cls": {"good": 0.1, "poor": 0.25},
    "ttfb_ms": {"good": 800, "poor": 1800},
    "longest_task_ms": {"good": 50, "poor": 200},
}

# 指標 → (_PERF_JS が返すキー, 計測に使う PerformanceObserver の種類)
_SOURCES: dict[str, tuple[str, str]] = {
    "lcp_ms": ("lcp", "largest-contentful-paint"),
    "cls": ("cls", "layout-shift"),
    "ttfb_ms": ("ttfb", "navigation"),
    "longest_task_ms": ("longest_task", "longtask"),
}

# page_role × Web Vitals 自動実行のデフォルト対象。インタラクション主体 (form / cart) は
# 過度な負荷になるため除外し、初回表示性能が UX に直結する role に限定する。
DEFAULT_AUTO_ROLES: frozenset[str] = frozenset({"lp", "list", "dashboard", "search"})


# Crit-1 (amazon-q-developer 指摘): JS 内の "5000" を `str.replace` する旧実装は
# JS 中に同じ数値が他出現すると壊れる fragile な置換だった。`page.evaluate` の
# arg 経由で `observeMs` を渡し、JS 関数引数として明示的に bind する。
_PERF_JS = r"""
(observeMs) => new Promise((resolve) => {
    const result = {lcp: null, cls: 0, longest_task: 0, ttfb: null};
    const supported = new Set(globalThis.PerformanceObserver?.supportedEntryTypes ?? []);

    const observe = (type, onEntry) => {
        try {
            new PerformanceObserver((list) => list.getEntries().forEach(onEntry)).observe({type, buffered: true});
        } catch (e) {
            supported.delete(type);
        }
    };

    observe('largest-contentful-paint', (entry) => { result.lcp = entry.startTime; });
    observe('layout-shift', (entry) => { if (!entry.hadRecentInput) result.cls += entry.value; });
    observe('longtask', (entry) => { result.longest_task = Math.max(result.longest_task, entry.duration); });

    const nav = performance.getEntriesByType('navigation')[0];
    if (nav) result.ttfb = nav.responseStart - nav.requestStart;

    setTimeout(() => resolve({...result, supported: [...supported]}), observeMs);
});
"""


def measure_page(page: Page, *, observe_ms: int = 5000) -> dict[str, float | None]:
    """既にロード済みの Page で Core Web Vitals を `observe_ms` ミリ秒観察し、metrics dict を返す。

    Returns: `{"lcp_ms": float, "cls": float, "ttfb_ms": float, "longest_task_ms": float}`
            ブラウザーが対応していない metric は None。対応しているが値が出なかった metric は dict から除外される。

    対応していない種類は、監視しても例外が出ないことがあり、初期値の 0 が残る。そのため、対応しているかは
    ブラウザーが返す一覧 (`PerformanceObserver.supportedEntryTypes`) で決める。

    計測そのものの失敗は例外のまま伝える。空の dict にすると ``passed`` が True になり、
    呼出側が未検査を合格と区別できない。
    """
    raw: dict[str, Any] = page.evaluate(_PERF_JS, int(observe_ms))

    out: dict[str, float | None] = {}
    for metric, (key, entry_type) in _SOURCES.items():
        if entry_type not in raw["supported"]:
            out[metric] = None
        elif raw[key] is not None:
            out[metric] = float(raw[key])
    return out


def unsupported(metrics: dict[str, float | None]) -> list[str]:
    """``measure_page`` の結果のうち、ブラウザーが対応しておらず測れなかった metric の名前。"""
    return [k for k, v in metrics.items() if v is None]


def judge(metric: str, value: float | None) -> str:
    """値を `good` / `needs-improvement` / `poor` / `unknown` に分類する。"""
    if value is None:
        return "unknown"
    th = THRESHOLDS.get(metric)
    if not th:
        return "unknown"
    if value <= th["good"]:
        return "good"
    if value <= th["poor"]:
        return "needs-improvement"
    return "poor"


def passed(metrics: dict[str, float | None]) -> bool:
    """すべての metric が good または needs-improvement なら True (poor が 1 件でも あれば False)。"""
    return all(judge(k, v) != "poor" for k, v in metrics.items())


def should_auto_measure(
    page_roles: list[str],
    *,
    auto_roles: frozenset[str] = DEFAULT_AUTO_ROLES,
) -> bool:
    """testcase の page_role に基づき Web Vitals を自動計測すべきか判定する。"""
    return any(r in auto_roles for r in page_roles)
