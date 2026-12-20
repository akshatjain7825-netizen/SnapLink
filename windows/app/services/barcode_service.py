"""Offline local QR Code, EAN-13/UPC-A, and Code 128 barcode decoder using Pillow."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from typing import Sequence

from PIL import Image, ImageOps

from windows.app.services.document_studio import compute_perspective_coeffs
from windows.app.services.image_validator import ImageValidationError, validate_image_payload

SUPPORTED_SYMBOLOGIES = ("qr_code", "code_128", "ean_13", "upc_a")

# --- ISO/IEC 18004 QR tables (Versions 1..10, ECC L=1, M=0, Q=3, H=2) ---
# Standard 15-bit BCH format info strings (indexed 0..31: ecc_bits(2)<<3 | mask(3))
_QR_FORMAT_INFO: dict[int, tuple[int, int]] = {}
_FORMAT_MASK = 0x5412
for _ecc_code in range(4):
    for _mask_id in range(8):
        _data5 = (_ecc_code << 3) | _mask_id
        _rem = _data5 << 10
        for _bit in range(14, 9, -1):
            if (_rem >> _bit) & 1:
                _rem ^= 0x537 << (_bit - 10)
        _word = ((_data5 << 10) | _rem) ^ _FORMAT_MASK
        _QR_FORMAT_INFO[_word] = (_ecc_code, _mask_id)

# ECC code to index: L=1->0, M=0->1, Q=3->2, H=2->3
_ECC_ORDER = {1: "L", 0: "M", 3: "Q", 2: "H"}

# Version -> alignment center coordinates
_ALIGNMENT_CENTERS: dict[int, tuple[int, ...]] = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

# (version, ecc_letter) -> (total_codewords, num_blocks, data_cw_per_block_group1, group2_blocks, group2_data_cw, ec_cw_per_block)
_QR_RS_BLOCKS: dict[tuple[int, str], tuple[int, int, int, int]] = {
    # (ec_cw_per_block, g1_blocks, g1_data_cw, g2_blocks)  (g2_data_cw = g1_data_cw + 1)
    (1, "L"): (7, 1, 19, 0),
    (1, "M"): (10, 1, 16, 0),
    (1, "Q"): (13, 1, 13, 0),
    (1, "H"): (17, 1, 9, 0),
    (2, "L"): (10, 1, 34, 0),
    (2, "M"): (16, 1, 28, 0),
    (2, "Q"): (22, 1, 22, 0),
    (2, "H"): (28, 1, 16, 0),
    (3, "L"): (15, 1, 55, 0),
    (3, "M"): (26, 1, 44, 0),
    (3, "Q"): (18, 2, 17, 0),
    (3, "H"): (22, 2, 13, 0),
    (4, "L"): (20, 1, 80, 0),
    (4, "M"): (18, 2, 32, 0),
    (4, "Q"): (26, 2, 24, 0),
    (4, "H"): (16, 4, 9, 0),
    (5, "L"): (26, 1, 108, 0),
    (5, "M"): (24, 2, 43, 0),
    (5, "Q"): (18, 2, 15, 2),
    (5, "H"): (22, 2, 11, 2),
    (6, "L"): (18, 2, 68, 0),
    (6, "M"): (16, 4, 27, 0),
    (6, "Q"): (24, 4, 19, 0),
    (6, "H"): (28, 4, 15, 0),
    (7, "L"): (20, 2, 78, 0),
    (7, "M"): (18, 4, 31, 0),
    (7, "Q"): (18, 2, 14, 4),
    (7, "H"): (26, 4, 13, 1),
    (8, "L"): (24, 2, 97, 0),
    (8, "M"): (22, 2, 38, 2),
    (8, "Q"): (22, 4, 18, 2),
    (8, "H"): (26, 4, 14, 2),
    (9, "L"): (30, 2, 116, 0),
    (9, "M"): (22, 3, 36, 2),
    (9, "Q"): (20, 4, 16, 4),
    (9, "H"): (24, 4, 12, 4),
    (10, "L"): (18, 2, 68, 2),
    (10, "M"): (26, 4, 43, 1),
    (10, "Q"): (24, 6, 19, 2),
    (10, "H"): (28, 6, 15, 2),
}

_ALPHANUM_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"

# --- GF(256) with polynomial 0x11D for QR Reed-Solomon ---
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_val = 1
for _i in range(255):
    _GF_EXP[_i] = _val
    _GF_LOG[_val] = _i
    _val <<= 1
    if _val & 0x100:
        _val ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _gf_div(a: int, b: int) -> int:
    if b == 0:
        raise ZeroDivisionError("GF(256) division by zero")
    if a == 0:
        return 0
    return _GF_EXP[(_GF_LOG[a] + 255 - _GF_LOG[b]) % 255]


def _rs_decode_block(block: list[int], n_ec: int) -> list[int] | None:
    """Verify & correct errors in a QR RS codeword block via Berlekamp-Massey + Forney."""
    n = len(block)
    synd = [0] * n_ec
    has_err = False
    for i in range(n_ec):
        s = 0
        alpha_i = _GF_EXP[i]
        for b in block:
            s = _gf_mul(s, alpha_i) ^ b
        synd[i] = s
        if s != 0:
            has_err = True
    if not has_err:
        return block[:-n_ec]

    # Berlekamp-Massey
    err_loc = [1]
    old_loc = [1]
    for i in range(n_ec):
        delta = synd[i]
        for j in range(1, len(err_loc)):
            delta ^= _gf_mul(err_loc[-(j + 1)], synd[i - j])
        old_loc.append(0)
        if delta != 0:
            if len(old_loc) > len(err_loc):
                new_loc = [_gf_mul(c, delta) for c in old_loc]
                inv_d = _gf_div(1, delta)
                old_loc = [_gf_mul(c, inv_d) for c in err_loc]
                err_loc = new_loc
            for idx in range(len(old_loc)):
                err_loc[-(idx + 1)] ^= _gf_mul(delta, old_loc[-(idx + 1)])

    num_err = len(err_loc) - 1
    if num_err * 2 > n_ec:
        return None

    # Chien search
    err_pos: list[int] = []
    for pos in range(n):
        x = _GF_EXP[(255 - (n - 1 - pos)) % 255]
        val = 0
        for coeff in err_loc:
            val = _gf_mul(val, x) ^ coeff
        if val == 0:
            err_pos.append(pos)
    if len(err_pos) != num_err:
        return None

    # Compute error evaluator Omega(x) = S(x)*Lambda(x) mod x^n_ec
    # synd reversed in descending power order for standard poly mul
    msg = block[:]
    # Evaluator polynomial omega(x) = sum_{k=0..n_ec-1} omega_k x^k
    lam_asc = list(reversed(err_loc))  # lam_asc[0] == 1
    omega = [0] * n_ec
    for i in range(n_ec):
        acc = 0
        for j in range(min(i + 1, len(lam_asc))):
            acc ^= _gf_mul(synd[i - j], lam_asc[j])
        omega[i] = acc

    for p in err_pos:
        pow_pos = n - 1 - p
        x_inv = _GF_EXP[(255 - pow_pos) % 255]
        # Numerator: evaluate omega at x_inv
        num = 0
        x_pow = 1
        for k in range(n_ec):
            num ^= _gf_mul(omega[k], x_pow)
            x_pow = _gf_mul(x_pow, x_inv)
        # Formal derivative Lambda'(x_inv) (odd indices of lam_asc)
        denom = 0
        x2 = _gf_mul(x_inv, x_inv)
        cur = 1
        for k in range(1, len(lam_asc), 2):
            denom ^= _gf_mul(lam_asc[k], cur)
            cur = _gf_mul(cur, x2)
        if denom == 0:
            return None
        msg[p] ^= _gf_div(num, denom)

    # Confirm zero syndrome
    for i in range(n_ec):
        s = 0
        alpha_i = _GF_EXP[i]
        for b in msg:
            s = _gf_mul(s, alpha_i) ^ b
        if s != 0:
            return None
    return msg[:-n_ec]


# --- 1D Barcode tables (Code 128 & EAN-13) ---
_CODE128_PATTERNS: tuple[str, ...] = (
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312",
    "132212", "221213", "221312", "231212", "112232", "122132", "122231", "113222",
    "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131",
    "311222", "321122", "321221", "312212", "322112", "322211", "212123", "212321",
    "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121",
    "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224",
    "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112",
    "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113",
    "114311", "411113", "411311", "113141", "114131", "311141", "411131",
    "211412",  # 103 Start A
    "211214",  # 104 Start B
    "211232",  # 105 Start C
)
_CODE128_LOOKUP = {pat: idx for idx, pat in enumerate(_CODE128_PATTERNS)}
_CODE128_STOP = "2331112"

_EAN_L = {
    "3211": "0", "2221": "1", "2122": "2", "1411": "3", "1132": "4",
    "1231": "5", "1114": "6", "1312": "7", "1213": "8", "3112": "9",
}
_EAN_G = {
    "1123": "0", "1222": "1", "2212": "2", "1141": "3", "2311": "4",
    "1321": "5", "4111": "6", "2131": "7", "3121": "8", "2113": "9",
}
_EAN_PARITY = {
    "LLLLLL": "0", "LLGLGG": "1", "LLGGLG": "2", "LLGGGL": "3", "LGLLGG": "4",
    "LGGLLG": "5", "LGGGLL": "6", "LGLGLG": "7", "LGLGGL": "8", "LGGLGL": "9",
}


class BarcodeError(RuntimeError):
    """Structured error raised by BarcodeService."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class DecodedBarcode:
    format: str
    raw_value: str


