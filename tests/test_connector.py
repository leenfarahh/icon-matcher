"""The Claude connector (app/connector.py, app/auth.py) and the test UI's runs (app/main.py, app/jobs.py), driven over
HTTP the way Claude and a designer's browser use them. Offline: no Claude API calls."""
import base64
import hashlib
import json
import shlex
import time

import httpx2
import pytest
from pptx import Presentation
from pptx.util import Inches
from starlette.testclient import TestClient

from app import auth, config, connector, entra, jobs, pages, web
from app.library import Library
from test_pipeline import make_deck, make_library, pl_logo

BASE = "http://127.0.0.1:8001"
MCP = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
       "MCP-Protocol-Version": "2025-06-18"}
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    """Keyword matching only, runs and the library in tmp_path, the connector on this machine."""
    monkeypatch.setattr(config, "USE_LLM", False)
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "jobs")
    monkeypatch.setattr(config, "LIBRARY_DIR", tmp_path / "lib")
    monkeypatch.setattr(config, "PUBLIC_URL", BASE)
    # the web page is off unless a test sets it up (fake_entra), whatever .env says
    for name in ("ENTRA_TENANT_ID", "ENTRA_CLIENT_ID", "ENTRA_CLIENT_SECRET", "LEGACY_ODOO_URL"):
        monkeypatch.setattr(config, name, "")
    monkeypatch.setattr(config, "ALLOWED_EMAIL_DOMAIN", "prezlab.com")
    make_library(tmp_path / "lib")
    connector._lib.clear()
    yield tmp_path
    connector._lib.clear()


def client(mode="none"):
    return TestClient(connector.build_app(mode), base_url=BASE)


def call(c, tool, headers=None, **arguments):
    """One tool call over MCP. Returns (is_error, the result: parsed JSON, or the error's message)."""
    r = c.post("/mcp", headers={**MCP, **(headers or {})}, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    text = result["content"][0]["text"]
    if result.get("isError"):
        return True, text.removeprefix(f"Error executing tool {tool}: ")
    return False, json.loads(text)


PANEL = "https://3f1c0a9e2b7d4e6f8a1b2c3d4e5f6a7b.claudemcpcontent.com"   # where Claude runs the panel


def start(c, headers=None, **arguments):
    """start_icon_run as Claude calls it: (what Claude reads, what the panel reads)."""
    r = c.post("/mcp", headers={**MCP, **(headers or {})}, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "start_icon_run", "arguments": arguments}})
    result = r.json()["result"]
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"]), result["structuredContent"]


def run_deck(c, base, path, name="Client deck.pptx", **form):
    """The page's Run, from the panel: the deck goes straight to the run's endpoint."""
    with open(path, "rb") as f:
        return c.post(base + "jobs", files={"deck": (name, f, PPTX)}, data=form, headers={"Origin": PANEL})


def rpc(c, method, params=None):
    return c.post("/mcp", headers=MCP, json={"jsonrpc": "2.0", "id": 1, "method": method,
                                            "params": params or {}}).json()["result"]


def flagged_deck(path):
    """Two PL placeholders on one slide: the small library has an icon for one label but not the other, so
    'Revenue growth' gets its icon and 'Quarterly outlook' is flagged for a designer to choose."""
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    for x, text in ((1, "Revenue growth"), (5, "Quarterly outlook")):
        pl_logo(slide.shapes, x + 1, 2.0, 0.6, name="PL logo")
        slide.shapes.add_textbox(Inches(x), Inches(2.9), Inches(3), Inches(0.6)).text_frame.text = text
    prs.save(path)


def icons_in(path) -> list[str]:
    return [s.name for slide in Presentation(path).slides for s in slide.shapes if s.name.startswith("Icon - ")]


# --- the page, in Claude's panel or at the run's private link -------------------------------------------------

def test_start_icon_run_opens_the_panel_and_gives_claude_the_link_for_clients_without_one(env):
    with client() as c:
        tool = next(t for t in rpc(c, "tools/list")["tools"] if t["name"] == "start_icon_run")
        assert tool["_meta"]["ui"]["resourceUri"] == connector.PANEL_URI
        [resource] = rpc(c, "resources/list")["resources"]
        assert resource["uri"] == connector.PANEL_URI and resource["mimeType"] == "text/html;profile=mcp-app"
        assert resource["_meta"]["ui"]["csp"] == {"connectDomains": [BASE], "resourceDomains": [BASE]}
        page = rpc(c, "resources/read", {"uri": connector.PANEL_URI})["contents"][0]["text"]
        assert 'mode: "panel"' in page and "const App = " in page and "new App(" in page   # client and bridge inline
        assert connector.HOST_MARK not in page and "export{" not in page.replace(" ", "")
        assert page.count("</script>") == page.count("<script")                            # nothing ends a tag early

        told, panel = start(c, mode="suggest", slides="2,3")
        assert told["link"] == panel["link"] and panel["base"] == panel["link"] + "/"
        assert panel["link"].startswith(f"{BASE}/runs/{told['run_id']}/") and panel["mode"] == "suggest"
        assert "panel" in told["next"] and "link" in told["next"]
        state = c.get(panel["base"] + "state", headers={"Origin": PANEL})
        assert state.json() == {"status": "waiting", "error": "", "mode": "suggest", "slides": "2,3",
                                "allow_filled": False, "attached": None, "result": None}
        assert "attached_deck" not in told
        assert state.headers["access-control-allow-origin"] == PANEL

        browser = c.get(panel["link"])                                  # the same page, in a browser
        assert browser.status_code == 200 and f'base: "/runs/{told["run_id"]}/' in browser.text
        assert 'mode: "page"' in browser.text and "Run on a deck" in browser.text
        assert browser.headers["x-frame-options"] == "DENY" and browser.headers["referrer-policy"] == "no-referrer"


