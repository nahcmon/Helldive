"""A bounded online click-speed test in an isolated Chromium window."""

import asyncio
import os
from pathlib import Path
import shutil
import tempfile
from time import perf_counter

import aiohttp

from action_review import assess
from engine import RUNTIME

SITE = "https://click-speed-test.com/"
READ_PAD = r"""(() => {
    if (location.origin !== "https://click-speed-test.com" || location.pathname !== "/") return null;
    const pad = document.querySelector("button[data-pad]");
    const result = document.querySelector("[data-result]");
    const duration = Number(document.querySelector('[data-duration][aria-pressed="true"]')?.dataset.duration);
    if (!pad || !result) return null;
    const r = pad?.getBoundingClientRect();
    const x = r ? r.x + r.width / 2 : 0, y = r ? r.y + r.height / 2 : 0;
    const inside = pad && x > 0 && y > 0 && x < innerWidth && y < innerHeight;
    const at = inside ? document.elementFromPoint(x, y) : null;
    const hit = Boolean(at && !pad.disabled && pad.contains(at));
    const count = Number(document.querySelector(result.hidden ? "[data-clicks]" : "[data-result-clicks]")?.textContent);
    return {x, y, hit, count, duration, phase: !result.hidden ? "done" : count > 0 ? "live" : "ready"};
})()"""
SCROLL_PAD = """(() => {
    if (location.origin === "https://click-speed-test.com" && location.pathname === "/") {
        document.querySelector("button[data-pad]")?.scrollIntoView({block:"center"});
    }
})()"""


def chromium():
    local = Path(os.environ["LOCALAPPDATA"])
    program_files = Path(os.environ["ProgramFiles"])
    program_files_x86 = Path(os.environ.get("ProgramFiles(x86)", program_files))
    for path in (program_files / "Google/Chrome/Application/chrome.exe",
                 local / "Google/Chrome/Application/chrome.exe",
                 program_files_x86 / "Microsoft/Edge/Application/msedge.exe"):
        if path.is_file():
            return path
    raise RuntimeError("The online click test needs Chrome or Edge.")


class Inspector:
    def __init__(self, socket):
        self.socket = socket
        self.serial = 0

    async def call(self, method, **params):
        self.serial += 1
        serial = self.serial
        await self.socket.send_json({"id": serial, "method": method, "params": params})
        while True:
            answer = await self.socket.receive_json(timeout=4)
            if answer.get("id") == serial:
                if "error" in answer:
                    raise RuntimeError(answer["error"]["message"])
                return answer["result"]

    async def read(self, expression):
        response = await self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        if response.get("exceptionDetails"):
            return None
        return response["result"].get("value")

    async def target(self):
        return await self.read(READ_PAD)

    async def click(self, point):
        for event, down in (("mousePressed", 1), ("mouseReleased", 0)):
            await self.call("Input.dispatchMouseEvent", type=event, x=point["x"], y=point["y"],
                            button="left", buttons=down, clickCount=1, pointerType="mouse")

async def one_click(engine):
    choice = ""
    prompt = (
        "Which action follows this instruction: click the enabled test pad now. "
        "A: click the test pad. B: stop. Answer with A or B:"
    )
    messages = [{"role": "user", "content": prompt}]
    async for chunk in engine.completion(messages, limit=2, grammar='root ::= "A" | "B"'):
        choice += "".join((c.get("delta", {}).get("content") or "") for c in chunk.get("choices", []))
    return choice.strip().upper() == "A"


async def run_click_site(engine, notify, headless=True):
    RUNTIME.mkdir(exist_ok=True)
    profile = Path(tempfile.mkdtemp(prefix="cps-browser-", dir=RUNTIME))
    browser = None
    try:
        flags = ["--headless=new"] if headless else []
        browser = await asyncio.create_subprocess_exec(
            str(chromium()), f"--user-data-dir={profile}", "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check",
            "--disable-background-networking", "--window-size=1170,860", *flags, f"--app={SITE}",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        timeout = aiohttp.ClientTimeout(total=3)
        async with aiohttp.ClientSession(timeout=timeout) as http:
            address = profile / "DevToolsActivePort"
            for _ in range(80):
                if browser.returncode is not None:
                    raise RuntimeError("The isolated browser closed before the test started.")
                if address.is_file():
                    port = address.read_text(encoding="utf-8").splitlines()[0]
                    try:
                        async with http.get(f"http://127.0.0.1:{port}/json/list") as response:
                            pages = await response.json()
                        page = next((p for p in pages if p.get("type") == "page" and p.get("url") == SITE), None)
                        if page:
                            break
                    except (aiohttp.ClientError, TimeoutError):
                        pass
                await asyncio.sleep(.2)
            else:
                raise RuntimeError("Could not reach the click-test website in the isolated browser.")
            async with http.ws_connect(page["webSocketDebuggerUrl"]) as socket:
                ui = Inspector(socket)
                await ui.call("Page.bringToFront")
                await ui.read(SCROLL_PAD)
                state = None
                for _ in range(32):
                    state = await ui.target()
                    if state and state["hit"] and state["phase"] == "ready" and state["count"] == 0 and state["duration"] == 5:
                        break
                    if not state or not state["hit"]:
                        await ui.read(SCROLL_PAD)
                    await asyncio.sleep(.2)
                else:
                    raise RuntimeError("The website's five-second test pad was unavailable.")
                await notify("The click test is ready.")
                begun = None
                sent = 0
                duration = state["duration"]
                while sent < 64 and (begun is None or perf_counter() - begun <= duration - .04):
                    started = perf_counter()
                    if not state or not state["hit"] or state["count"] is None or state["phase"] == "done":
                        break
                    decision = assess("click", "Click the test pad", "Click speed test", opted_in=True)
                    if not decision.automatic or not await one_click(engine):
                        if sent == 0:
                            raise RuntimeError("The model or the local reviewer declined the first site click.")
                        break
                    checked = await ui.target()
                    if not checked or not checked["hit"] or checked["count"] != state["count"] or checked["phase"] == "done":
                        if sent == 0:
                            raise RuntimeError("The test pad moved or became covered before the first click.")
                        state = checked
                        await asyncio.sleep(.035)
                        continue
                    if begun is None:
                        begun = perf_counter()
                    elif perf_counter() - begun > duration - .025:
                        break
                    await ui.click(checked)
                    sent += 1
                    await asyncio.sleep(max(0, .085 - (perf_counter() - started)))
                    state = await ui.target()
                if begun is None:
                    raise RuntimeError("The model did not approve the first site click.")
                await asyncio.sleep(max(.1, duration + .25 - (perf_counter() - begun)))
                final = await ui.target()
                if not final or final["phase"] != "done" or not final["count"] or final["count"] > sent:
                    raise RuntimeError("The site did not return a verifiable click count.")
                count = final["count"]
                return (f"The site counted {count} clicks in {duration:.0f} seconds "
                        f"({count / duration:.2f} CPS, {60 * count / duration:.0f} clicks/min equivalent). "
                        f"Helldive issued {sent} model-approved clicks.")
    finally:
        if browser and browser.returncode is None:
            browser.terminate()
            await browser.wait()
        if profile.resolve().parent == RUNTIME.resolve():
            try:
                shutil.rmtree(profile)
            except OSError:
                pass