def _binarize_scanline(values: Sequence[int]) -> list[int]:
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if (hi - lo) < 25:
        return []
    thresh = (lo + hi) * 0.5
    return [1 if v < thresh else 0 for v in values]  # 1 = dark bar, 0 = space


def _run_lengths(bits: Sequence[int]) -> list[tuple[int, int]]:
    if not bits:
        return []
    runs: list[tuple[int, int]] = []
    cur = bits[0]
    cnt = 1
    for b in bits[1:]:
        if b == cur:
            cnt += 1
        else:
            runs.append((cur, cnt))
            cur = b
            cnt = 1
    runs.append((cur, cnt))
    return runs


def _quantize_runs(widths: Sequence[int], total_modules: int) -> str | None:
    s = sum(widths)
    if s <= 0:
        return None
    mods = [max(1, min(4, int(round((w * total_modules) / s)))) for w in widths]
    if sum(mods) != total_modules:
        return None
    return "".join(str(m) for m in mods)


def _decode_code128_line(runs: list[tuple[int, int]]) -> str | None:
    for start_idx in range(len(runs) - 14):
        if runs[start_idx][0] != 1:
            continue
        pat = _quantize_runs([r[1] for r in runs[start_idx : start_idx + 6]], 11)
        if pat not in {"211412", "211214", "211232"}:
            continue
        start_code = _CODE128_LOOKUP[pat]
        codes = [start_code]
        pos = start_idx + 6
        found_stop = False
        while pos + 7 <= len(runs):
            # Check stop (7 runs totaling 13 modules)
            if pos + 7 <= len(runs):
                stop_pat = _quantize_runs([r[1] for r in runs[pos : pos + 7]], 13)
                if stop_pat == _CODE128_STOP:
                    found_stop = True
                    break
            sym_pat = _quantize_runs([r[1] for r in runs[pos : pos + 6]], 11)
            if sym_pat is None or sym_pat not in _CODE128_LOOKUP:
                break
            codes.append(_CODE128_LOOKUP[sym_pat])
            pos += 6
        if not found_stop or len(codes) < 3:
            continue

        check_expected = codes[-1]
        data_codes = codes[:-1]
        total = data_codes[0]
        for weight, val in enumerate(data_codes[1:], start=1):
            total += weight * val
        if (total % 103) != check_expected:
            continue

        mode = {103: "A", 104: "B", 105: "C"}[data_codes[0]]
        chars: list[str] = []
        shift_next = False
        for code in data_codes[1:]:
            if mode == "C":
                if code == 100:
                    mode = "B"
                elif code == 101:
                    mode = "A"
                elif 0 <= code <= 99:
                    chars.append(f"{code:02d}")
                continue
            active_mode = ("A" if mode == "B" else "B") if shift_next else mode
            shift_next = False
            if code == 98 and mode in {"A", "B"}:
                shift_next = True
            elif code == 99 and mode in {"A", "B"}:
                mode = "C"
            elif code == 100 and mode in {"A", "C"}:
                mode = "B"
            elif code == 101 and mode in {"B", "C"}:
                mode = "A"
            elif active_mode == "B" and 0 <= code <= 95:
                chars.append(chr(code + 32))
            elif active_mode == "A":
                if 0 <= code <= 63:
                    chars.append(chr(code + 32))
                elif 64 <= code <= 95:
                    chars.append(chr(code - 64))
        text = "".join(chars)
        if text:
            return text
    return None


