"""Paper-integrity spike: true copies in, unrelated panels and valid stats out."""

from __future__ import annotations

from contextlib import redirect_stdout
from decimal import Decimal, ROUND_HALF_UP
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from benchmarks.paper_integrity_checker.citation_blast import CitationGraph, Witness  # noqa: E402
from benchmarks.paper_integrity_checker.dossier import build_dossier, homeostat  # noqa: E402
from benchmarks.paper_integrity_checker.image_forensics import (  # noqa: E402
    DIHEDRAL_NAMES,
    affine_pixels,
    block_panel,
    crop_pixels,
    noise_panel,
    read_pnm,
    recolor_pixels,
    scan_images,
    transform_pixels,
    write_pnm,
)
from benchmarks.paper_integrity_checker.stat_checks import (  # noqa: E402
    check_grim,
    check_grimmer,
    check_statcheck,
    chi2_sf,
    student_t_sf,
)


def _homeostat_file():
    path = REPO / "bin" / "homeostat.py"
    name = "homeostat_parity_under_test"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _round_half_up(value: float, decimals: int) -> Decimal:
    quantum = Decimal(1).scaleb(-decimals)
    return Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)


class DihedralTests(unittest.TestCase):
    def test_eight_symmetries_are_distinct_and_invert(self):
        panel = [
            [1, 2, 3],
            [4, 5, 6],
        ]
        seen = []
        for name in DIHEDRAL_NAMES:
            seen.append(tuple(tuple(row) for row in transform_pixels(panel, name)))
        self.assertEqual(len(set(seen)), 8)
        self.assertEqual(transform_pixels(transform_pixels(panel, "rot90"), "rot270"), panel)
        self.assertEqual(transform_pixels(transform_pixels(panel, "rot90"), "rot90"), transform_pixels(panel, "rot180"))
        self.assertEqual(transform_pixels(transform_pixels(panel, "flip_h"), "flip_h"), panel)
        self.assertEqual(transform_pixels(transform_pixels(panel, "flip_v"), "flip_v"), panel)
        self.assertEqual(
            transform_pixels(transform_pixels(panel, "flip_h"), "rot180"),
            transform_pixels(panel, "flip_v"),
        )


