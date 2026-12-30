"""axe-core で a11y 違反を検出する CLI (`playwright_kit.accessibility` モジュールの薄いラッパ)。

docs/checklists/checklist-common.md C1 (a11y) の自動走査用。runner はテストケース
内蔵で同 module を呼ぶため、本 CLI は外部 URL の単発スキャン専用。

Usage:
    python run_a11y_scan.py --url https://example.com
    python run_a11y_scan.py --url-list urls.txt --output a11y-report.json
    python run_a11y_scan.py --url https://example.com --storage-state alice.json --tags wcag22aa
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

# playwright_kit 配下を import 可能にする (skill 直下から呼ばれる前提)
_SKILL_ROOT = Path(__file__).resolve().parent.parent
if str(_SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(_SKILL_ROOT))

from playwright_kit.accessibility import DEFAULT_TAGS, is_available, scan_page  # noqa: E402
from playwright_kit.exit_codes import EXIT_NOT_CHECKED  # noqa: E402

AXE_MISSING = "axe-playwright-python が入っていないため検査できません"


def scan(
    url: str,
    *,
    storage_state: str | None = None,
    tags: list[str] | None = None,
    timeout_ms: int = 30_000,
    headless: bool = True,
) -> dict[str, Any]:
    """1 つの URL を走査する。検査できなかったときは `error` に理由を入れて返す。"""
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            ctx_kwargs: dict = {"ignore_https_errors": True}
            if storage_state:
                ctx_kwargs["storage_state"] = storage_state
            page = browser.new_context(**ctx_kwargs).new_page()
            page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
            page.wait_for_load_state("networkidle", timeout=timeout_ms)
            violations = scan_page(page, tags=tuple(tags or DEFAULT_TAGS))
            browser.close()
    except Exception as exc:
        return {"url": url, "error": str(exc) or repr(exc)}

    return {
        "url": url,
        "violations_count": len(violations),
        "violations": violations,
        "tags": tags or list(DEFAULT_TAGS),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="axe-core で a11y 違反を検出")
    parser.add_argument("--url", help="検査対象 URL")
    parser.add_argument("--url-list", type=Path, help="URL を 1 行 1 件で書いたファイル")
    parser.add_argument("--storage-state", default=None, help="ログイン済 storage_state.json")
    parser.add_argument("--tags", nargs="+", default=list(DEFAULT_TAGS), help=f"axe-core タグ (default: {list(DEFAULT_TAGS)})")
    parser.add_argument("--output", type=Path, default=None, help="JSON 出力先 (省略時 stdout)")
    parser.add_argument("--fail-on-violations", action="store_true", help="violations_count > 0 で exit 1")
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()

    if not args.url and not args.url_list:
        parser.error("--url または --url-list が必要です")

    urls = [line.strip() for line in args.url_list.read_text().splitlines() if line.strip()] if args.url_list else [args.url]

    if is_available():
        results = [scan(u, storage_state=args.storage_state, tags=args.tags, headless=not args.headed) for u in urls]
    else:
        results = [{"url": u, "error": AXE_MISSING} for u in urls]
        print(f"{AXE_MISSING}。導入: uv pip install --python {shlex.quote(sys.executable)} axe-playwright-python", file=sys.stderr)

    errors = [r for r in results if "error" in r]
    total_violations = sum(r["violations_count"] for r in results if "error" not in r)
    # 1 件も検査していないときに「違反 0 件」と報告しない
    nothing_checked = len(errors) == len(results)

    text = json.dumps(results, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(
            json.dumps(
                {
                    "output": str(args.output),
                    "count": len(results),
                    "violations": None if nothing_checked else total_violations,
                    "errors": errors,
                },
                ensure_ascii=False,
            )
        )
    else:
        sys.stdout.write(text + "\n")
    print(f"violations: {'未検査' if nothing_checked else total_violations}", file=sys.stderr)
    if errors:
        print(f"検査できなかった URL: {len(errors)}", file=sys.stderr)
        return EXIT_NOT_CHECKED
    return 1 if args.fail_on_violations and total_violations > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