def test_a_deck_run_in_the_page_comes_back_as_a_copy_with_icons(env):
    deck = env / "deck.pptx"
    make_deck(deck, ["Revenue growth of 22%", "Team expansion", "Risk management"])
    with client() as c:
        told, panel = start(c, mode="add")
        r = run_deck(c, panel["base"], deck, mode="add")
        assert r.status_code == 200 and r.headers["access-control-allow-origin"] == PANEL
        result = r.json()
        assert result["job"] == told["run_id"] and result["output_file"] == "Client deck_icons.pptx"
        assert [p["icon"]["id"] for p in result["picks"]] == ["finance-growth-chart", "people-team", "risk-shield"]

        done = call(c, "get_icon_run", run_id=told["run_id"])[1]                # Claude sees the same run
        assert done["status"] == "done" and done["copy"]["icons"] == 3
        assert done["copy"]["download"] == panel["base"] + f"jobs/{told['run_id']}/download"
        copy = c.get(done["copy"]["download"])
        assert copy.status_code == 200 and "Client%20deck_icons.pptx" in copy.headers["content-disposition"]
        (env / "copy.pptx").write_bytes(copy.content)
        assert len(icons_in(env / "copy.pptx")) == 3
        assert icons_in(env / "jobs" / told["run_id"] / "Client deck.pptx") == []    # the upload is never changed
        state = c.get(panel["base"] + "state").json()["result"]
        assert state["picks"][0]["icon"]["id"] == "finance-growth-chart" and state["output_file"] == "Client deck_icons.pptx"

        make_deck(deck, ["Team expansion", "Risk management"])                       # Run again: a fresh start
        again = run_deck(c, panel["base"], deck, name="Second.pptx", mode="add").json()
        assert [p["icon"]["id"] for p in again["picks"]] == ["people-team", "risk-shield"]
        assert sorted(f.name for f in (env / "jobs" / told["run_id"]).iterdir()) == \
            ["Second.pptx", "Second_icons.pptx", "report.json", "run.json"]


NO_FILE = {"deck": ("", b"", "application/octet-stream")}   # what the page's form sends when no file is chosen


def test_the_panel_opens_first_and_picks_up_the_deck_attached_in_the_chat(env):
    deck = env / "deck.pptx"
    make_deck(deck, ["Revenue growth of 22%", "Team expansion", "Risk management"])
    with client() as c:
        told, panel = start(c, mode="add", attached_deck="/mnt/user-data/uploads/Client deck.pptx")   # the panel
        url = panel["base"] + "deck"
        assert shlex.split(told["attached_deck"]["command"]) == [
            "curl", "-sS", "--fail-with-body", "-F", 'deck=@"/mnt/user-data/uploads/Client deck.pptx"', url]
        assert "attached_deck.command" in told["next"] and "before you answer" in told["next"]
        assert {k: panel[k] for k in told} == told      # also for Claude apps that read structuredContent, not text
        state = lambda: c.get(panel["base"] + "state", headers={"Origin": PANEL}).json()
        assert state()["attached"] == {"name": "Client deck.pptx", "ready": False}      # the panel waits for it
        no_deck = c.post(panel["base"] + "jobs", files=NO_FILE, data={"mode": "add"}, headers={"Origin": PANEL})
        assert no_deck.json()["detail"] == "Choose a PowerPoint deck (.pptx)."

        with open(deck, "rb") as f:                                        # Claude's curl, from its code tools
            arrived = c.post(url, files={"deck": ("Client deck.pptx", f, PPTX)})
        assert arrived.status_code == 200 and arrived.json()["deck"] == "Client deck.pptx"
        assert "click Run" in arrived.json()["next"]
        assert state()["attached"] == {"name": "Client deck.pptx", "ready": True} and state()["status"] == "waiting"

        for _ in range(2):                                                 # Run, and Run again: it stays
            r = c.post(panel["base"] + "jobs", files=NO_FILE, data={"mode": "add"}, headers={"Origin": PANEL})
            assert r.status_code == 200 and r.json()["output_file"] == "Client deck_icons.pptx"
            assert [p["icon"]["id"] for p in r.json()["picks"]] == ["finance-growth-chart", "people-team", "risk-shield"]
        assert icons_in(env / "jobs" / told["run_id"] / "attached" / "Client deck.pptx") == []

        make_deck(deck, ["Team expansion", "Risk management"])             # a file chosen in the panel still wins
        assert [p["icon"]["id"] for p in run_deck(c, panel["base"], deck, "Other.pptx", mode="add").json()["picks"]] \
            == ["people-team", "risk-shield"]

        (env / "notes.txt").write_text("not a deck")
        with open(env / "notes.txt", "rb") as f:
            assert c.post(url, files={"deck": ("notes.pptx", f, PPTX)}).status_code == 400
        with open(deck, "rb") as f:
            assert c.post(panel["link"][:-3] + "abc/deck", files={"deck": ("d.pptx", f, PPTX)}).status_code == 404
        assert call(c, "start_icon_run", attached_deck="/mnt/user-data/uploads/old.ppt")[0]


