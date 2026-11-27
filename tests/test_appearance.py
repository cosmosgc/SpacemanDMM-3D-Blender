import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appearance import WHITE, appearance_rgba, color_rgba, linear_rgba


class AppearanceTests(unittest.TestCase):
    def test_literal_colors_and_null_reset(self):
        self.assertEqual(color_rgba("#f80"), (1, 136 / 255, 0, 1))
        self.assertEqual(color_rgba("#ff880080"), (1, 136 / 255, 0, 128 / 255))
        self.assertEqual(color_rgba("#f008"), (1, 0, 0, 136 / 255))
        self.assertEqual(color_rgba("rgb(255, 0, 128, 64)"), (1, 0, 128 / 255, 64 / 255))
        self.assertEqual(color_rgba("null"), WHITE)

    def test_color_alpha_and_atom_alpha_multiply(self):
        rgba, unsupported = appearance_rgba({"color": "#ff000080", "alpha": "128"})
        self.assertEqual(rgba, (1, 0, 0, (128 / 255) ** 2))
        self.assertFalse(unsupported)
        self.assertEqual(appearance_rgba({"alpha": "-20"})[0][3], 0)
        self.assertEqual(appearance_rgba({"alpha": "300"})[0][3], 1)

    def test_unsupported_expressions_are_reported_without_execution(self):
        for value in ("COLOR_CUSTOM", "rgb(256, 0, 0)", "list(1, 0, 0)", "rgb(rand(255), 0, 0)"):
            rgba, unsupported = appearance_rgba({"color": value, "alpha": "NaN"})
            self.assertEqual(rgba, WHITE)
            self.assertEqual(unsupported, {"color": value, "alpha": "NaN"})

    def test_shader_conversion_preserves_alpha(self):
        linear = linear_rgba((0.5, 0.02, 1, 0.5))
        self.assertAlmostEqual(linear[0], 0.21404114)
        self.assertAlmostEqual(linear[1], 0.02 / 12.92)
        self.assertEqual(linear[2:], (1, 0.5))


if __name__ == "__main__":
    unittest.main()
