from reportlab.graphics.barcode import code128
from reportlab.graphics.barcode.qrencoder import QRCode, QRErrorCorrectLevel

_EAN_L = ["0001101", "0011001", "0010011", "0111101", "0100011",
          "0110001", "0101111", "0111011", "0110111", "0001011"]
_EAN_G = ["0100111", "0110011", "0011011", "0100001", "0011101",
          "0111001", "0000101", "0010001", "0001001", "0010111"]
_EAN_R = ["1110010", "1100110", "1101100", "1000010", "1011100",
          "1001110", "1010000", "1000100", "1001000", "1110100"]
_EAN_PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG",
               "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]

SYMBOLOGIES = {"code128": "Code 128", "ean13": "EAN-13", "qr": "QR"}


def _runs(pattern: str) -> tuple[list[tuple[int, int]], int]:
    bars, x, i = [], 0, 0
    while i < len(pattern):
        j = i
        while j < len(pattern) and pattern[j] == pattern[i]:
            j += 1
        if pattern[i] == "1":
            bars.append((x, j - i))
        x += j - i
        i = j
    return bars, len(pattern)


def code128_bars(value: str):
    bc = code128.Code128(value, barWidth=1, humanReadable=False, quiet=False)
    bc.validate()
    bc.encode()
    bc.decompose()
    pattern = []
    for ch in bc.decomposed:
        width = "abcd".index(ch.lower()) + 1
        pattern.append(("1" if ch.isupper() else "0") * width)
    return _runs("".join(pattern))


def ean13_digits(value: str) -> str | None:
    digits = "".join(c for c in value if c.isdigit())
    if len(digits) not in (12, 13) or len(digits) != len(value.strip()):
        return None
    body = digits[:12]
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body))
    check = str((10 - total % 10) % 10)
    if len(digits) == 13 and digits[12] != check:
        return None
    return body + check


def ean13_bars(value: str):
    digits = ean13_digits(value)
    if not digits:
        raise ValueError("EAN-13 için 12 veya 13 haneli geçerli numara gerekir.")
    parity = _EAN_PARITY[int(digits[0])]
    left = "".join((_EAN_L if p == "L" else _EAN_G)[int(d)] for p, d in zip(parity, digits[1:7]))
    right = "".join(_EAN_R[int(d)] for d in digits[7:])
    return _runs("101" + left + "01010" + right + "101")


def bars(value: str, symbology: str):
    if symbology == "ean13":
        return ean13_bars(value)
    return code128_bars(value)


def human_text(value: str, symbology: str) -> str:
    if symbology == "ean13":
        return ean13_digits(value) or value
    return value


def qr_matrix(value: str) -> list[list[bool]]:
    qr = QRCode(None, QRErrorCorrectLevel.M)
    qr.addData(value)
    qr.make()
    n = qr.getModuleCount()
    return [[qr.isDark(r, c) for c in range(n)] for r in range(n)]


def check(value: str, symbology: str) -> str | None:
    if not value:
        return None
    if symbology == "ean13":
        return None if ean13_digits(value) else "EAN-13 için 12 veya 13 haneli geçerli numara gerekir"
    if symbology == "qr":
        return None
    if any(ord(c) > 126 or ord(c) < 32 for c in value):
        return "Code 128 Türkçe veya özel karakter içeremez"
    return None
