"""Recreate deterministic diagram and real Studio screenshots (pip install playwright).

Start the API first, then: python scripts/render_showcase.py --base http://127.0.0.1:8000
"""

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1, color_scheme="dark")
        page.set_content((root / "assets/architecture-diagram.svg").read_text(encoding="utf-8"))
        page.add_style_tag(content="body{margin:0;overflow:hidden}")
        page.screenshot(path=str(root / "assets/architecture-diagram.png"))
        page.set_viewport_size({"width": 1440, "height": 1050})
        page.goto(args.base, wait_until="networkidle")
        page.wait_for_function("document.getElementById('kpi-status').textContent !== '...'")
        page.screenshot(path=str(root / "assets/studio-preview.png"))
        browser.close()


if __name__ == "__main__":
    main()