def test_claude_is_told_the_panel_extension_on_every_handshake_version(env):
    with client() as c:
        for version in ("2025-06-18", "2025-11-25"):
            init = c.post("/mcp", headers={**MCP, "MCP-Protocol-Version": version}, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": version, "clientInfo": {"name": "claude-ai", "version": "1"},
                    "capabilities": {"extensions": {"io.modelcontextprotocol/ui": {
                        "mimeTypes": ["text/html;profile=mcp-app"]}}}}})
            result = init.json()["result"]
            assert result["protocolVersion"] == version and result["capabilities"]["tools"] is not None
            assert result["capabilities"]["extensions"] == {
                "io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}}
            assert int(init.headers["content-length"]) == len(init.content)
        assert "extensions" not in json.dumps(rpc(c, "tools/list"))           # only the handshake changes


def test_each_client_that_connects_is_logged_with_whether_it_can_show_the_panel(env, monkeypatch, caplog):
    """How to tell whether a Claude app (the PowerPoint add-in) can show the panel: its handshake, in the log."""
    monkeypatch.setattr(config, "MCP_SECRET", SECRET)
    caplog.set_level("INFO", logger="icon-connector")
    with client("secret") as c:
        for name, extensions in (("claude-ai", connector.UI_EXTENSION), ("office\nadd-in", {})):
            c.post(f"/mcp/{SECRET}", headers={**MCP, "User-Agent": "Claude-User"}, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "clientInfo": {"name": name, "version": "1.2"},
                    "capabilities": {"extensions": extensions}}})
        c.post(f"/mcp/{SECRET}", headers=MCP, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    lines = [r.getMessage() for r in caplog.records if r.name == "icon-connector"]
    assert lines == [
        "client connected: claude-ai 1.2, protocol 2025-06-18, extensions: io.modelcontextprotocol/ui, "
        "can show the panel: yes (text/html;profile=mcp-app), user agent: Claude-User",
        "client connected: office?add-in 1.2, protocol 2025-06-18, extensions: none, can show the panel: no, "
        "user agent: Claude-User"]                    # one plain line each, and only handshakes are logged
    assert SECRET not in caplog.text                   # never the connector's secret address


def test_an_attached_decks_path_reaches_curl_whole():
    path = '/mnt/user-data/uploads/Q3, final; v2 "client".pptx'      # commas and semicolons separate curl -F parts
    argv = shlex.split(connector._send_command(path, "https://x.onrender.com/runs/a/b/deck"))
    assert argv[4] == 'deck=@"/mnt/user-data/uploads/Q3, final; v2 \\"client\\".pptx"'
    assert connector._deck_name(path.rsplit("/", 1)[1]) == "Q3_ final_ v2 _client.pptx"


def test_suggestions_go_into_the_copy_only_once_chosen(env):
    deck = env / "deck.pptx"
    make_deck(deck, ["Revenue growth of 22%", "Team expansion", "Risk management"])
    with client() as c:
        told, panel = start(c, mode="suggest")
        result = run_deck(c, panel["base"], deck, mode="suggest").json()
        assert len(result["picks"]) == 3 and result["output_file"] is None
        download = panel["base"] + f"jobs/{told['run_id']}/download"
        assert c.get(download).json()["detail"] == "There's no copy yet: add icons first."

        apply = panel["base"] + f"jobs/{told['run_id']}/apply"
        preflight = c.options(apply, headers={"Origin": PANEL, "Access-Control-Request-Method": "POST"})
        assert preflight.status_code == 204 and preflight.headers["access-control-allow-origin"] == PANEL
        added = c.post(apply, json={"picks": [0, 2], "choices": {}}, headers={"Origin": PANEL}).json()
        assert added["added"] == 2 and added["download"] == f"jobs/{told['run_id']}/download"
        (env / "copy.pptx").write_bytes(c.get(download).content)
        assert sorted(icons_in(env / "copy.pptx")) == ["Icon - finance-growth-chart", "Icon - risk-shield"]
        assert c.post(apply, json={"picks": [], "choices": {}}).json()["detail"] == "choose at least one icon"
        assert call(c, "choose_icons", run_id=told["run_id"], picks=[7])[1] == "unknown suggestion: run the deck again"


def test_flagged_placeholders_get_the_icons_the_designer_chose_or_uploaded(env, monkeypatch):
    monkeypatch.setattr(connector.jobs.render, "available", lambda: False)   # as on Render: no PowerPoint
    deck = env / "deck.pptx"
    flagged_deck(deck)
    with client() as c:
        told, panel = start(c)
        result = run_deck(c, panel["base"], deck).json()
        assert [(p["item"]["text"], p["icon"]["id"]) for p in result["picks"]] == [("Revenue growth",
                                                                                     "finance-growth-chart")]
        assert [f["item"]["text"] for f in result["flags"]] == ["Quarterly outlook"] and result["flags"][0]["spot"]
        job = panel["base"] + f"jobs/{told['run_id']}/"
        shot = c.get(job + "slides/1.png", headers={"Origin": PANEL})             # no PowerPoint here: a blank slide,
        assert shot.status_code == 404 and shot.json()["detail"] == \
            "slide pictures need PowerPoint or LibreOffice where the tool runs"    # and the panel can read why
        assert shot.headers["access-control-allow-origin"] == PANEL

        assert c.post(job + "apply", json={"choices": {"0": "made-up"}}).json()["detail"] == \
            "choose approved outline icons from the library, or upload one"
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M4 12h16M12 4v16"/></svg>'
        mine = c.post(job + "uploads", files={"file": ("plus.svg", svg, "image/svg+xml")}).json()
        assert mine["id"].startswith("upload:") and mine["name"] == "plus.svg"
        preview = c.get(job + f"uploads/{mine['id'][7:]}.svg?color=FD5108")
        assert preview.status_code == 200 and "default-src 'none'" in preview.headers["content-security-policy"]
        bad = c.post(job + "uploads", files={"file": ("notes.svg", "not an icon", "image/svg+xml")})
        assert bad.status_code == 400 and isinstance(bad.json()["detail"], list)

        added = c.post(job + "apply", json={"picks": [0], "choices": {"0": mine["id"]}}).json()   # as the panel
        assert added["added"] == 2                                                          # sends it in replace mode
        (env / "copy.pptx").write_bytes(c.get(job + "download").content)
        shapes = [s.name for s in Presentation(env / "copy.pptx").slides[0].shapes]
        assert sum(n.startswith("Icon - ") for n in shapes) == 2 and "PL logo" not in shapes   # the pick and the upload


def test_a_designer_choosing_an_icon_used_for_another_label_is_warned_in_the_panel_and_in_chat(env):
    deck = env / "deck.pptx"
    flagged_deck(deck)                       # "Revenue growth" gets the growth chart, "Quarterly outlook" is flagged
    with client() as c:
        told, panel = start(c)
        result = run_deck(c, panel["base"], deck).json()
        assert [f["item"]["label"] for f in result["flags"]] == ["quarterly outlook"]
        added = c.post(panel["base"] + f"jobs/{told['run_id']}/apply",          # the panel sends the picks too
                       json={"picks": [0], "choices": {"0": "finance-growth-chart"}}).json()
        assert added["added"] == 2 and added["warnings"] == [
            '"Quarterly outlook" (slide 1): finance-growth-chart is already used for "Revenue growth" on slide 1. '
            "Clients may read the two as the same thing, so choose another icon unless that's intended."]
        chat = call(c, "choose_icons", run_id=told["run_id"], choices={"0": "finance-growth-chart"})[1]
        assert chat["warnings"] == added["warnings"] and "Pass on each warning" in chat["next"]
        clean = call(c, "choose_icons", run_id=told["run_id"], choices={"0": "people-team"})[1]
        assert clean["warnings"] == [] and "warning" not in clean["next"]


def test_filled_icons_need_the_designers_okay_in_the_connector(env):
    from test_pipeline import add_filled_icons
    add_filled_icons(env / "lib")
    connector._lib.clear()
    deck = env / "deck.pptx"
    flagged_deck(deck)
    with client() as c:
        assert call(c, "search_icons", query="location")[1]["icons"] == []          # left out of a search
        shown = call(c, "search_icons", query="location", include_filled=True)[1]["icons"]
        assert [(i["icon"], i["style"]) for i in shown] == [("pin-solid", "filled")]

        told, panel = start(c)
        run_deck(c, panel["base"], deck)
        assert call(c, "choose_icons", run_id=told["run_id"], choices={"0": "pin-solid"}) == \
            (True, "pin-solid is a filled icon: filled icons are used only when the designer okays them")
        added = call(c, "choose_icons", run_id=told["run_id"], choices={"0": "pin-solid"}, allow_filled=True)[1]
        assert added["icons_in_copy"] == 2                                       # the growth chart and the pin

        told, panel = start(c, allow_filled=True)                                 # Claude only pre-ticks the box
        assert panel["allow_filled"] is True and c.get(panel["base"] + "state").json()["allow_filled"] is True
        assert run_deck(c, panel["base"], deck).json()["settings"]["allow_filled"] is False   # the designer unticked
        assert run_deck(c, panel["base"], deck, allow_filled="on").json()["settings"]["allow_filled"] is True
        assert call(c, "get_icon_run", run_id=told["run_id"])[1]["filled_icons_allowed"] is True


def test_the_library_tab_reads_the_library_but_cant_change_it(env):
    with client() as c:
        _, panel = start(c)
        lib = c.get(panel["base"] + "library", headers={"Origin": PANEL}).json()
        assert {i["id"] for i in lib["icons"]} >= {"finance-growth-chart", "risk-shield"}
        icon = c.get(panel["base"] + "icons/risk-shield.svg?color=FD5108")
        assert icon.status_code == 200 and icon.headers["content-type"].startswith("image/svg+xml")
        assert c.get(panel["base"] + "icons/made-up.svg").status_code == 404
        assert c.post(panel["base"] + "library/icons", data={"id": "x"}).status_code in (404, 405)
        assert c.post(panel["base"] + "library/preview").status_code in (404, 405)
        other = c.get(panel["base"] + "library", headers={"Origin": "https://attacker.example"})
        assert other.status_code == 200 and "access-control-allow-origin" not in other.headers


def test_bad_decks_are_refused_and_the_run_stays_open(env):
    with client() as c:
        told, panel = start(c)
        (env / "notes.txt").write_text("not a deck")
        assert run_deck(c, panel["base"], env / "notes.txt", "notes.txt").json()["detail"] == \
            "Choose a PowerPoint deck (.pptx)."
        assert run_deck(c, panel["base"], env / "notes.txt", "fake.pptx").status_code == 400
        make_deck(env / "deck.pptx", ["Revenue growth"])
        assert run_deck(c, panel["base"], env / "deck.pptx", mode="standardize").status_code == 400
        assert run_deck(c, panel["base"], env / "deck.pptx", slides="2 to 5").status_code == 400
        assert call(c, "get_icon_run", run_id=told["run_id"])[1]["status"] == "waiting"
        assert call(c, "start_icon_run", slides="2 to 5")[0]
        assert call(c, "start_icon_run", mode="standardize")[0]


def test_a_deck_over_the_size_cap_is_refused_before_it_runs(env, monkeypatch):
    """ICON_MAX_DECK_MB: a run holds its deck about twice over, so one too big for the instance's memory is refused
    with a way to make it smaller, whether chosen in the page or attached in the chat. 0: no cap."""
    make_deck(env / "deck.pptx", ["Revenue growth"])
    monkeypatch.setattr(config, "MAX_DECK_MB", (env / "deck.pptx").stat().st_size / 2**20 / 2)
    with client() as c:
        told, panel = start(c, attached_deck="/mnt/user-data/uploads/deck.pptx")
        r = run_deck(c, panel["base"], env / "deck.pptx")
        assert r.status_code == 413 and "Compress Pictures" in r.json()["detail"]
        with open(env / "deck.pptx", "rb") as f:                           # Claude's curl, from its code tools
            assert c.post(panel["base"] + "deck", files={"deck": ("deck.pptx", f, PPTX)}).status_code == 413
        run = call(c, "get_icon_run", run_id=told["run_id"])[1]
        assert run["status"] == "waiting"
        monkeypatch.setattr(config, "MAX_DECK_MB", 0)
        assert run_deck(c, panel["base"], env / "deck.pptx").status_code == 200


def test_big_decks_and_slide_pictures_wait_for_the_memory_to_themselves():
    """jobs.gate: PARALLEL_RUNS decks at a time, but work that goes alone (a deck over BIG_DECK_MB, slide pictures)
    waits for what is running, and smaller work that arrives after it waits behind it rather than overtaking it."""
    import threading
    gate, log = jobs.Gate(2), []
    done = {name: threading.Event() for name in ("a", "b", "big", "c")}

    def work(name, alone=False):
        with gate(alone):
            log.append(f"{name} in")
            done[name].wait(10)
            log.append(f"{name} out")

    def until(condition):
        end = time.monotonic() + 10
        while not condition():
            assert time.monotonic() < end, log
            time.sleep(0.01)

    threads = []
    for name, alone, condition in (("a", False, lambda: gate.used == 1), ("b", False, lambda: gate.used == 2),
                                   ("big", True, lambda: len(gate.line) == 1), ("c", False, lambda: len(gate.line) == 2)):
        threads.append(threading.Thread(target=work, args=(name, alone)))
        threads[-1].start()
        until(condition)
    done["a"].set()
    until(lambda: gate.used == 1)
    assert len(gate.line) == 2 and "c in" not in log      # room for c, but the big deck is first in line
    done["b"].set()
    until(lambda: "big in" in log)
    assert gate.used == 2 and "c in" not in log           # the big deck has the instance to itself
    done["big"].set()
    until(lambda: "c in" in log)
    done["c"].set()
    for t in threads:
        t.join(10)
    assert log == ["a in", "b in", "a out", "b out", "big in", "big out", "c in", "c out"]
    assert gate.used == 0 and not gate.line


def test_a_broken_deck_fails_with_a_reason(env):
    import zipfile
    with zipfile.ZipFile(env / "broken.pptx", "w") as z:
        z.writestr("hello.txt", "a zip, but not a deck")
    with client() as c:
        told, panel = start(c)
        r = run_deck(c, panel["base"], env / "broken.pptx")
        assert r.status_code == 422 and "couldn't be read as a PowerPoint deck" in r.json()["detail"]
        failed = call(c, "get_icon_run", run_id=told["run_id"])[1]
        assert failed["status"] == "failed" and "couldn't be read as a PowerPoint deck" in failed["error"]


def test_expired_runs_and_wrong_links_lead_nowhere_and_are_deleted(env):
    with client() as c:
        told, panel = start(c)
        assert c.get(panel["link"][:-3] + "abc").status_code == 404              # a guessed token
        assert c.get(panel["link"][:-3] + "abc/state").status_code == 404
        assert c.get(panel["base"] + "jobs/000000000000/download").status_code == 404   # another run, same link
        run_dir = env / "jobs" / told["run_id"]
        connector._update(run_dir, expires=time.time() - 1)
        assert "expired" in c.get(panel["link"]).text
        assert "has ended" in c.get(panel["base"] + "state").json()["detail"]
        assert call(c, "get_icon_run", run_id=told["run_id"])[0]
        call(c, "start_icon_run")                                                   # cleans up on the way
        assert not run_dir.exists()


def test_a_run_lasts_while_it_is_in_use_and_is_deleted_an_hour_after(env):
    with client() as c:
        told, panel = start(c)
        run_dir = env / "jobs" / told["run_id"]
        assert told["link_expires"] == "after 1 hour unused"
        connector._update(run_dir, expires=time.time() + 120)                    # nearly an hour unused
        assert c.post(panel["base"] + "alive", headers={"Origin": PANEL}).status_code == 204   # the open page
        assert connector._read(run_dir)["expires"] > time.time() + 3500          # another hour from now
        connector._update(run_dir, expires=time.time() + 120)
        assert not call(c, "get_icon_run", run_id=told["run_id"])[0]             # Claude following it counts too
        assert connector._read(run_dir)["expires"] > time.time() + 3500
        connector._update(run_dir, expires=time.time() - 1)
        connector._cleanup()
        assert not run_dir.exists()


def test_leaving_a_web_page_run_deletes_its_deck_but_a_claude_run_stays(env, fake_entra):
    with client() as c:
        link = sign_in(c).headers["location"]
        page = c.get(link).text
        assert f'home: "{WEB}"' in page                                          # the address bar shows the web page
        deck = env / "deck.pptx"
        make_deck(deck, ["Revenue growth of 22%", "Team expansion", "Risk management"])
        assert run_deck(c, link + "/", deck, mode="add").status_code == 200
        run_dir = runs(env)[0].parent
        assert c.post(link + "/end").status_code == 204 and not run_dir.exists()   # left or refreshed: gone
        assert c.get(link).status_code == 404 and "Start a new run" in c.get(link).text

        told, panel = start(c)                                                     # Claude follows its runs
        assert "home: null" in c.get(panel["link"]).text
        assert c.post(panel["base"] + "end").status_code == 204 and (env / "jobs" / told["run_id"]).exists()


def test_a_web_page_run_left_while_placing_icons_goes_once_it_is_done(env, fake_entra):
    with client() as c:
        link = sign_in(c).headers["location"]
        run_dir = runs(env)[0].parent
        connector._update(run_dir, status="running")                              # icons still being placed
        assert c.post(link + "/end").status_code == 204
        assert run_dir.exists() and connector._read(run_dir)["ended"]
        assert c.get(link + "/state").status_code == 404                           # the link is over already
        connector._cleanup()
        assert run_dir.exists()                                                    # not under the running deck
        connector._update(run_dir, status="done")
        connector._cleanup()
        assert not run_dir.exists()


def test_the_brand_font_reaches_the_page_and_claudes_panel(env):
    with client() as c:
        font = c.get("/fonts/Figtree-latin.woff2", headers={"Origin": PANEL})
        assert font.status_code == 200 and font.headers["content-type"] == "font/woff2"
        assert font.headers["access-control-allow-origin"] == "*"            # the panel loads it from another origin
        assert c.get("/fonts/missing.woff2").status_code == 404 and c.get("/fonts/icons.json").status_code == 404
    panel = connector.panel_html(BASE)
    assert f'url("{BASE}/fonts/Figtree-latin.woff2")' in panel and 'url("/fonts/' not in panel
    assert 'class="wordmark"' in panel and 'aria-label="Prezlab"' in panel


def test_the_run_page_and_the_sign_in_pages_carry_the_pl_mark_in_the_tab_but_the_panel_doesnt(env):
    with client() as c:
        mark = c.get("/favicon.png")
        assert mark.status_code == 200 and mark.headers["content-type"] == "image/png"
        assert mark.content.startswith(b"\x89PNG")
        assert c.get("/health").json()["slide_pictures"] in (True, False)   # LibreOffice reached, where it's hosted
    assert pages.TAB_ICON in connector._page("") and pages.TAB_ICON in pages.render("<p>hi</p>").body.decode()
    assert "favicon" not in connector.panel_html(BASE)                     # a panel has no tab


# --- who may call the connector ----------------------------------------------------------------------------------

SECRET = "s3cr3t-" + "x" * 33


def test_a_reachable_connector_is_never_open(monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_URL", "https://prezlab-icons.onrender.com")
    for name in ("AUTH", "MCP_SECRET", "MCP_TOKEN"):
        monkeypatch.setattr(config, name, "")
    with pytest.raises(RuntimeError, match="must not be open"):
        auth.mode()
    for weak in ("short", "x" * 30 + "/../" + "y" * 10):                    # too short, or not safe in an address
        monkeypatch.setattr(config, "MCP_SECRET", weak)
        with pytest.raises(RuntimeError, match="at least 32"):
            auth.mode()
    monkeypatch.setattr(config, "MCP_SECRET", SECRET)
    assert auth.mode() == "secret"
    monkeypatch.setattr(config, "PUBLIC_URL", "http://prezlab-icons.onrender.com")
    with pytest.raises(RuntimeError, match="https"):
        auth.mode()
    monkeypatch.setattr(config, "MCP_SECRET", "")
    monkeypatch.setattr(config, "MCP_TOKEN", "short")
    with pytest.raises(RuntimeError, match="at least 32"):
        auth.mode()
    monkeypatch.setattr(config, "MCP_TOKEN", "x" * 40)
    assert auth.mode() == "token"
    monkeypatch.setattr(config, "PUBLIC_URL", BASE)   # on Render without its address: refused, not left on localhost
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(RuntimeError, match="ICON_PUBLIC_URL"):
        auth.mode()


def test_the_hosted_connector_needs_no_sign_in_only_its_secret_address(env, monkeypatch):
    monkeypatch.setattr(config, "MCP_SECRET", SECRET)
    with client("secret") as c:
        listed = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        assert c.post("/mcp", headers=MCP, json=listed).status_code == 404
        assert c.post("/mcp/" + "y" * 40, headers=MCP, json=listed).status_code == 404
        assert c.get("/.well-known/oauth-protected-resource").status_code == 404   # Claude asks for no sign-in
        tools = c.post(f"/mcp/{SECRET}", headers=MCP, json=listed).json()["result"]["tools"]
        assert {t["name"] for t in tools} == {"start_icon_run", "get_icon_run", "choose_icons", "search_icons"}
        r = c.post(f"/mcp/{SECRET}", headers=MCP, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "start_icon_run", "arguments": {}}}).json()["result"]["structuredContent"]
        assert c.get(r["link"]).status_code == 200 and c.get(r["base"] + "state").status_code == 200


