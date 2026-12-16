"""Reproduce decode and reviewed, vision-directed click measurements on Windows."""

import argparse
import asyncio
import ctypes
import json
import os
from pathlib import Path
import random
from statistics import median, quantiles
from time import perf_counter
import tkinter as tk

from action_review import assess
from app import uri
import desktop
from engine import BF16, Engine, Q5, Q8


async def decode(engine):
    results = []
    for i in range(4):
        messages = [{"role": "user", "content": f"Case {i}. Write a 130-word story about a red notebook on a train."}]
        first = None
        timing = {}
        start = perf_counter()
        async for chunk in engine.completion(messages, limit=120):
            if first is None and (chunk["choices"][0]["delta"].get("content") or ""):
                first = (perf_counter() - start) * 1000
            timing = chunk.get("timings") or timing
        results.append({"first_ms": first, "prefill_ms": timing["prompt_ms"], "prompt_tokens": timing["prompt_n"],
                        "tok_s": timing["predicted_per_second"], "tokens": timing["predicted_n"]})
    return results[1:]


class Fixture:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Helldive click benchmark")
        self.root.geometry("352x192+120+120")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)
        self.canvas = tk.Canvas(self.root, width=352, height=192, highlightthickness=0, bg="#fbfbfb")
        self.canvas.pack()
        self.items = [
            self.canvas.create_rectangle(12, 12, 162, 180, width=0),
            self.canvas.create_rectangle(190, 12, 340, 180, width=0),
        ]
        self.canvas.bind("<ButtonRelease-1>", self.clicked)
        self.root.update()
        handle = desktop.get_ancestor(self.root.winfo_id(), 2)
        self.target = desktop.window_info(handle)
        self.received = None
        x, y = self.canvas.winfo_rootx(), self.canvas.winfo_rooty()
        self.area = desktop.Monitor("benchmark", (x, y, x + 352, y + 192))

    def clicked(self, event):
        self.received = 0 if event.x < 176 else 1

    def show(self, answer, index):
        self.received = None
        shade = 20 + index % 20
        colors = [f"#{shade:02x}c31a", f"#dd171{index % 10}"]
        for side, item in enumerate(self.items):
            self.canvas.itemconfigure(item, fill=colors[int(side != answer)])
        self.root.update()
        ctypes.WinDLL("dwmapi").DwmFlush()


async def clicks(engine, number):
    fixture = Fixture()
    rng = random.Random(731)
    rows = []
    try:
        for index in range(number + 3):
            if all(desktop.get_state(code) & 0x8000 for code in (0x11, 0x12, 0x20)):
                raise RuntimeError("Benchmark stopped by the desktop shortcut.")
            answer = rng.randrange(2)
            begin = perf_counter()
            fixture.show(answer, index)
            frame = desktop.capture(fixture.area, max_width=352)
            prompt = "Choose the green rectangle. Output A for left or B for right. Output one letter only."
            messages = [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": uri(frame)}}, {"type": "text", "text": prompt}
            ]}]
            choice = ""
            async for chunk in engine.completion(messages, limit=1):
                choice += chunk["choices"][0]["delta"].get("content") or ""
            decision = assess("click", "Click the green rectangle", "Helldive click benchmark", opted_in=True)
            aimed = {"A": 0, "B": 1}.get(choice.strip().upper())
            error = ""
            if aimed is not None and decision.automatic:
                try:
                    desktop.execute("click", {"x": (245, 755)[aimed], "y": 500}, fixture.area, frame, fixture.target)
                except ValueError as exc:
                    error = str(exc)
            while aimed is not None and not error and fixture.received is None and perf_counter() - begin < .85:
                fixture.root.update()
                await asyncio.sleep(.001)
            rows.append({"ms": (perf_counter() - begin) * 1000, "review_ms": decision.ms,
                         "expected": answer, "choice": choice.strip(), "received": fixture.received, "error": error})
    finally:
        fixture.root.destroy()
    return rows[3:]


async def run(args):
    os.environ["HELLDIVE_MODEL"] = str({"bf16": BF16, "q5": Q5, "q8": Q8}[args.weights])
    engine = Engine()
    try:
        await engine.start()
        if not engine.ready:
            raise RuntimeError(engine.error)
        results = {"weights": args.weights, "decode": await decode(engine)}
        if args.clicks:
            rows = await clicks(engine, args.clicks)
            times = [r["ms"] for r in rows]
            verified = sum(r["received"] == r["expected"] for r in rows)
            results["clicks"] = {
                "count": len(rows), "verified": verified, "verified_per_minute": 60000 * verified / sum(times),
                "p50_ms": median(times), "p95_ms": quantiles(times, n=20, method="inclusive")[-1],
                "review_p50_ms": median(r["review_ms"] for r in rows), "rounds": rows,
            }
        if args.output:
            args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(json.dumps(results, indent=2))
    finally:
        await engine.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", choices=["bf16", "q5", "q8"], default="q8")
    parser.add_argument("--clicks", type=int, default=0, choices=range(3, 601), metavar="3–600")
    parser.add_argument("--output", type=Path)
    asyncio.run(run(parser.parse_args()))
