"""Both packaged frames in Playwright Chromium with an isolated data directory."""
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
from flowforge.core import store
from flowforge.dashboard.plugin_api import router
from test_flowforge import short_flow

app = FastAPI()
app.include_router(router)
client = TestClient(app)


def bridge(message):
    assert message["token"] == "testrelay"
    res = client.request(message["method"], message["path"], json=message.get("body"))
    return {"type":"ff-api-result","token":"testrelay","id":message["id"],
            "ok":res.is_success,"data":res.json(),"error":str(res.json().get("detail",""))}


def check(browser, html):
    errors = []
    page = browser.new_page(viewport={"width":1600, "height":920})
    page.set_default_timeout(10000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.expose_function("bridge", bridge)
    src = "data:text/html;charset=utf-8," + quote(html.replace('"__FF_TOKEN__"', '"testrelay"'))
    page.set_content("""<script>window.onmessage=async e=>{
        if(e.data.type==='ff-api') e.source.postMessage(await bridge(e.data),'*')
    }</script><iframe style="width:99%;height:98vh" sandbox="allow-scripts" src=\"""" + src + '"></iframe>')
    ui = page.frame_locator("iframe")
    ui.locator(".ff-block").first.wait_for()
    ui.locator("#ff-run-input").fill("original")
    ui.locator("#ff-run").click()
    ui.locator("#ff-answer-comment").fill("answer text")
    page.wait_for_timeout(4500)  # exercise a waiting poll while a user is typing
    assert ui.locator("#ff-answer-comment").input_value() == "answer text"
    ui.locator("[data-answer]").first.click()
    ui.locator("#ff-result").wait_for()
    assert "answer text" in ui.locator("#ff-result").inner_text()
    assert ui.locator(".ff-step").count() == 3
    ui.locator("#ff-history").select_option("")
    ui.locator("#ff-history").select_option(index=1)
    ui.locator("#ff-result").wait_for()
    assert not errors, errors
    print("OK", ui.locator("#ff-run-status").inner_text(), ui.locator("#ff-result").inner_text())
    page.close()


with tempfile.TemporaryDirectory() as folder, patch.object(store,"_ROOT",Path(folder)), sync_playwright() as pw:
    (Path(folder)/"runs").mkdir()
    store.save_flow({**short_flow(), "command":"sample"})
    browser = pw.chromium.launch(executable_path=os.environ.get("FLOWFORGE_CHROMIUM"), headless=True)
    for html in ((root / "desktop-plugin/document.html").read_text(encoding="utf-8"),
                 client.get("/document").json()["html"]):
        check(browser, html)
    browser.close()