def test_token_mode_needs_the_token_for_tools_but_not_for_the_run_pages(monkeypatch):
    monkeypatch.setattr(config, "MCP_TOKEN", "s" * 40)
    with client("token") as c:
        assert c.post("/mcp", headers=MCP, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
        wrong = {"Authorization": "Bearer " + "t" * 40}
        assert c.post("/mcp", headers={**MCP, **wrong}, json={"jsonrpc": "2.0", "id": 1,
                                                                "method": "tools/list"}).status_code == 401
        error, run = call(c, "start_icon_run", {"Authorization": "Bearer " + "s" * 40})
        assert not error and c.get(run["link"]).status_code == 200 and c.get(run["link"] + "/state").status_code == 200


# --- the web page for people without Claude: Microsoft sign-in --------------------------------------------------

WEB = "/web"
TENANT = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
CLIENT_ID = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
CLIENT_SECRET = "entra-client-secret-value"


def _jwt(claims: dict) -> str:
    part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")   # noqa: E731
    return f"{part({'alg': 'RS256', 'typ': 'JWT'})}.{part(claims)}.signature"


class FakeEntra:
    """Microsoft for Prezlab's tenant. authorize() plays the browser's visit to the sign-in page the web page sent it
    to: the person signs in there as `email` and Microsoft returns a code. The token endpoint (what the service calls)
    trades that code, the PKCE verifier and the client secret for an ID token, as Microsoft does. `claims` change
    what the ID token says (another tenant, an expired token...)."""
    current = None

    def __init__(self):
        self.codes, self.tokens_issued, self.fail = {}, 0, None

    def authorize(self, location: str, email: str, **claims) -> dict:
        url = httpx2.URL(location)
        assert url.host == "login.microsoftonline.com" and url.path == f"/{TENANT}/oauth2/v2.0/authorize"
        q = dict(url.params)
        code = f"code-{len(self.codes)}"
        self.codes[code] = (q, {"email": email, "preferred_username": email, "name": email.split("@")[0].title(),
                                **claims})
        return {"code": code, "state": q["state"]}

    def __call__(self, request):
        from urllib.parse import parse_qs
        assert request.url.path == f"/{TENANT}/oauth2/v2.0/token" and request.method == "POST"
        if self.fail:
            raise httpx2.ConnectError("no route to Microsoft") if self.fail == "down" else AssertionError(self.fail)
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if form.get("client_id") != CLIENT_ID or form.get("client_secret") != CLIENT_SECRET:
            return httpx2.Response(401, json={"error": "invalid_client", "error_description":
                                              "AADSTS7000215: Invalid client secret provided.\r\nTrace ID: 1234"})
        asked, said = self.codes.pop(form.get("code", ""), (None, None))
        verifier = form.get("code_verifier", "").encode()
        if (not asked or form.get("redirect_uri") != asked["redirect_uri"] or form.get("grant_type") !=
                "authorization_code" or base64.urlsafe_b64encode(hashlib.sha256(verifier).digest()).decode().rstrip("=")
                != asked["code_challenge"]):
            return httpx2.Response(400, json={"error": "invalid_grant", "error_description": "AADSTS70008: expired"})
        self.tokens_issued += 1
        claims = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "tid": TENANT, "aud": CLIENT_ID,
                  "nonce": asked["nonce"], "exp": int(time.time()) + 3600, "oid": "0000-oid", **said}
        return httpx2.Response(200, json={"token_type": "Bearer", "id_token": _jwt({k: v for k, v in claims.items()
                                                                                     if v is not None})})


