"""Static checks for board/: strict CSP, no inline code, no markup building, example data shape."""
import json
import re
from pathlib import Path

BOARD = Path(__file__).resolve().parent.parent / "board"


def read(name):
    return (BOARD / name).read_text(encoding="utf-8")


def test_csp_is_strict():
    html = read("community.html")
    m = re.search(r'Content-Security-Policy" content="([^"]+)"', html)
    assert m, "CSP meta missing"
    policy = m.group(1)
    assert "default-src 'none'" in policy
    assert "script-src 'self'" in policy and "unsafe" not in policy
    assert "style-src 'self'" in policy and "unsafe" not in policy


def test_no_inline_script_style_or_handlers():
    html = read("community.html")
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)
    assert "<style" not in html
    assert not re.search(r"\sstyle=", html)
    assert not re.search(r"\son[a-z]+=", html)


def test_all_pages_share_the_menu_and_the_rules():
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', read("community.html"))[1]
    for name in ("community.html", "how-to-contribute.html"):
        html = read(name)
        assert policy in html and "<style" not in html and not re.search(r"\s(style|on[a-z]+)=", html)
        assert html.count("aria-current") == 1
        for href in re.findall(r'<nav class="tabs".*?</nav>', html, re.S)[0].split('href="')[1:]:
            assert (BOARD / href.split('"')[0]).is_file(), href


def test_no_markup_apis_and_no_network_urls():
    js = read("app.js")
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert bad not in js, bad
    for f in ("index.html", "community.html", "app.js", "style.css"):
        assert not re.search(r"https?://", read(f)), f


def test_example_board_shape():
    data = json.loads((BOARD / "data" / "board.json").read_text(encoding="utf-8"))
    assert data["schema"] == "wbc-board/0.1"
    assert data["test_data"] is True
    assert data["entries"], "example needs entries"
    for e in data["entries"]:
        assert e["id"].startswith("example-")
        assert e["system"]["model"].startswith("FAKE-")
        assert e["status"] in ("pending", "approved")


def test_fonts_referenced_exist():
    css = read("style.css")
    for name in re.findall(r"url\(fonts/([^)]+)\)", css):
        assert (BOARD / "fonts" / name).is_file(), name
