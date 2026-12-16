"""Editable notes and drawings in monitor-relative screen coordinates."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import count
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from desktop import Monitor


COLORS = {
    "orange": "#ff8254", "red": "#ff4f55", "yellow": "#ffd45c", "green": "#63e6a3",
    "blue": "#66c7ff", "purple": "#c7a6ff", "white": "#ffffff", "black": "#101014",
}
SHAPES = ("line", "arrow", "rectangle", "ellipse", "freehand")
ACTIONS = {"write_screen", "draw_screen", "edit_annotation", "erase_annotation"}


@dataclass(frozen=True)
class Annotation:
    id: int
    monitor: Monitor
    shape: str
    color: str
    points: tuple[tuple[int, int], ...]
    text: str = ""
    size: int = 28


def drawing_points(shape, points):
    pairs = tuple((point["x"], point["y"]) for point in points)
    if shape != "freehand" and len(pairs) != 2:
        raise ValueError(f"{shape.capitalize()} drawings need two endpoints.")
    if len(set(pairs)) < 2:
        raise ValueError("Choose distinct points for the drawing.")
    return pairs


class Annotations:
    def __init__(self):
        self.items = {}
        self.ids = count(1)

    def describe(self):
        rows = []
        for item in list(self.items.values())[-12:]:
            content = f"note {item.text[:100]!r} at size {item.size}" if item.shape == "text" else item.shape
            x, y = item.points[0]
            where = f"at ({x}, {y})"
            if len(item.points) > 1:
                where += f" ending at {item.points[-1]}"
            rows.append(f"#{item.id} {item.color} {content} {where}")
        return " | ".join(rows)

    def apply(self, name, args, monitor):
        if name == "erase_annotation" and args["id"] == 0:
            removed = len(self.items)
            self.items.clear()
            return f"Erased {removed} on-screen annotation{'s' if removed != 1 else ''}."
        if name in {"edit_annotation", "erase_annotation"}:
            identifier = args["id"]
            original = self.items.get(identifier)
            if original is None:
                raise ValueError(f"Annotation #{identifier} is gone. Ask about the annotations currently on screen.")
            if name == "erase_annotation":
                del self.items[identifier]
                return f"Erased annotation #{identifier}."
            self.items[identifier] = self.edit(original, args)
            return f"Updated annotation #{identifier}."
        if monitor is None:
            raise ValueError("Share the screen you want to draw on.")
        if len(self.items) >= 64:
            raise ValueError("Erase an annotation before adding another.")
        color = args.get("color", "orange")
        if name == "write_screen":
            text = args["text"].strip()
            if not text:
                raise ValueError("Give me some text to put on screen.")
            mark = Annotation(next(self.ids), monitor, "text", color, ((args["x"], args["y"]),),
                              text, args.get("size", 28))
        else:
            shape = args["shape"]
            points = drawing_points(shape, args["points"])
            mark = Annotation(next(self.ids), monitor, shape, color, points)
        self.items[mark.id] = mark
        if mark.shape == "text":
            return f"Wrote note #{mark.id} on screen."
        return f"Drew a {mark.shape} on screen as annotation #{mark.id}."

    @staticmethod
    def edit(mark, args):
        if len(args) == 1:
            raise ValueError("Say what to change in the annotation.")
        changes = {key: args[key] for key in ("color", "text", "size", "shape") if key in args}
        if mark.shape == "text":
            if "shape" in args or "points" in args:
                raise ValueError("Use x and y to move a written note.")
            if "text" in changes:
                changes["text"] = changes["text"].strip()
                if not changes["text"]:
                    raise ValueError("Give me new note text, or erase the note.")
        elif "text" in args or "size" in args:
            raise ValueError("Edit a drawing with its color, shape, points, or position.")
        else:
            points = args.get("points", [{"x": x, "y": y} for x, y in mark.points])
            changes["points"] = drawing_points(changes.get("shape", mark.shape), points)
        if "x" in args or "y" in args:
            points = changes.get("points", mark.points)
            x, y = points[0]
            dx, dy = args.get("x", x) - x, args.get("y", y) - y
            moved = tuple((px + dx, py + dy) for px, py in points)
            if any(not (0 <= px <= 1000 and 0 <= py <= 1000) for px, py in moved):
                raise ValueError("That position would move part of the drawing off screen.")
            changes["points"] = moved
        return replace(mark, **changes)


def paint(canvas, marks, width, height):
    canvas.delete("all")
    for mark in marks:
        color = COLORS[mark.color]
        outline = "#ffffff" if mark.color == "black" else "#151419"
        points = [(round(x * (width - 1) / 1000), round(y * (height - 1) / 1000)) for x, y in mark.points]
        pixels = [value for point in points for value in point]
        if mark.shape == "text":
            x, y = points[0]
            x = min(max(8, x), width - 8)
            y = min(max(8, y), height - 8)
            right = x > width - 260
            anchor = ("s" if y > height - 90 else "n") + ("e" if right else "w")
            font = ("Segoe UI", -mark.size, "bold")
            text_width = x - 8 if right else width - x - 8
            options = {"anchor": anchor, "font": font, "text": mark.text, "width": min(560, text_width)}
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 2)):
                canvas.create_text(x + dx, y + dy, fill=outline, **options)
            canvas.create_text(x, y, fill=color, **options)
        elif mark.shape in {"rectangle", "ellipse"}:
            draw = canvas.create_rectangle if mark.shape == "rectangle" else canvas.create_oval
            draw(*pixels, outline=outline, width=8)
            draw(*pixels, outline=color, width=4)
        else:
            options = {"capstyle": "round", "joinstyle": "round"}
            if mark.shape == "arrow":
                canvas.create_line(*pixels, fill=outline, width=8, arrow="last", arrowshape=(17, 22, 8), **options)
                canvas.create_line(*pixels, fill=color, width=4, arrow="last", arrowshape=(15, 19, 6), **options)
            else:
                canvas.create_line(*pixels, fill=outline, width=8, **options)
                canvas.create_line(*pixels, fill=color, width=4, **options)
