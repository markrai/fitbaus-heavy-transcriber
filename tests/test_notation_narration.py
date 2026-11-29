import unittest

from transcriber.contract import AudioIdentity, Cue, TranscriptWindow

from stem.notation_narration import (
    MAX_GAP_MS, MAX_JOIN_DURATION_MS, NARRATION_NOTATION_VERSION,
    NotationCueSpan, recognize_narration, recognize_window,
)


class NarrationNotationTests(unittest.TestCase):
    def pairs(self, source):
        matches = recognize_narration(source)
        for match in matches:
            self.assertEqual(source[match.start:match.end], match.source_text)
        return [(match.source_text, match.latex) for match in matches]

    def test_mass_energy_in_ordinary_prose(self):
        for phrase in ("E Equals M C Square", "e equals mc squared", "E=mc²"):
            source = "Einstein's equation " + phrase + " is famous."
            self.assertEqual(self.pairs(source), [(phrase, "E=mc^{2}")])

    def test_multiple_expressions_preserve_surrounding_prose(self):
        text = "📘 Consider x squared plus three x minus two, and then y cubed. The result is unchanged."
        self.assertEqual(self.pairs(text), [
            ("x squared plus three x minus two", "x^{2}+3x-2"),
            ("y cubed", "y^{3}"),
        ])
        first, second = recognize_narration(text)
        self.assertEqual(text[:first.start], "📘 Consider ")
        self.assertEqual(text[first.end:second.start], ", and then ")
        self.assertEqual(text[second.end:], ". The result is unchanged.")

    def test_functions_fractions_and_noncanonical_equations(self):
        self.assertEqual(self.pairs("Take the square root of x, followed by y divided by z."),
                         [("square root of x", r"\sqrt{x}"), ("y divided by z", r"\frac{y}{z}")])
        self.assertEqual(self.pairs("We can write x sub two equals seven. This is arbitrary."),
                         [("x sub two equals seven", "x_{2}=7")])
        self.assertEqual(self.pairs("Suppose a squared plus b squared equals c squared."),
                         [("a squared plus b squared equals c squared", "a^{2}+b^{2}=c^{2}")])
        self.assertEqual(self.pairs("The narrator says three plus four equals eight."),
                         [("three plus four equals eight", "3+4=8")])

    def test_ordinary_prose_and_ambiguous_expressions_are_not_salvaged(self):
        for source in (
            "We walk two times a day.",
            "A squared away cabinet is useful.",
            "The square root of the problem is unclear.",
            "It is at least five people.",
            "An ordinary story about infinity.",
            "The result is x to the power of n plus one.",
            "Consider a plus b over c.",
            "Take the square root of x plus y.",
            "We wrote x squared plus.",
            "We wrote x squared, plus y squared.",
            "We wrote x squared. Plus y squared.",
            "We wrote x squared divided.",
            "We wrote x squared squared.",
            "The phrase e equals mc square meters is not an equation.",
        ):
            with self.subTest(source=source):
                self.assertEqual(self.pairs(source), [])
        self.assertEqual(self.pairs("We heard x squared and then discussed nothing."), [("x squared", "x^{2}")])
        self.assertEqual(self.pairs("x squared and y squared"), [
            ("x squared", "x^{2}"), ("y squared", "y^{2}"),
        ])

    def test_named_symbols_and_prose_collisions(self):
        from stem.tokenizer import GREEK
        from stem.notation_latex import LOWER_GREEK
        for name in GREEK:
            with self.subTest(name=name):
                self.assertEqual(self.pairs("Use the Greek letter " + name + "."),
                                 [(name, LOWER_GREEK[name])])
        for source, phrase, latex in (
            ("The value of pi is important.", "pi", r"\pi"),
            ("Consider two pi r.", "two pi r", r"2\pi r"),
            ("Use three theta here.", "three theta", r"3\theta"),
            ("Use capital sigma here.", "capital sigma", r"\Sigma"),
            ("Recall h-bar.", "h-bar", r"\hbar"),
            ("Take π.", "π", r"\pi"),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.pairs(source), [(phrase, latex)])
        for source in ("Infinity is a concept.", "An infinity of possibilities.",
                       "The river delta.", "Beta testing.", "An alpha version.",
                       "Not one iota of evidence.", "A gamma ray.",
                       "Omega-3 fatty acids.", "Raspberry Pi.", "Pi Day.",
                       "Life of Pi.", "We ate pie.", "Two beta versions."):
            with self.subTest(source=source):
                self.assertEqual(self.pairs(source), [])

    def test_bounds_and_determinism(self):
        for source in (None, 4, "x" * 32769, "x\x00", "\ud800"):
            with self.subTest(source_type=type(source).__name__), self.assertRaises(ValueError):
                recognize_narration(source)
        self.assertEqual(self.pairs("x squared\n y cubed"), [("x squared", "x^{2}"), ("y cubed", "y^{3}")])
        text = "The answer is x squared."
        self.assertEqual(recognize_narration(text), recognize_narration(text))


