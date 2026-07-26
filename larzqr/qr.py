"""QR code generation from scratch - byte mode, Reed-Solomon ECC, masking.

Encode text (URLs, TOTP provisioning URIs, Wi-Fi configs) into a real, scannable
QR code, with no dependency. It implements the actual standard: Reed-Solomon error
correction over GF(256), the finder/timing/alignment patterns, all eight data
masks with penalty-based selection, and BCH-coded format/version information -
covering versions 1 through 10 (up to ~270 bytes at level L).

    from larzqr import QR

    qr = QR("https://example.com")
    print(qr.to_text())          # scannable in a terminal
    qr.to_svg("out.svg")         # or an SVG file
    qr.matrix                    # the raw 0/1 module grid
"""


class QRError(Exception):
    """Data too long for the supported versions, or a bad parameter."""


# -- GF(256) arithmetic (primitive polynomial 0x11d) -----------------------

_EXP = [0] * 512
_LOG = [0] * 256


def _init_gf():
    x = 1
    for i in range(255):
        _EXP[i] = x
        _LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _EXP[i] = _EXP[i - 255]


_init_gf()


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree):
    poly = [1]
    for i in range(degree):
        # multiply poly by (x - alpha^i); poly[0] is the highest-degree term
        new = [0] * (len(poly) + 1)
        for j in range(len(poly)):
            new[j] ^= poly[j]                    # * x  (raise every degree)
            new[j + 1] ^= _gf_mul(poly[j], _EXP[i])
        poly = new
    return poly


def _rs_encode(data, ec_count):
    gen = _rs_generator(ec_count)
    res = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j in range(len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data):]


# -- error-correction block table (versions 1-10) --------------------------
# (ec_per_block, [(num_blocks, data_per_block), ...])
_EC_TABLE = {
    (1, "L"): (7, [(1, 19)]), (1, "M"): (10, [(1, 16)]),
    (1, "Q"): (13, [(1, 13)]), (1, "H"): (17, [(1, 9)]),
    (2, "L"): (10, [(1, 34)]), (2, "M"): (16, [(1, 28)]),
    (2, "Q"): (22, [(1, 22)]), (2, "H"): (28, [(1, 16)]),
    (3, "L"): (15, [(1, 55)]), (3, "M"): (26, [(1, 44)]),
    (3, "Q"): (18, [(2, 17)]), (3, "H"): (22, [(2, 13)]),
    (4, "L"): (20, [(1, 80)]), (4, "M"): (18, [(2, 32)]),
    (4, "Q"): (26, [(2, 24)]), (4, "H"): (16, [(4, 9)]),
    (5, "L"): (26, [(1, 108)]), (5, "M"): (24, [(2, 43)]),
    (5, "Q"): (18, [(2, 15), (2, 16)]), (5, "H"): (22, [(2, 11), (2, 12)]),
    (6, "L"): (18, [(2, 68)]), (6, "M"): (16, [(4, 27)]),
    (6, "Q"): (24, [(4, 19)]), (6, "H"): (28, [(4, 15)]),
    (7, "L"): (20, [(2, 78)]), (7, "M"): (18, [(4, 31)]),
    (7, "Q"): (18, [(2, 14), (4, 15)]), (7, "H"): (26, [(4, 13), (1, 14)]),
    (8, "L"): (24, [(2, 97)]), (8, "M"): (22, [(2, 38), (2, 39)]),
    (8, "Q"): (22, [(4, 18), (2, 19)]), (8, "H"): (26, [(4, 14), (2, 15)]),
    (9, "L"): (30, [(2, 116)]), (9, "M"): (22, [(3, 36), (2, 37)]),
    (9, "Q"): (20, [(4, 16), (4, 17)]), (9, "H"): (24, [(4, 12), (4, 13)]),
    (10, "L"): (18, [(2, 68), (2, 69)]), (10, "M"): (26, [(4, 43), (1, 44)]),
    (10, "Q"): (24, [(6, 19), (2, 20)]), (10, "H"): (28, [(6, 15), (2, 16)]),
}
_ALIGNMENT = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
              7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
_REMAINDER = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7, 7: 0, 8: 0, 9: 0, 10: 0}
_EC_ORDER = {"L": 0b01, "M": 0b00, "Q": 0b11, "H": 0b10}


def _data_capacity(version, level):
    ec_per, groups = _EC_TABLE[(version, level)]
    return sum(count * data for count, data in groups)


def format_info(level, mask):
    """15-bit BCH-coded format information for an EC level and mask (int)."""
    data = (_EC_ORDER[level] << 3) | mask
    value = data << 10
    g = 0b10100110111
    for i in range(4, -1, -1):
        if value & (1 << (i + 10)):
            value ^= g << i
    return ((data << 10) | value) ^ 0b101010000010010


