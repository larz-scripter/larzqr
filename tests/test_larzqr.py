"""larzqr test suite - pure stdlib unittest, zero dependencies.

Verification anchors: GF(256) products against hand-computed values, format
information against the two published constants from the QR spec (M/mask0 and
L/mask0), the structural invariants every valid QR must satisfy (size, finder
patterns, timing patterns, quiet-zone-free module grid), and round-trip through
version selection.
"""

import unittest

from larzqr import QR, QRError, format_info, version_info
from larzqr.qr import _gf_mul, _rs_generator, _rs_encode, _EXP, _LOG


class TestGF(unittest.TestCase):
    def test_identity(self):
        for a in range(1, 256):
            self.assertEqual(_gf_mul(a, 1), a)

    def test_zero(self):
        self.assertEqual(_gf_mul(0, 5), 0)
        self.assertEqual(_gf_mul(5, 0), 0)

    def test_known_products(self):
        self.assertEqual(_gf_mul(2, 2), 4)
        self.assertEqual(_gf_mul(2, 4), 8)
        # 2*128 = 256 -> reduce by 0x11d -> 0x1d
        self.assertEqual(_gf_mul(2, 128), 0x1D)

    def test_commutative(self):
        self.assertEqual(_gf_mul(7, 23), _gf_mul(23, 7))

    def test_exp_log_inverse(self):
        for i in range(1, 256):
            self.assertEqual(_EXP[_LOG[i]], i)


class TestReedSolomon(unittest.TestCase):
    def test_generator_degree(self):
        # a degree-n generator polynomial has n+1 coefficients
        self.assertEqual(len(_rs_generator(7)), 8)
        self.assertEqual(len(_rs_generator(10)), 11)

    def test_generator_is_monic(self):
        self.assertEqual(_rs_generator(10)[0], 1)

    def test_encode_length(self):
        ec = _rs_encode([1, 2, 3, 4], 7)
        self.assertEqual(len(ec), 7)

    def test_encode_known_vector(self):
        # QR v1-M "HELLO WORLD" alphanumeric data codewords -> known ECC.
        # data codewords (from the Thonky worked example):
        data = [32, 91, 11, 120, 209, 114, 220, 77, 67,
                64, 236, 17, 236, 17, 236, 17]
        ec = _rs_encode(data, 10)
        self.assertEqual(ec, [196, 35, 39, 119, 235, 215, 231, 226, 93, 23])


class TestFormatInfo(unittest.TestCase):
    def test_published_constants(self):
        # from the QR standard's format-information table
        self.assertEqual(format_info("M", 0), 0b101010000010010)
        self.assertEqual(format_info("L", 0), 0b111011111000100)

    def test_all_15_bit(self):
        for level in ("L", "M", "Q", "H"):
            for mask in range(8):
                self.assertTrue(0 <= format_info(level, mask) < (1 << 15))


class TestVersionInfo(unittest.TestCase):
    def test_v7_constant(self):
        # published version-information string for version 7
        self.assertEqual(version_info(7), 0b000111110010010100)

    def test_18_bit(self):
        self.assertTrue(0 <= version_info(10) < (1 << 18))


class TestQR(unittest.TestCase):
    def test_size_matches_version(self):
        qr = QR("hi")
        self.assertEqual(qr.version, 1)
        self.assertEqual(qr.size, 21)
        self.assertEqual(len(qr.matrix), 21)
        self.assertEqual(len(qr.matrix[0]), 21)

    def test_finder_patterns(self):
        qr = QR("hi")
        m = qr.matrix
        n = qr.size
        for (r0, c0) in ((0, 0), (0, n - 7), (n - 7, 0)):
            # outer ring dark, inner 3x3 dark, ring of light between
            self.assertEqual(m[r0][c0], 1)
            self.assertEqual(m[r0 + 1][c0 + 1], 0)
            self.assertEqual(m[r0 + 3][c0 + 3], 1)

    def test_timing_pattern(self):
        qr = QR("hi")
        m = qr.matrix
        for i in range(8, qr.size - 8):
            self.assertEqual(m[6][i], 1 if i % 2 == 0 else 0)
            self.assertEqual(m[i][6], 1 if i % 2 == 0 else 0)

    def test_dark_module(self):
        qr = QR("hi")
        self.assertEqual(qr.matrix[qr.size - 8][8], 1)

    def test_all_modules_binary(self):
        qr = QR("https://example.com/some/path")
        for row in qr.matrix:
            for cell in row:
                self.assertIn(cell, (0, 1))

    def test_version_grows_with_data(self):
        small = QR("hi").version
        big = QR("x" * 200, error_correction="L").version
        self.assertGreater(big, small)

    def test_higher_ec_needs_bigger_version(self):
        # same data needs a larger version at a stronger EC level
        payload = "y" * 30
        self.assertLessEqual(QR(payload, "L").version, QR(payload, "H").version)

    def test_alignment_pattern_v2(self):
        qr = QR("x" * 20)  # forces version >= 2
        self.assertGreaterEqual(qr.version, 2)
        # center alignment module (dark) at (18,18) on version 2 grids
        pos = 18 if qr.version == 2 else None
        if pos:
            self.assertEqual(qr.matrix[pos][pos], 1)

    def test_too_long_raises(self):
        self.assertRaises(QRError, QR, "z" * 5000)

    def test_bad_level(self):
        self.assertRaises(QRError, QR, "hi", "Z")

    def test_deterministic(self):
        self.assertEqual(QR("hello").matrix, QR("hello").matrix)

    def test_mask_selected(self):
        qr = QR("hello world")
        self.assertIn(qr.mask, range(8))


class TestOutput(unittest.TestCase):
    def test_to_text_scannable_shape(self):
        qr = QR("hi")
        text = qr.to_text(quiet=2)
        lines = text.split("\n")
        # size + 2*quiet rows, each 2 chars per module wide
        self.assertEqual(len(lines), qr.size + 4)
        self.assertEqual(len(lines[0]), (qr.size + 4) * 2)

    def test_to_svg(self):
        qr = QR("hi")
        svg = qr.to_svg()
        self.assertIn("<svg", svg)
        self.assertIn("<rect", svg)
        self.assertIn("</svg>", svg)

    def test_to_svg_file(self):
        import tempfile, os
        qr = QR("hi")
        path = os.path.join(tempfile.mkdtemp(), "q.svg")
        qr.to_svg(path)
        with open(path) as f:
            self.assertIn("<svg", f.read())

    def test_unicode_payload(self):
        qr = QR("héllo ☃")  # non-ASCII utf-8
        self.assertTrue(qr.matrix)


if __name__ == "__main__":
    unittest.main()
