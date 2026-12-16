"""Reusable Windows accessibility observations and ordinary input actions."""

import asyncio
from functools import lru_cache
import os
from pathlib import Path
import re
import subprocess
from time import perf_counter, sleep
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree

import aiohttp

import desktop
from click_site import chromium

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"}


def normalized(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


@lru_cache(maxsize=1)
def automation():
    try:
        import clr
        wpf = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/WPF"
        for assembly in ("UIAutomationTypes", "UIAutomationClient"):
            clr.AddReference(str(wpf / (assembly + ".dll")))
        from System import IntPtr
        from System.Windows import Automation
    except Exception as error:
        raise RuntimeError("Windows UI Automation is unavailable.") from error
    return Automation, IntPtr


def root_for(target):
    api, ptr = automation()
    root = api.AutomationElement.FromHandle(ptr(desktop.checked_target(target)))
    if root is None:
        raise RuntimeError("Windows could not read that window's controls.")
    return api, root


def pattern(element, kind):
    present, value = element.TryGetCurrentPattern(kind.Pattern)
    return value if present else None


def find_window(hint, current=None):
    windows = desktop.windows()
    needle = normalized(hint.lower().removesuffix(".exe"))
    if not needle and current and current in windows:
        return current
    if needle:
        terms = needle.split()
        scored = []
        for window in windows:
            title = normalized(window["title"])
            app = normalized(window["app"].removesuffix(".exe"))
            score = 10 if needle == app else 7 if needle in title else sum(word in title or word in app for word in terms)
            if score >= min(2, len(terms)):
                scored.append((score, window))
        if not scored:
            raise ValueError(f"No open window matched {hint!r}.")
        scored.sort(key=lambda row: row[0], reverse=True)
        if len(scored) > 1 and scored[0][0] == scored[1][0]:
            if current and any(score == scored[0][0] and window["id"] == current["id"] for score, window in scored):
                return current
            raise ValueError(f"Several windows matched {hint!r}. Give a more specific title.")
        return scored[0][1]
    if not windows:
        raise ValueError("No matching desktop window is open.")
    return windows[0]


def browser_tabs(window):
    api, root = root_for(window)
    type_condition = api.PropertyCondition(api.AutomationElement.ControlTypeProperty, api.ControlType.TabItem)
    if window["app"] in {"chrome.exe", "msedge.exe", "brave.exe"}:
        identity = api.PropertyCondition(api.AutomationElement.AutomationIdProperty, "view_20")
        query = api.AndCondition(type_condition, identity)
        tabs = root.FindAll(api.TreeScope.Descendants, query)
        if tabs.Count:
            return api, tabs
    return api, root.FindAll(api.TreeScope.Descendants, type_condition)


def tab_names():
    titles = []
    for window in desktop.windows():
        if window["app"] in BROWSERS and not desktop.is_minimized(int(window["id"])):
            _, tabs = browser_tabs(window)
            for tab in tabs:
                title = str(tab.Current.Name).strip()
                if title and title not in titles:
                    titles.append(title[:180])
    return titles[:20]


def select_tab(hint, current, cancelled, refresh=False):
    windows = [window for window in desktop.windows() if window["app"] in BROWSERS]
    if current and current["app"] in BROWSERS:
        windows.sort(key=lambda window: window["id"] != current["id"])
    needle = normalized(hint)
    browser = hint.lower().removesuffix(".exe") + ".exe"
    if browser in BROWSERS:
        windows = [window for window in windows if window["app"] == browser]
        needle = ""
    if not windows:
        raise ValueError("No matching browser is open.")
    if not needle or re.fullmatch(
        r"(?:(?:the )?(?:current|active|selected)|this)(?: (?:browser|chrome|edge|firefox|brave))? (?:tab|page)",
        needle,
    ):
        window = windows[0]
        if not refresh:
            desktop.activate(desktop.checked_target(window), cancelled)
            return window, window["title"]
        return window, _reload(window, None, cancelled)
    terms = [word for word in needle.split() if len(word) > 2]
    matches = []
    for window in windows:
        if cancelled():
            return None, ""
        api, tabs = browser_tabs(window)
        for tab in tabs:
            title = str(tab.Current.Name)
            label = normalized(title)
            app = window["app"].removesuffix(".exe")
            hit_count = sum(word in label for word in terms if word != app)
            score = 20 if label == needle else 10 if needle in label else hit_count
            if score and (score >= len(terms) or len(terms) <= 3):
                matches.append((score, window, title, tab, api))
    matches.sort(key=lambda row: row[0], reverse=True)
    if not matches or (len(matches) > 1 and matches[0][0] == matches[1][0]):
        raise ValueError(f"Couldn't uniquely match an open browser tab to {hint!r}.")
    _, window, title, tab, api = matches[0]
    selection = pattern(tab, api.SelectionItemPattern)
    if not selection:
        raise ValueError("The browser did not expose a tab selection control.")
    if cancelled():
        return None, ""
    if not selection.Current.IsSelected:
        selection.Select()
        if not selection.Current.IsSelected:
            raise ValueError("The browser did not select the named tab.")
    if refresh:
        return window, _reload(window, title, cancelled)
    desktop.activate(desktop.checked_target(window), cancelled)
    return window, title


def _reload(window, title, cancelled):
    if cancelled():
        return ""
    if window["app"] == "chrome.exe":
        api, root = root_for(window)
        button = root.FindFirst(api.TreeScope.Descendants,
                                api.PropertyCondition(api.AutomationElement.AutomationIdProperty, "view_1003"))
        invoke = pattern(button, api.InvokePattern) if button else None
        if invoke and not re.search(r"stop|abbrechen|anhalten", str(button.Current.Name), re.I) and not cancelled():
            invoke.Invoke()
            return f"Refreshed {title.rstrip('.') if title else 'the current Chrome tab'}."
    desktop.execute("key", {"key": "ctrl+r"}, None, None, window, cancelled)
    return f"Refreshed {title or 'the current browser tab'}."


def inspect_controls(target, query, monitor=None):
    try:
        api, root = root_for(target)
        document = root.FindFirst(api.TreeScope.Descendants,
                                  api.PropertyCondition(api.AutomationElement.ControlTypeProperty, api.ControlType.Document))
        root = document or root
        ae = api.AutomationElement
        cache = api.CacheRequest()
        for prop in (ae.NameProperty, ae.ControlTypeProperty, ae.IsOffscreenProperty, ae.BoundingRectangleProperty):
            cache.Add(prop)
        active = cache.Activate()
        try:
            elements = root.FindAll(api.TreeScope.Descendants, api.Condition.TrueCondition)
        finally:
            active.Dispose()
        needle = normalized(query)
        lines, seen = [], set()
        length = 0
        for element in elements:
            item = element.Cached
            label = " ".join(str(item.Name or "").split())
            if not label and item.ControlType != api.ControlType.Edit:
                continue
            role = str(item.ControlType.ProgrammaticName).split(".")[-1]
            rect = item.BoundingRectangle
            if needle and needle not in normalized(label):
                continue
            if item.IsOffscreen:
                continue
            point = ""
            if not rect.IsEmpty:
                x, y = round(rect.X + rect.Width / 2), round(rect.Y + rect.Height / 2)
                if monitor:
                    left, top, right, bottom = monitor.bounds
                    if left <= x < right and top <= y < bottom:
                        point = f" ({round(1000 * (x - left) / (right - left - 1))},{round(1000 * (y - top) / (bottom - top - 1))})"
                else:
                    point = f" ({x},{y})"
            token = (label, role, point)
            if token in seen:
                continue
            seen.add(token)
            line = f"{role}{point} {label[:180]}"
            length += len(line)
            lines.append(line)
            if length >= 4500:
                break
        body = "\n".join(lines)
        coords = "Screen coordinates 0–1000" if monitor else "Desktop pixel coordinates"
        return f"Window: {target['title']} | {coords}\n{body or 'No matching visible controls. Use the screenshot.'}"
    except (RuntimeError, ValueError):
        raise
    except Exception as error:
        raise RuntimeError("Couldn't inspect the current window. Use the screenshot.") from error


def click_control(target, label, cancelled):
    api, root = root_for(target)
    ae = api.AutomationElement
    exact = api.PropertyCondition(ae.NameProperty, label, api.PropertyConditionFlags.IgnoreCase)
    allowed = {"Button", "Hyperlink", "MenuItem", "CheckBox", "RadioButton", "TabItem", "ListItem"}
    matches = [element for element in root.FindAll(api.TreeScope.Descendants, exact)
               if str(element.Current.ControlType.ProgrammaticName).split(".")[-1] in allowed
               and element.Current.IsEnabled and not element.Current.IsOffscreen]
    if len(matches) != 1:
        raise ValueError("That control wasn't uniquely visible. Inspect again or click its screen coordinates.")
    element = matches[0]
    if cancelled():
        return None
    present, point = element.TryGetClickablePoint()
    if present:
        desktop.click_point(target, round(point.X), round(point.Y), cancelled)
    else:
        invoke = pattern(element, api.InvokePattern)
        if not invoke:
            raise ValueError("That control did not expose a clickable point.")
        if cancelled():
            return None
        invoke.Invoke()
    return f"Clicked {label}."


def open_url(url, cancelled):
    if any(ord(character) < 33 for character in url):
        raise ValueError("The web address contains spaces or control characters.")
    if "://" not in url and re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:/[^\s]*)?", url, re.I):
        url = "https://" + url
    value = urlsplit(url)
    if value.scheme not in {"http", "https"} or not value.hostname or value.username or value.password:
        raise ValueError("Enter a regular HTTP or HTTPS web address.")
    if cancelled():
        return None, ""
    subprocess.Popen([str(chromium()), "--new-tab", url], close_fds=True)
    deadline = perf_counter() + 2.4
    while not cancelled() and perf_counter() < deadline:
        try:
            foreground = desktop.window_info(desktop.get_foreground())
        except ValueError:
            foreground = {}
        if foreground.get("app") in BROWSERS:
            api, root = root_for(foreground)
            document = root.FindFirst(api.TreeScope.Descendants,
                                      api.PropertyCondition(api.AutomationElement.ControlTypeProperty, api.ControlType.Document))
            if document is not None:
                address = pattern(document, api.ValuePattern)
                location = str(address.Current.Value) if address else ""
                host = urlsplit(location if "://" in location else "https://" + location).hostname
                if host and host.removeprefix("www.") == value.hostname.removeprefix("www."):
                    name = str(document.Current.Name)
                    if re.search(r"chrome-error:|webpage not available|site can.t be reached|website ist nicht erreichbar",
                                 location + " " + name, re.I):
                        raise ValueError(f"Chrome could not load {url}. Search for another result.")
                    return foreground, f"Opened {url}. The page title is {name!r}."
                if location.startswith("chrome-error:") or "Netzwerkfehler" in foreground["title"]:
                    raise ValueError(f"Chrome could not load {url}. Search for another result.")
        sleep(.12)
    return None, f"Sent {url} to the browser. Inspect the tab to verify that the page loaded."


async def search_web(query):
    url = "https://www.bing.com/search?" + urlencode({"format": "rss", "q": query, "setlang": "en-US"})
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=7)) as http:
        async with http.get(url) as response:
            response.raise_for_status()
            data = await response.content.read(300000)
    try:
        rows = ElementTree.fromstring(data).findall("./channel/item")[:8]
    except ElementTree.ParseError as error:
        raise RuntimeError("The public search results were unavailable.") from error
    lines = []
    for row in rows:
        title, link, description = (row.findtext(key, "").strip() for key in ("title", "link", "description"))
        if title and urlsplit(link).scheme in {"http", "https"}:
            lines.append(f"{title} | {link} | {description[:220]}")
    return "\n".join(lines) or "No public search results were found."
