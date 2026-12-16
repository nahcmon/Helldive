"""Reusable Windows accessibility observations and ordinary input actions."""

from functools import lru_cache
import os
from pathlib import Path
import re

import desktop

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


def find_window(hint, current=None):
    windows = desktop.windows()
    exact = next((window for window in windows if window["id"] == hint), None)
    if exact:
        return exact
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


def describe_windows():
    return "\n".join(f"{window['id']}  {window['title']}  ({window['app']})"
                     for window in desktop.windows()[:24]) or "No open windows."

def inspect_controls(target, query, monitor=None):
    try:
        api, root = root_for(target)
        ae = api.AutomationElement
        cache = api.CacheRequest()
        for prop in (ae.NameProperty, ae.ControlTypeProperty, ae.IsOffscreenProperty, ae.BoundingRectangleProperty):
            cache.Add(prop)
        active = cache.Activate()
        try:
            visible = api.PropertyCondition(ae.IsOffscreenProperty, False)
            elements = root.FindAll(api.TreeScope.Descendants, visible)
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
            caption = label if len(label) <= 512 else label[:512] + "…"
            line = f"{role}{point} {caption}"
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
    if not present:
        rect = element.Current.BoundingRectangle
        if rect.IsEmpty:
            raise ValueError("That control did not expose a visible point.")
        x, y = rect.X + rect.Width / 2, rect.Y + rect.Height / 2
    else:
        x, y = point.X, point.Y
    desktop.click_point(target, round(x), round(y), cancelled)
    return f"Clicked {label}."