def _decode_ean13_line(runs: list[tuple[int, int]]) -> tuple[str, str] | None:
    # Left guard (3), 6 digits (24), middle guard (5), 6 digits (24), right guard (3) = 59 runs
    if len(runs) < 59:
        return None
    for i in range(len(runs) - 58):
        if runs[i][0] != 1:
            continue
        lg = [r[1] for r in runs[i : i + 3]]
        mod = sum(lg) / 3.0
        if mod < 0.8 or max(lg) > mod * 1.8:
            continue
        # Center guard check at i + 27..i+32
        cg = [r[1] for r in runs[i + 27 : i + 32]]
        rg = [r[1] for r in runs[i + 56 : i + 59]]
        if max(cg) > mod * 2.2 or max(rg) > mod * 2.2:
            continue

        left_digits: list[str] = []
        parity_pattern: list[str] = []
        ok = True
        pos = i + 3
        for _ in range(6):
            pat = _quantize_runs([r[1] for r in runs[pos : pos + 4]], 7)
            if pat in _EAN_L:
                left_digits.append(_EAN_L[pat])
                parity_pattern.append("L")
            elif pat in _EAN_G:
                left_digits.append(_EAN_G[pat])
                parity_pattern.append("G")
            else:
                ok = False
                break
            pos += 4
        if not ok:
            continue
        lead_key = "".join(parity_pattern)
        if lead_key not in _EAN_PARITY:
            continue
        lead = _EAN_PARITY[lead_key]

        pos = i + 32
        right_digits: list[str] = []
        for _ in range(6):
            pat = _quantize_runs([r[1] for r in runs[pos : pos + 4]], 7)
            # R encoding equals bitwise complement of L (same run-lengths!)
            if pat in _EAN_L:
                right_digits.append(_EAN_L[pat])
            else:
                ok = False
                break
            pos += 4
        if not ok:
            continue

        full = lead + "".join(left_digits) + "".join(right_digits)
        nums = [int(ch) for ch in full]
        checksum = (10 - ((sum(nums[0:12:2]) + 3 * sum(nums[1:12:2])) % 10)) % 10
        if checksum != nums[12]:
            continue
        if full.startswith("0"):
            return "upc_a", full[1:]
        return "ean_13", full
    return None