@pytest.fixture
def fake_entra(monkeypatch):
    fake = FakeEntra()
    monkeypatch.setattr(config, "ENTRA_TENANT_ID", TENANT)
    monkeypatch.setattr(config, "ENTRA_CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr(config, "ENTRA_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setattr(entra, "TRANSPORT", httpx2.MockTransport(fake))
    monkeypatch.setattr(FakeEntra, "current", fake)
    return fake


def runs(env):
    return sorted((env / "jobs").glob("*/run.json"))


def sign_in(c, email="designer@prezlab.com", to="", **claims):
    """The browser's round trip: Sign in with Microsoft, Microsoft's page, back to the callback. Returns the
    callback's answer."""
    go = c.get(web.SIGNIN_PATH + (f"?to={to}" if to else ""), follow_redirects=False)
    assert go.status_code == 303
    return c.get(web.CALLBACK_PATH, params=FakeEntra.current.authorize(go.headers["location"], email, **claims),
                 follow_redirects=False)


def test_people_without_claude_sign_in_with_microsoft_and_start_runs_on_the_web_page(env, fake_entra):
    with client() as c:
        assert c.get("/", follow_redirects=False).headers["location"] == WEB
        first = c.get(WEB)
        assert first.status_code == 200 and first.headers["x-robots-tag"] == "noindex"
        assert f'href="{web.SIGNIN_PATH}">Sign in with Microsoft</a>' in first.text and 'name="password"' not in first.text
        assert c.post(WEB, data={"start": "1"}).status_code == 403 and not runs(env)   # not signed in

        entered = sign_in(c)                                                     # signed in: straight to a run
        assert entered.status_code == 303 and entered.headers["location"].startswith(f"{BASE}/runs/")
        cookie = entered.headers["set-cookie"].lower()
        assert f"{web.SESSION}=" in cookie and "path=/web" in cookie and "httponly" in cookie and "samesite=lax" in cookie
        assert "designer" not in cookie                                          # sealed: the browser can't read it
        assert not c.cookies.get(web.FLOW)                                       # the sign-in in progress is used up
        page = c.get(entered.headers["location"])
        assert page.status_code == 200 and 'source: "web"' in page.text
        state = c.get(entered.headers["location"] + "/state").json()
        assert state["status"] == "waiting" and state["mode"] == "replace" and not state["allow_filled"]

        again = c.get(WEB)   # signed in: Start, and opening the page (a link preview too) starts nothing
        assert "Start with a deck" in again.text and "designer@prezlab.com" in again.text and len(runs(env)) == 1
        assert "Signed in as Designer" in again.text                             # the name on the Microsoft account
        second = c.post(WEB, data={"start": "1"}, follow_redirects=False)
        assert second.status_code == 303 and second.headers["location"] != entered.headers["location"]
        assert len(runs(env)) == 2
        deck = env / "deck.pptx"   # a web run is a run like any other
        make_deck(deck, ["Revenue growth of 22%", "Team expansion", "Risk management"])
        assert run_deck(c, second.headers["location"] + "/", deck, mode="add").status_code == 200

        out = c.post(WEB, data={"signout": "1"})
        assert "signed out" in out.text and "Sign in with Microsoft" in c.get(WEB).text
        assert c.post(WEB, data={"start": "1"}).status_code == 403 and len(runs(env)) == 2
    assert connector._read(runs(env)[0].parent)["person"] == "designer@prezlab.com"


def test_the_sign_in_goes_to_microsoft_for_prezlabs_tenant_with_pkce(env, fake_entra):
    with client() as c:
        go = c.get(web.SIGNIN_PATH, follow_redirects=False)
        url = httpx2.URL(go.headers["location"])
        q = dict(url.params)
        assert url.scheme == "https" and url.host == "login.microsoftonline.com"
        assert url.path == f"/{TENANT}/oauth2/v2.0/authorize"                    # single tenant, never /common
        assert q["client_id"] == CLIENT_ID and q["response_type"] == "code" and q["response_mode"] == "query"
        assert q["redirect_uri"] == f"{BASE}/web/callback" and q["scope"] == "openid profile email"
        assert q["code_challenge_method"] == "S256" and len(q["code_challenge"]) == 43
        assert len(q["state"]) >= 40 and len(q["nonce"]) >= 40 and q["state"] != q["nonce"]
        flow = go.headers["set-cookie"].lower()
        assert f"{web.FLOW}=" in flow and "path=/web" in flow and "httponly" in flow and "max-age=600" in flow
        assert q["state"].lower() not in flow and q["nonce"].lower() not in flow   # sealed: verifier included
        assert not runs(env)                                                       # opening it starts nothing
        # Microsoft gets the secret and the verifier from the service only (checked by FakeEntra): signed in.
        assert c.get(web.CALLBACK_PATH, params=fake_entra.authorize(go.headers["location"], "designer@prezlab.com"),
                     follow_redirects=False).status_code == 303
    assert fake_entra.tokens_issued == 1


@pytest.mark.parametrize("email, claims, status, message", [
    ("guest@client.com", {}, 401, "Only Prezlab staff accounts (@prezlab.com)"),          # a guest in the tenant
    ("designer@prezlab.com", {"tid": "99999999-9999-4999-8999-999999999999",
                              "iss": "https://login.microsoftonline.com/99999999-9999-4999-8999-999999999999/v2.0"},
     502, "couldn"),                                                                       # another tenant's token
    ("designer@prezlab.com", {"aud": "11111111-1111-4111-8111-111111111111"}, 502, "couldn"),  # for another app
    ("designer@prezlab.com", {"nonce": "replayed"}, 502, "couldn"),                       # from another sign-in
    ("designer@prezlab.com", {"exp": int(time.time()) - 3600}, 502, "couldn"),             # expired
    ("not-an-email", {}, 401, "no email address"),                                        # no usable email on it
])
def test_only_prezlab_staff_with_a_valid_microsoft_sign_in_get_in(env, fake_entra, email, claims, status, message):
    with client() as c:
        refused = sign_in(c, email, **claims)
        assert refused.status_code == status and message in refused.text.replace("&#x27;", "'")
        assert "Sign in with Microsoft" in refused.text and not c.cookies.get(web.SESSION) and not runs(env)
        assert "Sign in with Microsoft" in c.get(WEB).text                       # still signed out


def test_a_cancelled_replayed_or_forged_sign_in_leads_nowhere(env, fake_entra):
    with client() as c:
        go = c.get(web.SIGNIN_PATH, follow_redirects=False)
        state = dict(httpx2.URL(go.headers["location"]).params)["state"]
        cancelled = c.get(web.CALLBACK_PATH, params={"error": "access_denied", "state": state})
        assert cancelled.status_code == 400 and "cancelled" in cancelled.text and not c.cookies.get(web.FLOW)

        go = c.get(web.SIGNIN_PATH, follow_redirects=False)
        answer = fake_entra.authorize(go.headers["location"], "designer@prezlab.com")
        wrong = c.get(web.CALLBACK_PATH, params={**answer, "state": "x" * 43})   # a code planted from elsewhere
        assert wrong.status_code == 400 and "expired" in wrong.text and not c.cookies.get(web.SESSION)
        assert c.get(web.CALLBACK_PATH, params=answer).status_code == 400       # its flow is used up already

    with client() as stranger:                                                 # no sign-in started in this browser
        assert stranger.get(web.CALLBACK_PATH, params={"code": "code-9", "state": "s"}).status_code == 400
        forged = {"Cookie": f"{web.SESSION}=" + "A" * 80}
        assert "Sign in with Microsoft" in stranger.get(WEB, headers=forged).text
        assert stranger.post(WEB, data={"start": "1"}, headers=forged).status_code == 403
        odoo_era = {"Cookie": f"{web.SESSION}=" + web._seal("session", {"email": "designer@prezlab.com",
                                                                        "name": "Designer"}, 3600)}
        assert "Sign in with Microsoft" in stranger.get(WEB, headers=odoo_era).text   # Odoo sign-ins have ended
    assert not runs(env) and fake_entra.tokens_issued == 0


def test_microsoft_problems_are_explained_and_logged(env, fake_entra, monkeypatch, caplog):
    with client() as c:
        monkeypatch.setattr(config, "ENTRA_CLIENT_SECRET", "an-expired-secret")
        refused = sign_in(c)
        assert refused.status_code == 502 and "set up correctly" in refused.text
        assert "AADSTS7000215" in caplog.text and "ENTRA_CLIENT_SECRET" in caplog.text
        assert "Trace ID" not in caplog.text and "an-expired-secret" not in caplog.text
        monkeypatch.setattr(config, "ENTRA_CLIENT_SECRET", CLIENT_SECRET)

        fake_entra.fail = "down"
        down = sign_in(c)
        assert down.status_code == 502 and "responding" in down.text
        fake_entra.fail = None
        assert sign_in(c).status_code == 303                                     # back up: signed in
    assert len(runs(env)) == 1


def test_the_web_page_is_off_unless_microsoft_sign_in_is_set_up(env, monkeypatch):
    with client() as c:
        assert c.get(WEB).status_code == 404 and c.get("/").status_code == 404
        assert c.get(web.SIGNIN_PATH).status_code == 404 and c.get(web.CALLBACK_PATH).status_code == 404
    monkeypatch.setattr(config, "LEGACY_ODOO_URL", "https://prezlab.odoo.test")   # still set up for Odoo
    connector.build_app("none")                                                   # here: the page is just off
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(RuntimeError, match="now signs in with Microsoft"):        # on Render: the old one stays up
        connector.build_app("none")
    monkeypatch.delenv("RENDER")
    monkeypatch.setattr(config, "ENTRA_TENANT_ID", TENANT)
    with pytest.raises(RuntimeError, match="ENTRA_TENANT_ID, ENTRA_CLIENT_ID and ENTRA_CLIENT_SECRET"):
        connector.build_app("none")
    monkeypatch.setattr(config, "ENTRA_CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr(config, "ENTRA_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setattr(config, "ENTRA_TENANT_ID", "prezlab.com")             # a domain, not the tenant's ID
    with pytest.raises(RuntimeError, match="ENTRA_TENANT_ID must be the app registration's ID"):
        connector.build_app("none")
    monkeypatch.setattr(config, "ENTRA_TENANT_ID", TENANT)
    monkeypatch.setattr(config, "PUBLIC_URL", "http://prezlab-icons.onrender.com")
    with pytest.raises(RuntimeError, match="ICON_PUBLIC_URL must be an https"):
        web.check()
    monkeypatch.setattr(config, "PUBLIC_URL", "https://prezlab-icons.onrender.com")
    web.check()
    assert entra.redirect_uri() == "https://prezlab-icons.onrender.com/web/callback"


# --- the test UI's runs share the same apply step ---------------------------------------------------------------

def test_the_test_ui_still_adds_chosen_suggestions(env, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "library", Library(env / "lib"))
    deck = env / "deck.pptx"
    make_deck(deck, ["Revenue growth of 22%", "Team expansion", "Risk management"])
    with TestClient(main.app) as c, open(deck, "rb") as f:
        job = c.post("/jobs", files={"deck": ("deck.pptx", f, PPTX)}, data={"mode": "suggest"}).json()
        assert len(job["picks"]) == 3
        assert c.post(f"/jobs/{job['job']}/apply", json={"picks": [], "choices": {}}).status_code == 400
        added = c.post(f"/jobs/{job['job']}/apply", json={"picks": [1]}).json()
        assert added["added"] == 1 and added["download"] == f"jobs/{job['job']}/download"
        (env / "copy.pptx").write_bytes(c.get(f"/jobs/{job['job']}/download").content)
        assert icons_in(env / "copy.pptx") == ["Icon - people-team"]