def version_info(version):
    value = version << 12
    g = 0b1111100100101
    for i in range(5, -1, -1):
        if value & (1 << (i + 12)):
            value ^= g << i
    return (version << 12) | value


# -- encoding --------------------------------------------------------------

def _choose_version(data, level):
    for v in range(1, 11):
        cap = _data_capacity(v, level)
        count_bits = 8 if v < 10 else 16
        needed = (4 + count_bits + len(data) * 8 + 7) // 8
        if needed <= cap:
            return v
    raise QRError("data too long for QR versions 1-10 at level %s" % level)


def _build_codewords(data, version, level):
    count_bits = 8 if version < 10 else 16
    bits = []

    def add(value, n):
        for i in range(n - 1, -1, -1):
            bits.append((value >> i) & 1)

    add(0b0100, 4)                       # byte mode
    add(len(data), count_bits)
    for byte in data:
        add(byte, 8)
    capacity = _data_capacity(version, level)
    # terminator
    for _ in range(min(4, capacity * 8 - len(bits))):
        bits.append(0)
    while len(bits) % 8:
        bits.append(0)
    codewords = [int("".join(str(b) for b in bits[i:i + 8]), 2)
                 for i in range(0, len(bits), 8)]
    pad = [0xEC, 0x11]
    i = 0
    while len(codewords) < capacity:
        codewords.append(pad[i % 2])
        i += 1
    return codewords


def _interleave(codewords, version, level):
    ec_per, groups = _EC_TABLE[(version, level)]
    blocks = []
    ec_blocks = []
    pos = 0
    for count, data_len in groups:
        for _ in range(count):
            block = codewords[pos:pos + data_len]
            pos += data_len
            blocks.append(block)
            ec_blocks.append(_rs_encode(block, ec_per))
    result = []
    maxlen = max(len(b) for b in blocks)
    for i in range(maxlen):
        for b in blocks:
            if i < len(b):
                result.append(b[i])
    for i in range(ec_per):
        for eb in ec_blocks:
            result.append(eb[i])
    return result


# -- matrix construction ---------------------------------------------------

def _new_matrix(size):
    return [[None] * size for _ in range(size)], [[False] * size for _ in range(size)]


def _place_finder(m, fn, r, c):
    for dr in range(-1, 8):
        for dc in range(-1, 8):
            rr, cc = r + dr, c + dc
            if 0 <= rr < len(m) and 0 <= cc < len(m):
                inside = (0 <= dr <= 6 and 0 <= dc <= 6)
                if inside:
                    val = 1 if (dr in (0, 6) or dc in (0, 6)
                                or (2 <= dr <= 4 and 2 <= dc <= 4)) else 0
                else:
                    val = 0                      # separator
                m[rr][cc] = val
                fn[rr][cc] = True


def _place_alignment(m, fn, version):
    coords = _ALIGNMENT[version]
    for r in coords:
        for c in coords:
            # skip if overlapping a finder
            if (r < 8 and c < 8) or (r < 8 and c > len(m) - 9) \
                    or (r > len(m) - 9 and c < 8):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (abs(dr) == 2 or abs(dc) == 2
                                or (dr == 0 and dc == 0)) else 0
                    m[r + dr][c + dc] = val
                    fn[r + dr][c + dc] = True


def _place_timing(m, fn):
    size = len(m)
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if m[6][i] is None:
            m[6][i] = val
            fn[6][i] = True
        if m[i][6] is None:
            m[i][6] = val
            fn[i][6] = True


def _reserve_format(m, fn):
    size = len(m)
    for i in range(9):
        for (r, c) in ((8, i), (i, 8)):
            if m[r][c] is None:
                fn[r][c] = True
    for i in range(8):
        fn[8][size - 1 - i] = True
        fn[size - 1 - i][8] = True
    m[size - 8][8] = 1                    # dark module
    fn[size - 8][8] = True


def _reserve_version(fn, version):
    if version < 7:
        return
    size = len(fn)
    for i in range(6):
        for j in range(3):
            fn[size - 11 + j][i] = True
            fn[i][size - 11 + j] = True


def _place_data(m, fn, bits):
    size = len(m)
    idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        for i in range(size):
            row = (size - 1 - i) if upward else i
            for c in (col, col - 1):
                if m[row][c] is None and not fn[row][c]:
                    m[row][c] = bits[idx] if idx < len(bits) else 0
                    idx += 1
        upward = not upward
        col -= 2


_MASKS = [
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
]