class ImageForensicsTests(unittest.TestCase):
    def _pair(self, left, right):
        hits = scan_images([("left", left), ("right", right)])
        self.assertEqual(len(hits), 1, [hit.transform for hit in hits])
        return hits[0]

    def test_true_positives_rotation_mirror_recolor_and_crop(self):
        base = block_panel(3, 64, 64, cells=8)

        rotated = self._pair(base, transform_pixels(base, "rot90"))
        self.assertEqual(rotated.dihedral, "rot90")
        self.assertEqual(rotated.rotation, "rot90")
        self.assertFalse(rotated.flip_h)
        self.assertFalse(rotated.recolor)
        self.assertIsNone(rotated.crop)
        self.assertGreaterEqual(rotated.similarity, 0.999)
        self.assertGreaterEqual(rotated.confidence, 0.8)
        self.assertLessEqual(rotated.hash_distance, 2)

        half = self._pair(base, transform_pixels(base, "rot180"))
        self.assertEqual(half.dihedral, "rot180")
        self.assertFalse(half.recolor)

        mirrored = self._pair(base, transform_pixels(base, "flip_h"))
        self.assertEqual(mirrored.dihedral, "flip_h")
        self.assertTrue(mirrored.flip_h)
        self.assertIn("flip_h", mirrored.transform)

        vertical = self._pair(base, transform_pixels(base, "flip_v"))
        self.assertEqual(vertical.dihedral, "flip_v")
        self.assertIn("flip_v", vertical.transform)

        recolored = recolor_pixels(
            affine_pixels(transform_pixels(base, "rot90"), 1.25, -9.0),
            (1.4, 0.45, 1.8),
            (5.0, -2.0, 8.0),
        )
        painted = self._pair(base, recolored)
        self.assertEqual(painted.dihedral, "rot90")
        self.assertTrue(painted.recolor)
        self.assertIn("recolor", painted.transform)
        self.assertGreaterEqual(painted.similarity, 0.999)
        self.assertGreaterEqual(painted.gradient_similarity, 0.999)

        cropped_src = crop_pixels(base, 12, 10, 40, 36)
        cropped = self._pair(base, cropped_src)
        self.assertEqual(cropped.crop, (12, 10))
        self.assertIn("crop(12,10)", cropped.transform)
        self.assertGreaterEqual(cropped.similarity, 0.999)

        turned = transform_pixels(crop_pixels(base, 8, 16, 32, 32), "rot270")
        turned_hit = self._pair(base, turned)
        self.assertEqual(turned_hit.crop, (8, 16))
        self.assertIn(turned_hit.dihedral, {"rot90", "rot270"})
        self.assertIn("crop(8,16)", turned_hit.transform)

    def test_negative_controls_have_zero_false_positives(self):
        panels = [(f"block-{seed}", block_panel(seed, 48, 48, cells=8)) for seed in (1, 2, 4, 5, 6)]
        panels.extend((f"noise-{seed}", noise_panel(seed, 48, 48)) for seed in (20, 21, 22))
        hits = scan_images(panels)
        pair_count = len(panels) * (len(panels) - 1) // 2
        false_alarms = len(hits)
        false_alarm_rate = false_alarms / pair_count
        self.assertEqual(false_alarms, 0)
        self.assertEqual(false_alarm_rate, 0.0)
        self.assertGreater(pair_count, 0)

    def test_no_self_match(self):
        panel = block_panel(9, 32, 32, cells=8)
        self.assertEqual(scan_images([("only", panel)]), [])

    def test_pnm_roundtrip(self):
        gray = [
            [0, 10, 20],
            [30, 40, 255],
        ]
        color = [
            [(1, 2, 3), (4, 5, 6)],
            [(7, 8, 9), (10, 11, 12)],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_pnm(root / "gray.pgm", gray)
            write_pnm(root / "color.ppm", color)
            self.assertEqual(read_pnm(root / "gray.pgm"), gray)
            self.assertEqual(read_pnm(root / "color.ppm"), color)
            ascii_pgm = "P2\n# comment\n2 2\n255\n1 2\n3 4\n"
            ascii_path = root / "ascii.pgm"
            ascii_path.write_text(ascii_pgm, encoding="ascii")
            self.assertEqual(read_pnm(ascii_path), [[1, 2], [3, 4]])


class StatCheckTests(unittest.TestCase):
    def test_distribution_anchors(self):
        # Two-sided normal limit of Student t, and the chi-square square of that critical value.
        normal = student_t_sf(1.959963984540054, 1_000_000)
        self.assertAlmostEqual(normal, 0.05, places=3)
        self.assertAlmostEqual(student_t_sf(0.0, 12), 1.0, places=12)
        self.assertAlmostEqual(chi2_sf(1.959963984540054**2, 1), 0.05, places=3)
        self.assertAlmostEqual(chi2_sf(0.0, 4), 1.0, places=12)

    def test_grim_impossible_mean_and_valid_rounded_means(self):
        impossible = check_grim(5.12, 12)
        self.assertFalse(impossible.consistent)
        self.assertEqual(impossible.candidate_sums, ())
        self.assertTrue(check_grim(5.08, 12).consistent)  # 61 / 12
        self.assertTrue(check_grim(5.17, 12).consistent)  # 62 / 12
        self.assertTrue(check_grim(5.00, 12).consistent)  # 60 / 12
        false_positives = 0
        checked = 0
        for total in range(0, 81):
            exact = Decimal(total) / Decimal(10)
            reported = exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            result = check_grim(format(reported, "f"), 10, decimals=2)
            checked += 1
            if not result.consistent:
                false_positives += 1
        self.assertEqual(false_positives, 0)
        self.assertEqual(checked, 81)
        self.assertTrue(check_grim(-1.50, 2).consistent)

    def test_grimmer_impossible_sd_and_valid_integer_samples(self):
        bad = check_grimmer(0.60, 2.50, 10)
        self.assertFalse(bad.consistent)
        good = check_grimmer(0.53, 2.50, 10)
        self.assertTrue(good.consistent)
        self.assertEqual(good.divisor, 9)
        population = check_grimmer(0.50, 2.50, 10)
        self.assertTrue(population.consistent)
        self.assertEqual(population.divisor, 10)

        samples = [
            [1, 1, 1, 1],
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
            [0, 0, 0, 4],
            [2, 2, 2, 2, 2, 2, 3, 3],
            [5, 5, 6, 6, 7],
        ]
        false_positives = 0
        for values in samples:
            n = len(values)
            total = sum(values)
            mean = Decimal(total) / Decimal(n)
            mean_r = mean.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            ss = sum((Decimal(value) - mean) ** 2 for value in values)
            sample_sd = (ss / Decimal(n - 1)).sqrt()
            pop_sd = (ss / Decimal(n)).sqrt()
            for sd in (sample_sd, pop_sd):
                sd_r = sd.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                result = check_grimmer(format(sd_r, "f"), format(mean_r, "f"), n)
                if not result.consistent:
                    false_positives += 1
        self.assertEqual(false_positives, 0)
        self.assertFalse(check_grimmer(0.10, 5.12, 12).consistent)

    def test_statcheck_consistency_and_decision_reversal(self):
        reversal = check_statcheck("t", 0.2, 40, None, 0.05, "<")
        self.assertFalse(reversal.consistent)
        self.assertTrue(reversal.decision_reversal)
        self.assertGreaterEqual(reversal.recomputed_p, 0.05)
        self.assertTrue(reversal.gross_error)

        quiet = check_statcheck("t", 0.0, 18, None, 1.0, "=")
        self.assertTrue(quiet.consistent)
        self.assertFalse(quiet.decision_reversal)
        self.assertFalse(quiet.exact_significant)

        strong = check_statcheck("t", 4.0, 20, None, 0.05, "<")
        self.assertTrue(strong.consistent)
        self.assertFalse(strong.decision_reversal)
        self.assertLess(strong.recomputed_p, 0.05)

        false_positives = 0
        checked = 0
        specs = [
            ("t", 1.2, 25, None),
            ("t", 2.4, 30, None),
            ("t", 0.4, 12, None),
            ("f", 3.5, 2, 40),
            ("f", 1.1, 3, 20),
            ("chi2", 6.0, 3, None),
            ("chi2", 1.0, 5, None),
            ("r", 0.35, 28, None),
            ("r", -0.2, 22, None),
        ]
        for kind, stat, d1, d2 in specs:
            probe = check_statcheck(kind, stat, d1, d2, 0.5, "=")
            reported = _round_half_up(probe.recomputed_p, 3)
            result = check_statcheck(kind, stat, d1, d2, format(reported, "f"), "=")
            checked += 1
            if not result.consistent or result.decision_reversal or result.gross_error:
                false_positives += 1
        self.assertEqual(false_positives, 0)
        self.assertEqual(checked, len(specs))

        mismatched = check_statcheck("f", 8.0, 2, 30, 0.80, "=")
        self.assertFalse(mismatched.consistent)
        self.assertTrue(mismatched.decision_reversal)
        self.assertTrue(mismatched.gross_error)
        self.assertLess(mismatched.recomputed_p, 0.05)


class CitationAndDossierTests(unittest.TestCase):
    def _graph(self):
        edges = [
            ("B", "A"),
            ("B", "A"),  # duplicate edge must not double a witness
            ("C", "B"),
            ("D", "A"),
            ("E", "C"),
            ("F", "D"),
            ("F", "B"),
        ]
        return CitationGraph(edges)

    def test_hop_counts_and_deduped_witnesses(self):
        radius = self._graph().blast_radius({"A": ["image_reuse"]})
        self.assertEqual(radius.hop_counts[1], 2)
        self.assertEqual(radius.hop_counts[2], 2)
        self.assertEqual(radius.papers_by_hop[1], ("B", "D"))
        self.assertEqual(radius.papers_by_hop[2], ("C", "F"))
        self.assertNotIn("E", radius.papers_by_hop[1] + radius.papers_by_hop[2])
        self.assertNotIn("A", [paper for papers in radius.papers_by_hop.values() for paper in papers])

        paths = {witness.hop_path for witness in radius.witnesses}
        self.assertEqual(
            paths,
            {
                ("A", "B"),
                ("A", "D"),
                ("A", "B", "C"),
                ("A", "B", "F"),
                ("A", "D", "F"),
            },
        )
        self.assertEqual(len(radius.witnesses), len(set(radius.witnesses)))
        self.assertEqual(len(radius.witnesses_by_paper["F"]), 2)
        terms = set(radius.polynomial.split(" + "))
        self.assertEqual(terms, {witness.monomial() for witness in radius.witnesses})
        self.assertIn("image_reuse*A*path(A>B)", terms)
        self.assertIn("image_reuse*A*path(A>B>F)", terms)

        doubled = self._graph().blast_radius({"A": ["image_reuse", "grim"]})
        kinds = {(witness.finding_type, witness.hop_path) for witness in doubled.witnesses}
        self.assertIn(("grim", ("A", "B")), kinds)
        self.assertIn(("image_reuse", ("A", "B")), kinds)
        self.assertEqual(len(doubled.witnesses), len(set(doubled.witnesses)))
        self.assertEqual(len(doubled.witnesses), 2 * len(radius.witnesses))

    def test_fail_closed_gate_and_held_dossier(self):
        direct = _homeostat_file().ConformalRiskGate.calibrate([], 0.1, 1.0)
        self.assertTrue(direct.always_escalates())
        self.assertEqual(direct.n, 0)
        self.assertEqual(direct.decide(0.99), "EscalateToHeld")

        finding = {
            "paper_id": "A",
            "finding_type": "grim",
            "confidence": 0.99,
            "detail": {"mean": "5.12", "n": 12, "consistent": False},
        }
        edges = [("B", "A"), ("C", "B"), ("D", "A")]
        dossier = build_dossier(findings=[finding], edges=edges, calibration=[])
        self.assertEqual(dossier["outcome"], "Outcome::Held")
        self.assertFalse(dossier["auto_accusation"])
        self.assertEqual(dossier["compute_units"], "0.00")
        self.assertFalse(dossier["gpu"])
        self.assertEqual(dossier["gate"]["n"], 0)
        self.assertTrue(dossier["gate"]["fail_closed"])
        self.assertTrue(dossier["gate"]["always_escalates"])
        self.assertIsNone(dossier["gate"]["threshold"])
        self.assertEqual(dossier["gate"]["decision"], "EscalateToHeld")
        self.assertEqual(dossier["citation"]["hop_counts"]["1"], 2)
        self.assertEqual(dossier["citation"]["hop_counts"]["2"], 1)
        encoded = json.dumps(dossier)
        parsed = json.loads(encoded)
        self.assertEqual(parsed["outcome"], "Outcome::Held")
        self.assertIn("not accusations of fraud", parsed["disclaimer"])

        loaded = homeostat()
        samples = [(0.2, 0.0), (0.5, 1.0), (0.9, 0.0), (0.4, 0.0), (0.8, 0.0)]
        reference = loaded.ConformalRiskGate.calibrate(samples, 0.25, 1.0)
        calibrated = build_dossier(
            findings=[finding],
            edges=edges,
            calibration=samples,
            alpha=0.25,
            max_loss=1.0,
        )
        self.assertEqual(calibrated["gate"]["threshold"], reference.stats()["threshold"])
        self.assertEqual(calibrated["gate"]["n"], reference.n)
        self.assertEqual(calibrated["outcome"], "Outcome::Held")
        self.assertFalse(calibrated["auto_accusation"])

        clear = build_dossier(findings=[], edges=[], calibration=[(0.99, 0.0)] * 20, alpha=0.2)
        self.assertEqual(clear["outcome"], "Outcome::Clear")
        self.assertFalse(clear["gate"]["always_escalates"])

    def test_witness_identity(self):
        one = Witness("A", "grim", ("A", "B"))
        two = Witness("A", "grim", ("A", "B"))
        self.assertEqual(one, two)
        self.assertEqual(len({one, two}), 1)


class EndToEndTests(unittest.TestCase):
    def test_cli_analyze_bundle_is_held_and_free(self):
        from benchmarks.paper_integrity_checker.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dossier.json"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = main(["analyze-bundle", "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertIn("Outcome::Held", stdout.getvalue())
            dossier = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(dossier["outcome"], "Outcome::Held")
        self.assertEqual(dossier["compute_units"], "0.00")
        self.assertFalse(dossier["gpu"])
        self.assertTrue(dossier["gate"]["fail_closed"])
        kinds = {item["finding_type"] for item in dossier["findings"]}
        self.assertIn("image_reuse", kinds)
        self.assertIn("grim", kinds)
        self.assertGreater(dossier["citation"]["hop_counts"]["1"], 0)
        for item in dossier["findings"]:
            if item["finding_type"] != "image_reuse":
                continue
            self.assertNotIn("P5", (item["detail"]["left_id"], item["detail"]["right_id"]))


if __name__ == "__main__":
    unittest.main()
