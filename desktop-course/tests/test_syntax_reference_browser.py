#!/usr/bin/env python3
"""Check the real reader → syntax → reader round trip, with temporary profiles.

python3 desktop-course/build_site.py --output /tmp/course-site
python3 desktop-course/tests/test_syntax_reference_browser.py --roadmap /tmp/course-site/roadmap
python3 desktop-course/tests/test_syntax_reference_browser.py http --roadmap /tmp/course-site/roadmap
python3 desktop-course/tests/test_syntax_reference_browser.py electron /tmp/course-site
python3 desktop-course/tests/test_syntax_reference_browser.py installed
"""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import base64
import json
from pathlib import Path
import sys
import tempfile
from threading import Thread
import time
import urllib.request

from cdp import CDP, Desktop
from test_lab_interactions_browser import enter, main as chrome


def pages(port):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
        return {t["id"]: t for t in json.load(response) if t["type"] == "page"}


def eventually(probe, message):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        value = probe()
        if value:
            return value
        time.sleep(.08)
    raise AssertionError(message)


def point(page, selector):
    hit = page.js("""((e)=>{const r=e.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
        return {x,y,visible:e.contains(document.elementFromPoint(x,y)),scroll:scrollY}
        })(document.querySelector(""" + json.dumps(selector) + "))")
    assert hit["visible"], f"{selector} cannot be clicked from here: {hit}"
    return {"x": hit["x"], "y": hit["y"]}


def tap(page, selector):
    position = point(page, selector)
    for event in ("mousePressed", "mouseReleased"):
        page.call("Input.dispatchMouseEvent", {"type": event, "button": "left", "clickCount": 1, **position})


def snapshot(page, output, name, width):
    if output:
        image = page.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
        (output / f"syntax-{name}-{width}.png").write_bytes(base64.b64decode(image["data"]))


def consult(page, width, output=None):
    port = page.ws.sock.getpeername()[1]
    original = pages(port)
    state = """({url:location.href,y:scrollY,document:performance.timeOrigin,
        answer:document.querySelector('.explanation')?.innerText || null})"""
    before = page.js(state)
    tap(page, ".reader-syntax-link")
    target = eventually(lambda: next((t for key, t in pages(port).items() if key not in original and
                                      "/cpp_syntax.html?from=station" in t["url"]), None),
                        "Reader link did not open a separate syntax reference")
    sheet = CDP(target, port)
    try:
        sheet.viewport(width, 820)
        sheet.wait("!!document.querySelector('[data-return-reading]:not([hidden])')")
        assert sheet.js("window.opener === null")
        snapshot(sheet, output, "reference", width)
        for fragment in ("auto", "lambdas"):
            enter(sheet, f'.shortcuts a[href="#{fragment}"]')
            sheet.wait(f"location.hash === '#{fragment}'")
        assert sheet.js("document.documentElement.scrollWidth <= innerWidth")
        # Releasing the pointer closes this very target. Don't wait for a CDP
        # response on its disappearing socket; observe closure from the browser.
        sheet.js("document.querySelector('[data-return-reading]').scrollIntoView({block:'center',behavior:'instant'})")
        position = point(sheet, "[data-return-reading]")
        params = {"button": "left", "clickCount": 1, **position}
        sheet.call("Input.dispatchMouseEvent", {"type": "mousePressed", **params})
        sheet.ws.send(json.dumps({"id": sheet.serial + 1, "method": "Input.dispatchMouseEvent",
                                  "params": {"type": "mouseReleased", **params}}))
        eventually(lambda: target["id"] not in pages(port), "Return left the reference open")
    finally:
        sheet.ws.close()
    assert pages(port).keys() == original.keys(), "Return created an extra station"
    assert page.js(state) == before, "Returning changed the reading position, document or quiz"


def check(page, base, width, output=None):
    page.viewport(width, 820)
    page.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
    stop = "#syntax-reference-stop"
    page.goto(base + "cpp_backend_roadmap.html", f"!!document.querySelector('{stop}')")
    assert page.js(f"document.querySelector('{stop}').nextElementSibling.textContent.includes('База ООП')")
    page.js(f"document.querySelector('{stop}').scrollIntoView({{block:'center',behavior:'instant'}})")
    snapshot(page, output, "roadmap", width)
    tap(page, stop)
    page.wait("location.pathname.endsWith('/cpp_syntax.html') && !!document.querySelector('#lambdas')")
    assert page.js("!location.search && document.querySelector('[data-return-reading]').hidden")
    enter(page, 'a[href="cpp_backend_roadmap.html#syntax-reference-stop"]')
    page.wait(f"location.hash === '{stop}' && !!document.querySelector('{stop}')")

    station = base + "cpp_station0_oop_basics.html"
    page.goto(station + "#section=why-oop", "!!document.querySelector('.reader-syntax-link')")
    page.js("scrollTo({top:Math.min(1400,(document.documentElement.scrollHeight-innerHeight)*.55),behavior:'instant'})")
    page.wait("scrollY>250")
    snapshot(page, output, "reading", width)
    consult(page, width, output)

    page.goto(station + "#view=quiz", "!!document.querySelector('.option')")
    enter(page, ".option")
    page.wait("!!document.querySelector('.explanation')")
    consult(page, width)
    print(f"PASS: roadmap entry, sticky reader link, anchor navigation, return and quiz state at {width}px")


class QuietFiles(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


def check_http(page, roadmap, width, output):
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietFiles, directory=roadmap.parent)) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            check(page, f"http://127.0.0.1:{server.server_port}/{roadmap.name}/", width, output)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    if sys.argv[1:2] in (["electron"], ["installed"]):
        installed = sys.argv[1] == "installed"
        if len(sys.argv) != (2 if installed else 3):
            raise SystemExit("Use 'installed' without a path, or 'electron SITE'.")
        # With no --course-site, the installed executable serves its own files
        # from resources/app/site. The disposable profile is mandatory in both modes.
        site = None if installed else Path(sys.argv[2]).resolve()
        binary = Path("/opt/cpp-backend-course-desktop/course-backend") if installed else None
        with tempfile.TemporaryDirectory(prefix="course-reference-test-") as directory:
            root = Path(directory)
            instance = Desktop(root / "profile", root / "electron.log", site=site, binary=binary)
            try:
                for width in (1280, 375):
                    check(instance.page, "course://app/roadmap/", width)
            finally:
                instance.close()
    elif sys.argv[1:2] == ["http"]:
        del sys.argv[1]
        chrome(check_http, "PASS: syntax reference served at an HTTP subpath")
    else:
        chrome(lambda page, roadmap, width, output: check(page, roadmap.as_uri() + "/", width, output),
               "PASS: syntax reference in the offline browser course")