def _apply_mask(m, fn, mask):
    size = len(m)
    out = [row[:] for row in m]
    fn_mask = _MASKS[mask]
    for r in range(size):
        for c in range(size):
            if not fn[r][c] and fn_mask(r, c):
                out[r][c] ^= 1
    return out


def _penalty(m):
    size = len(m)
    score = 0
    # rule 1: runs of 5+ same-color in rows/cols
    for line in list(m) + [list(col) for col in zip(*m)]:
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # rule 2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            if m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1]:
                score += 3
    # rule 3: finder-like patterns 10111010000 / reverse
    patterns = ([1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0], [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1])
    for line in list(m) + [list(col) for col in zip(*m)]:
        for i in range(size - 10):
            window = line[i:i + 11]
            if window in patterns:
                score += 40
    # rule 4: dark proportion
    dark = sum(sum(row) for row in m)
    ratio = dark * 100 // (size * size)
    score += min(abs(ratio - 50) // 5 * 10, abs(ratio - 45) // 5 * 10 + 10) \
        if False else (abs(ratio - 50) + 4) // 5 * 10
    return score


def _place_format(m, level, mask):
    size = len(m)
    bits = format_info(level, mask)
    coords1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
               (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    coords2 = [(size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
               (size - 5, 8), (size - 6, 8), (size - 7, 8),
               (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
               (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1)]
    for i in range(15):
        bit = (bits >> (14 - i)) & 1
        m[coords1[i][0]][coords1[i][1]] = bit
        m[coords2[i][0]][coords2[i][1]] = bit


def _place_version(m, version):
    if version < 7:
        return
    size = len(m)
    bits = version_info(version)
    for i in range(18):
        bit = (bits >> i) & 1
        r, c = i // 3, i % 3
        m[size - 11 + c][r] = bit
        m[r][size - 11 + c] = bit


class QR(object):
    """A QR code for the given data."""

    def __init__(self, data, error_correction="M"):
        if error_correction not in ("L", "M", "Q", "H"):
            raise QRError("error_correction must be L, M, Q, or H")
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.data = data
        self.level = error_correction
        self.version = _choose_version(data, error_correction)
        self.size = 17 + 4 * self.version
        self.matrix = self._build()

    def _build(self):
        codewords = _build_codewords(self.data, self.version, self.level)
        interleaved = _interleave(codewords, self.version, self.level)
        bits = []
        for cw in interleaved:
            for i in range(7, -1, -1):
                bits.append((cw >> i) & 1)
        bits += [0] * _REMAINDER[self.version]

        m, fn = _new_matrix(self.size)
        _place_finder(m, fn, 0, 0)
        _place_finder(m, fn, 0, self.size - 7)
        _place_finder(m, fn, self.size - 7, 0)
        _place_timing(m, fn)
        _place_alignment(m, fn, self.version)
        _reserve_format(m, fn)
        _reserve_version(fn, self.version)
        _place_data(m, fn, bits)

        best = None
        best_matrix = None
        for mask in range(8):
            masked = _apply_mask(m, fn, mask)
            _place_format(masked, self.level, mask)
            _place_version(masked, self.version)
            p = _penalty(masked)
            if best is None or p < best:
                best = p
                best_matrix = masked
                self.mask = mask
        return best_matrix

    # -- output ------------------------------------------------------------

    def to_text(self, quiet=2, dark="██", light="  "):
        """Render as text using block characters (scannable in a terminal)."""
        size = self.size
        rows = []
        border = light * (size + quiet * 2)
        for _ in range(quiet):
            rows.append(border)
        for r in range(size):
            line = [light * quiet]
            for c in range(size):
                line.append(dark if self.matrix[r][c] else light)
            line.append(light * quiet)
            rows.append("".join(line))
        for _ in range(quiet):
            rows.append(border)
        return "\n".join(rows)

    def to_svg(self, path=None, scale=8, quiet=4, dark="#000", light="#fff"):
        """Render as an SVG string (written to ``path`` if given)."""
        size = self.size
        dim = (size + quiet * 2) * scale
        parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d">' % (dim, dim, dim, dim),
                 '<rect width="%d" height="%d" fill="%s"/>' % (dim, dim, light)]
        for r in range(size):
            for c in range(size):
                if self.matrix[r][c]:
                    x = (c + quiet) * scale
                    y = (r + quiet) * scale
                    parts.append('<rect x="%d" y="%d" width="%d" height="%d" '
                                 'fill="%s"/>' % (x, y, scale, scale, dark))
        parts.append("</svg>")
        svg = "".join(parts)
        if path:
            with open(path, "w") as f:
                f.write(svg)
        return svg
