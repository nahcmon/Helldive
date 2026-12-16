import unittest
from types import SimpleNamespace

from annotations import Annotations


class AnnotationTests(unittest.TestCase):
    def setUp(self):
        self.board = Annotations()
        self.monitor = SimpleNamespace(id="test")

    def test_write_edit_and_erase(self):
        self.board.apply("write_screen", {"x": 20, "y": 40, "text": "Draft"}, self.monitor)
        self.board.apply("edit_annotation", {"id": 1, "text": "Review", "x": 160, "color": "blue"}, None)
        note = self.board.items[1]
        self.assertEqual((note.text, note.points, note.color), ("Review", ((160, 40),), "blue"))
        self.board.apply("erase_annotation", {"id": 1}, None)
        self.assertFalse(self.board.items)

    def test_moving_a_stroke_preserves_its_shape(self):
        points = [{"x": 40, "y": 45}, {"x": 70, "y": 50}, {"x": 80, "y": 90}]
        self.board.apply("draw_screen", {"shape": "freehand", "points": points}, self.monitor)
        self.board.apply("edit_annotation", {"id": 1, "x": 100, "y": 100}, None)
        self.assertEqual(self.board.items[1].points, ((100, 100), (130, 105), (140, 145)))
        with self.assertRaises(ValueError):
            self.board.apply("edit_annotation", {"id": 1, "x": 999}, None)
        self.assertEqual(self.board.items[1].points[0], (100, 100))
