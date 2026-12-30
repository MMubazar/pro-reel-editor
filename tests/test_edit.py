"""python -m unittest discover -s tests   (no video or models needed)"""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import numpy as np
import audio, edit, graphics as G

W = lambda *a: [{"w": w, "s": s, "e": e} for w, s, e in a]

class Timeline(unittest.TestCase):
    words = W(("so", 1, 1.3), ("umm", 1.4, 1.8), ("Meta", 2, 2.3), ("Ads", 2.3, 2.6), ("wrong", 5, 5.5), ("right", 6, 6.5))
    def test_cuts_are_whole_ordered_frames(self):
        k = edit.keep_frames(self.words, 10, {"cuts": [{"start": 4.9, "end": 5.7}]})
        self.assertTrue(all(isinstance(x, int) for r in k for x in r)); self.assertEqual(k, sorted(k))
        self.assertFalse(any(a < 5.2 * 30 < b or a < 1.6 * 30 < b for a, b in k))
    def test_no_cutting(self):
        self.assertEqual(edit.keep_frames(self.words, 10, {"cut_silence": False, "cut_fillers": False}), [(0, 300)])
    def test_remap(self):
        k = [(30, 60), (90, 120)]
        self.assertEqual([round(edit.remap(t, k), 3) for t in (0, 1.5, 2.5, 3.5, 9)], [0, 0.5, 1, 1.5, 2])
    def test_resolve_drops_removed_words(self):
        p = {"cuts": [{"start": 4.9, "end": 5.7}], "keywords": ["Meta Ads"]}
        _, w, *_ = edit.resolve(p, self.words, edit.keep_frames(self.words, 10, p))
        self.assertEqual([x["w"] for x in w], ["so", "Meta", "Ads", "right"]); self.assertEqual([x["w"] for x in w if x.get("key")], ["Meta", "Ads"])
    def test_items_follow_speech(self):
        w = W(("captions", 2, 2.4), ("aur", 2.5, 2.6), ("musik", 4, 4.4))
        a = edit.align_items([{"text": "Captions"}, {"text": "Free music"}, {"text": "Zzz", "at": 5}], w, 0, 7, [(0, 300)], 0.4)
        self.assertAlmostEqual(a[0], 2); self.assertTrue(2 < a[1] < 5); self.assertAlmostEqual(a[2], 5)
    def test_bad_plan_is_rejected(self):
        for s in ({"type": "nope", "start": 1, "end": 3}, {"type": "stat", "start": 1, "end": 3}, {"type": "card", "start": 8, "end": 30}):
            with self.assertRaises(SystemExit): edit.validate({"scenes": [s]}, self.words, 10)

class Faces(unittest.TestCase):
    def test_ignores_false_face(self):
        real, helmet = [.42, .1, .52, .3, .93], [.7, .1, .9, .4, .75]
        got = edit.follow({k: [real] + ([helmet] if k % 5 == 0 else []) if k % 7 else [helmet] for k in range(60)})
        self.assertTrue(all(f == real for f in got.values()))

class Drawing(unittest.TestCase):
    def test_count_up(self):
        self.assertEqual(G.count_up("10,000+", 0.5), "5,000+"); self.assertEqual(G.count_up("2.5x", 1), "2.5x"); self.assertEqual(G.count_up("free", 0.2), "free")
    def test_card_avoids_face(self):
        for face in ([300, 250, 800, 800], [300, 900, 700, 1350]):
            y, h = G.card_box({"items": ["a", "b"]}, face); self.assertTrue(y + h <= face[1] or y >= face[3])

class Sound(unittest.TestCase):
    def test_pauses(self):
        g = np.random.default_rng(0); x = g.standard_normal(4 * audio.SR) * 0.1; x[audio.SR:2 * audio.SR] *= 0.01
        (a, b), = audio.quiet_spans(x); self.assertAlmostEqual(a, 1.14, 1); self.assertAlmostEqual(b, 1.86, 1)

if __name__ == "__main__": unittest.main()