def _decode_1d_barcodes(gray: Image.Image) -> list[DecodedBarcode]:
    found: list[DecodedBarcode] = []
    seen: set[tuple[str, str]] = set()
    for oriented in (gray, gray.transpose(Image.Transpose.ROTATE_90)):
        w, h = oriented.size
        px = oriented.load()
        step_y = max(4, h // 24)
        for y in range(step_y // 2, h, step_y):
            row_vals = [px[x, y] for x in range(w)]
            bits = _binarize_scanline(row_vals)
            if not bits:
                continue
            runs = _run_lengths(bits)
            for seq_runs in (runs, list(reversed(runs))):
                c128 = _decode_code128_line(seq_runs)
                if c128 and ("code_128", c128) not in seen:
                    seen.add(("code_128", c128))
                    found.append(DecodedBarcode("code_128", c128))
                ean = _decode_ean13_line(seq_runs)
                if ean and ean not in seen:
                    seen.add(ean)
                    found.append(DecodedBarcode(ean[0], ean[1]))
    return found


# --- Pure-Python QR Code Finder + Perspective Resampler + Decoder ---
def _find_qr_finder_centers(grid: list[list[int]]) -> list[tuple[float, float, float]]:
    """Locate QR 1:1:3:1:1 finder pattern centers -> list of (cx, cy, module_size)."""
    h = len(grid)
    w = len(grid[0]) if h else 0
    candidates: list[tuple[float, float, float]] = []

    def _ratio_match(c: list[int]) -> float | None:
        total = c[0] + c[1] + c[2] + c[3] + c[4]
        if total < 7:
            return None
        mod = total / 7.0
        var = mod * 0.55
        if (
            abs(c[0] - mod) < var
            and abs(c[1] - mod) < var
            and abs(c[2] - 3.0 * mod) < var * 2.2
            and abs(c[3] - mod) < var
            and abs(c[4] - mod) < var
        ):
            return mod
        return None

    def _check_vertical(cx: int, cy_guess: int, expected_mod: float) -> tuple[float, float] | None:
        if cx < 0 or cx >= w:
            return None
        y = cy_guess
        counts = [0, 0, 0, 0, 0]
        while y >= 0 and grid[y][cx] == 1:
            counts[2] += 1
            y -= 1
        if y < 0:
            return None
        while y >= 0 and grid[y][cx] == 0:
            counts[1] += 1
            y -= 1
        if y < 0:
            return None
        while y >= 0 and grid[y][cx] == 1:
            counts[0] += 1
            y -= 1

        y_down = cy_guess + 1
        while y_down < h and grid[y_down][cx] == 1:
            counts[2] += 1
            y_down += 1
        if y_down >= h:
            return None
        while y_down < h and grid[y_down][cx] == 0:
            counts[3] += 1
            y_down += 1
        if y_down >= h:
            return None
        while y_down < h and grid[y_down][cx] == 1:
            counts[4] += 1
            y_down += 1

        v_mod = _ratio_match(counts)
        if v_mod is None or abs(v_mod - expected_mod) > expected_mod * 0.55:
            return None
        center_y = y_down - counts[4] - counts[3] - counts[2] * 0.5
        return center_y, (v_mod + expected_mod) * 0.5

    row_step = max(1, min(3, h // 120))
    for y in range(2, h - 2, row_step):
        counts = [0, 0, 0, 0, 0]
        state = 0
        for x in range(w):
            v = grid[y][x]
            if v == 1:
                if state in (1, 3):
                    state += 1
                counts[state] += 1
            else:
                if state in (0, 2):
                    state += 1
                    counts[state] += 1
                elif state == 4:
                    mod = _ratio_match(counts)
                    if mod is not None:
                        cx = int(round(x - counts[4] - counts[3] - counts[2] * 0.5))
                        v_check = _check_vertical(cx, y, mod)
                        if v_check is not None:
                            cy_ref, mod_avg = v_check
                            candidates.append((float(cx), float(cy_ref), mod_avg))
                    counts = [counts[2], counts[3], counts[4], 1, 0]
                    state = 3
                else:
                    counts[state] += 1

    # Cluster nearby centers
    clusters: list[list[tuple[float, float, float]]] = []
    for cand in candidates:
        placed = False
        for cl in clusters:
            ax = sum(p[0] for p in cl) / len(cl)
            ay = sum(p[1] for p in cl) / len(cl)
            am = sum(p[2] for p in cl) / len(cl)
            if math.hypot(cand[0] - ax, cand[1] - ay) <= am * 3.0:
                cl.append(cand)
                placed = True
                break
        if not placed:
            clusters.append([cand])

    averaged = [
        (
            sum(p[0] for p in cl) / len(cl),
            sum(p[1] for p in cl) / len(cl),
            sum(p[2] for p in cl) / len(cl),
            len(cl),
        )
        for cl in clusters
        if len(cl) >= 2
    ]
    if len(averaged) < 3 and len(clusters) >= 3:
        averaged = [
            (
                sum(p[0] for p in cl) / len(cl),
                sum(p[1] for p in cl) / len(cl),
                sum(p[2] for p in cl) / len(cl),
                len(cl),
            )
            for cl in clusters
        ]
    averaged.sort(key=lambda item: item[3], reverse=True)
    return [(x, y, m) for x, y, m, _ in averaged[:3]]


def _order_qr_finders(
    pts: Sequence[tuple[float, float, float]],
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], float] | None:
    """Identify (TL, TR, BL) finder centers and average module pitch."""
    if len(pts) != 3:
        return None
    p0, p1, p2 = pts[0][:2], pts[1][:2], pts[2][:2]
    d01 = math.hypot(p0[0] - p1[0], p0[1] - p1[1])
    d12 = math.hypot(p1[0] - p2[0], p1[1] - p2[1])
    d02 = math.hypot(p0[0] - p2[0], p0[1] - p2[1])

    if d12 >= d01 and d12 >= d02:
        tl, a, b = p0, p1, p2
    elif d02 >= d01 and d02 >= d12:
        tl, a, b = p1, p0, p2
    else:
        tl, a, b = p2, p0, p1

    # Cross product (a - tl) x (b - tl) in screen coords (y down):
    # Positive means going TL -> a -> b turns clockwise; therefore a = TR, b = BL.
    cross = (a[0] - tl[0]) * (b[1] - tl[1]) - (a[1] - tl[1]) * (b[0] - tl[0])
    if cross < 0:
        tr, bl = b, a
    else:
        tr, bl = a, b
    avg_mod = (pts[0][2] + pts[1][2] + pts[2][2]) / 3.0
    return tl, tr, bl, avg_mod


def _decode_format_bits(bits_15: int) -> tuple[str, int] | None:
    best_dist = 16
    best_val: tuple[int, int] | None = None
    for valid_word, decoded in _QR_FORMAT_INFO.items():
        dist = (bits_15 ^ valid_word).bit_count()
        if dist < best_dist:
            best_dist = dist
            best_val = decoded
    if best_dist > 3 or best_val is None:
        return None
    return _ECC_ORDER[best_val[0]], best_val[1]


def _build_qr_function_mask(size: int, version: int) -> list[list[bool]]:
    fn = [[False] * size for _ in range(size)]

    def mark_rect(r0: int, c0: int, h: int, w: int) -> None:
        for r in range(max(0, r0), min(size, r0 + h)):
            for c in range(max(0, c0), min(size, c0 + w)):
                fn[r][c] = True

    # Finders + 1-module separators + format strips
    mark_rect(0, 0, 9, 9)
    mark_rect(0, size - 8, 9, 8)
    mark_rect(size - 8, 0, 8, 9)
    # Timing patterns
    mark_rect(6, 0, 1, size)
    mark_rect(0, 6, size, 1)
    # Alignment patterns
    centers = _ALIGNMENT_CENTERS.get(version, ())
    for r in centers:
        for c in centers:
            if (r < 9 and c < 9) or (r < 9 and c > size - 9) or (r > size - 9 and c < 9):
                continue
            mark_rect(r - 2, c - 2, 5, 5)
    # Dark module
    fn[size - 8][8] = True
    # Version info for v >= 7
    if version >= 7:
        mark_rect(0, size - 11, 6, 3)
        mark_rect(size - 11, 0, 3, 6)
    return fn


def _mask_bit(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2 + (r * c) % 3) % 2) == 0
    return (((r + c) % 2 + (r * c) % 3) % 2) == 0


def _decode_qr_bitstream(bits: list[int], version: int) -> str | None:
    idx = 0

    def read_bits(n: int) -> int | None:
        nonlocal idx
        if idx + n > len(bits):
            return None
        val = 0
        for _ in range(n):
            val = (val << 1) | bits[idx]
            idx += 1
        return val

    out_parts: list[str] = []
    while idx + 4 <= len(bits):
        mode = read_bits(4)
        if mode is None or mode == 0:
            break
        if mode == 7:
            # ECI header skip
            first = read_bits(8)
            if first is None:
                return None
            if first & 0x80:
                if (first & 0xC0) == 0x80:
                    read_bits(8)
                else:
                    read_bits(16)
            continue

        if mode == 1:  # Numeric
            cc_bits = 10 if version < 10 else 12
            cnt = read_bits(cc_bits)
            if cnt is None:
                return None
            while cnt >= 3:
                v = read_bits(10)
                if v is None:
                    return None
                out_parts.append(f"{v:03d}")
                cnt -= 3
            if cnt == 2:
                v = read_bits(7)
                if v is None:
                    return None
                out_parts.append(f"{v:02d}")
            elif cnt == 1:
                v = read_bits(4)
                if v is None:
                    return None
                out_parts.append(f"{v:d}")
        elif mode == 2:  # Alphanumeric
            cc_bits = 9 if version < 10 else 11
            cnt = read_bits(cc_bits)
            if cnt is None:
                return None
            while cnt >= 2:
                v = read_bits(11)
                if v is None:
                    return None
                out_parts.append(_ALPHANUM_CHARS[v // 45] + _ALPHANUM_CHARS[v % 45])
                cnt -= 2
            if cnt == 1:
                v = read_bits(6)
                if v is None:
                    return None
                out_parts.append(_ALPHANUM_CHARS[v])
        elif mode == 4:  # Byte (UTF-8)
            cc_bits = 8 if version < 10 else 16
            cnt = read_bits(cc_bits)
            if cnt is None:
                return None
            raw = bytearray()
            for _ in range(cnt):
                b = read_bits(8)
                if b is None:
                    return None
                raw.append(b)
            out_parts.append(raw.decode("utf-8", errors="replace"))
        else:
            return None

    res = "".join(out_parts)
    return res if res else None


def _try_decode_qr_matrix(modules: list[list[int]], version: int) -> str | None:
    size = 17 + 4 * version
    # Read primary format bits around top-left finder
    fmt_bits = 0
    coords_tl = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    for r, c in coords_tl:
        fmt_bits = (fmt_bits << 1) | modules[r][c]
    fmt = _decode_format_bits(fmt_bits)
    if fmt is None:
        # Secondary format copy
        fmt_bits2 = 0
        coords_alt = [
            (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
            (size - 5, 8), (size - 6, 8), (size - 7, 8),
            (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
            (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
        ]
        for r, c in coords_alt:
            fmt_bits2 = (fmt_bits2 << 1) | modules[r][c]
        fmt = _decode_format_bits(fmt_bits2)
    if fmt is None:
        return None

    ecc_letter, mask_id = fmt
    if (version, ecc_letter) not in _QR_RS_BLOCKS:
        return None

    fn_mask = _build_qr_function_mask(size, version)
    bits: list[int] = []
    col = size - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not fn_mask[r][c]:
                    b = modules[r][c] ^ (1 if _mask_bit(mask_id, r, c) else 0)
                    bits.append(b)
        col -= 2
        up = not up

    codewords = []
    for i in range(0, len(bits) - 7, 8):
        val = 0
        for j in range(8):
            val = (val << 1) | bits[i + j]
        codewords.append(val)

    ec_cw, g1_blocks, g1_data, g2_blocks = _QR_RS_BLOCKS[(version, ecc_letter)]
    total_blocks = g1_blocks + g2_blocks
    block_data_lens = [g1_data] * g1_blocks + [g1_data + 1] * g2_blocks
    blocks: list[list[int]] = [[] for _ in range(total_blocks)]

    cw_idx = 0
    max_data_len = max(block_data_lens)
    for step in range(max_data_len):
        for b_i in range(total_blocks):
            if step < block_data_lens[b_i] and cw_idx < len(codewords):
                blocks[b_i].append(codewords[cw_idx])
                cw_idx += 1
    for _ in range(ec_cw):
        for b_i in range(total_blocks):
            if cw_idx < len(codewords):
                blocks[b_i].append(codewords[cw_idx])
                cw_idx += 1

    decoded_data_bytes: list[int] = []
    for blk in blocks:
        corr = _rs_decode_block(blk, ec_cw)
        if corr is None:
            return None
        decoded_data_bytes.extend(corr)

    data_bits: list[int] = []
    for b in decoded_data_bytes:
        for shift in range(7, -1, -1):
            data_bits.append((b >> shift) & 1)
    return _decode_qr_bitstream(data_bits, version)


def _decode_qr_from_gray(gray: Image.Image) -> list[DecodedBarcode]:
    w, h = gray.size
    # Build thresholded binary grid (try global Otsu-like midpoint)
    hist = gray.histogram()
    total = w * h
    sum_all = sum(i * hist[i] for i in range(256))
    sum_b = 0
    w_b = 0
    var_max = -1.0
    otsu = 128
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b = sum_b / w_b
        m_f = (sum_all - sum_b) / w_f
        between = w_b * w_f * (m_b - m_f) ** 2
        if between > var_max:
            var_max = between
            otsu = t

    px = gray.load()
    grid = [[1 if px[x, y] <= otsu else 0 for x in range(w)] for y in range(h)]

    finders = _find_qr_finder_centers(grid)
    ordered = _order_qr_finders(finders)
    if ordered is None:
        return []
    tl, tr, bl, avg_mod = ordered
    if avg_mod < 1.5:
        return []

    dist_top = math.hypot(tr[0] - tl[0], tr[1] - tl[1])
    dist_left = math.hypot(bl[0] - tl[0], bl[1] - tl[1])
    est_dim = ((dist_top + dist_left) * 0.5) / avg_mod + 7.0
    est_ver = max(1, min(10, int(round((est_dim - 17.0) / 4.0))))

    # Estimate 4th corner (parallelogram anchor near BR) & try est_ver +/- 1
    br_est = (tr[0] + bl[0] - tl[0], tr[1] + bl[1] - tl[1])
    tried_vers = [est_ver] + [v for v in (est_ver - 1, est_ver + 1) if 1 <= v <= 10]
    for ver in tried_vers:
        size = 17 + 4 * ver
        src_pts = [tl, tr, br_est, bl]
        dst_pts = [(3.5, 3.5), (size - 3.5, 3.5), (size - 3.5, size - 3.5), (3.5, size - 3.5)]
        try:
            coeffs = compute_perspective_coeffs(src_pts, dst_pts)
        except Exception:
            continue
        warped = gray.transform((size, size), Image.Transform.PERSPECTIVE, coeffs, resample=Image.Resampling.NEAREST)
        wpx = warped.load()
        # Use local midpoint threshold on resampled modules
        mod_vals = [wpx[c, r] for r in range(size) for c in range(size)]
        m_thresh = (min(mod_vals) + max(mod_vals)) * 0.5
        modules = [[1 if wpx[c, r] <= m_thresh else 0 for c in range(size)] for r in range(size)]
        decoded = _try_decode_qr_matrix(modules, ver)
        if decoded is not None:
            return [DecodedBarcode("qr_code", decoded)]
    return []


def decode_barcodes_from_bytes(
    image_bytes: bytes,
    *,
    max_upload_bytes: int = 30 * 1024 * 1024,
) -> list[DecodedBarcode]:
    """Decode QR codes, Code 128, and EAN-13/UPC-A from validated image bytes locally."""
    try:
        validate_image_payload(image_bytes, max_upload_bytes=max_upload_bytes)
    except ImageValidationError as exc:
        raise BarcodeError(exc.code, exc.message, 400) from exc

    with Image.open(io.BytesIO(image_bytes)) as raw:
        gray = ImageOps.exif_transpose(raw).convert("L")
        if max(gray.size) > 1200:
            gray.thumbnail((1200, 1200), Image.Resampling.BILINEAR)

        results: list[DecodedBarcode] = []
        seen: set[tuple[str, str]] = set()
        for item in _decode_qr_from_gray(gray) + _decode_1d_barcodes(gray):
            key = (item.format, item.raw_value)
            if key not in seen:
                seen.add(key)
                results.append(item)
        return results