class CueNotationTests(unittest.TestCase):
    identity = AudioIdentity("home", "book", "a" * 64)

    def window(self, *texts, gap=100, duration=1000):
        cues = tuple(Cue(i * (duration + gap), i * (duration + gap) + duration, text)
                     for i, text in enumerate(texts))
        return TranscriptWindow(self.identity, 0, 300000, cues)

    def matches(self, *texts, **kwargs):
        window = self.window(*texts, **kwargs)
        result = recognize_window(window)
        self.assertEqual(result.book_key, self.identity.cache_key())
        self.assertEqual(result.policy_version, NARRATION_NOTATION_VERSION)
        self.assertEqual((result.window_start_ms, result.window_end_ms), (0, 300000))
        for match in result.matches:
            for part in match.spans:
                cue = window.cues[part.cue_index]
                self.assertEqual(cue.text[part.start:part.end], part.source_text)
                self.assertEqual((part.start_ms, part.end_ms), (cue.start_ms, cue.end_ms))
        return result.matches

    def test_cross_cue_math_with_prose_at_both_edges(self):
        one = "Consider x squared plus"
        two = " y squared equals r squared, which is a circle."
        matches = self.matches(one, two)
        self.assertEqual(len(matches), 1)
        match = matches[0]
        self.assertEqual(match.latex, "x^{2}+y^{2}=r^{2}")
        self.assertEqual(match.spans, (
            NotationCueSpan(0, len("Consider "), len(one), 0, 1000, "x squared plus"),
            NotationCueSpan(1, 1, two.index(","), 1100, 2100, "y squared equals r squared"),
        ))
        self.assertEqual((match.start_ms, match.end_ms), (0, 2100))

    def test_three_cues_and_split_operators(self):
        cases = (
            (("x squared", "plus y squared equals", "r squared."), "x^{2}+y^{2}=r^{2}"),
            (("Einstein said E equals", "M C", "square in this example."), "E=mc^{2}"),
            (("E equals M", "C", "square."), "E=mc^{2}"),
            (("E equals M", "C squared."), "E=mc^{2}"),
            (("x is greater", "than or equal to zero."), r"x\geq0"),
            (("x", "squared."), "x^{2}"),
            (("x divided", "by y."), r"\frac{x}{y}"),
        )
        for texts, expected in cases:
            with self.subTest(texts=texts):
                matches = self.matches(*texts)
                self.assertEqual(len(matches), 1)
                self.assertEqual(matches[0].latex, expected)
                self.assertEqual(len(matches[0].spans), len(texts))

    def test_independent_cues_are_not_multiplied_or_duplicated(self):
        matches = self.matches("Consider x squared.", "We also have y cubed.", "z squared", "w cubed")
        self.assertEqual([m.latex for m in matches], ["x^{2}", "y^{3}", "z^{2}", "w^{3}"])
        self.assertEqual([m.spans[0].cue_index for m in matches], [0, 1, 2, 3])

    def test_linked_runs_fail_closed_at_limits_and_sentence_boundaries(self):
        self.assertEqual(self.matches("x squared plus", "y squared.", gap=MAX_GAP_MS + 1), ())
        self.assertEqual(self.matches("x squared plus", "y squared.", duration=MAX_JOIN_DURATION_MS // 2), ())
        self.assertEqual(self.matches("x squared", "plus", "y squared", "equals z squared"), ())
        self.assertEqual(self.matches("x squared.", "plus y squared."), ())
        self.assertEqual(self.matches("x to the power of", "n plus one."), ())
        self.assertEqual(len(self.matches("x squared plus", "y squared.", gap=MAX_GAP_MS)), 1)

    def test_empty_and_invalid_windows(self):
        self.assertEqual(self.matches(), ())
        with self.assertRaises(ValueError):
            recognize_window([])
        with self.assertRaises(ValueError):
            self.matches("x\x00")


if __name__ == "__main__":
    unittest.main()
