"""Generate one A4 poster per permanent station URL plus the board entrance."""
import argparse
import ctypes
import ctypes.util
from pathlib import Path
import tomllib
from urllib.parse import urlsplit

import cairo


class QRcode(ctypes.Structure):
    _fields_ = [("version", ctypes.c_int), ("width", ctypes.c_int),
                ("data", ctypes.POINTER(ctypes.c_ubyte))]


def matrix(value):
    library = ctypes.CDLL(ctypes.util.find_library("qrencode") or "libqrencode.so.4")
    library.QRcode_encodeString8bit.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
    library.QRcode_encodeString8bit.restype = ctypes.POINTER(QRcode)
    library.QRcode_free.argtypes = [ctypes.POINTER(QRcode)]
    library.QRcode_free.restype = None
    code = library.QRcode_encodeString8bit(value.encode("utf-8"), 0, 1)
    if not code:
        raise ValueError("URL could not be encoded")
    try:
        width = code.contents.width
        cells = bytes(code.contents.data[:width * width])
        return width, cells
    finally:
        library.QRcode_free(code)


def poster(ctx, title, url):
    def centered(text, size, baseline):
        ctx.set_font_size(size)
        extent = ctx.text_extents(text)
        if extent.width > 515:
            ctx.set_font_size(size * 515 / extent.width)
            extent = ctx.text_extents(text)
        ctx.move_to((595 - extent.width) / 2 - extent.x_bearing, baseline)
        ctx.show_text(text)

    ctx.set_source_rgb(1, 1, 1)
    ctx.paint()
    ctx.set_source_rgb(0.06, 0.1, 0.11)
    ctx.select_font_face("sans-serif")
    centered("ДЕТЕКТИВНЫЙ КВЕСТ", 15, 134)
    centered(title, 40, 210)
    width, cells = matrix(url)
    side = 370 / (width + 8)
    for i, cell in enumerate(cells):
        if cell & 1:
            ctx.rectangle((595 - 370) / 2 + (4 + i % width) * side,
                          242 + (4 + i // width) * side, side, side)
    ctx.fill()
    centered("Наведите камеру телефона на QR-код", 18, 660)
    centered(url, 12, 704)
    ctx.show_page()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, default=Path(__file__).resolve().parents[1] / "config/site.toml")
    parser.add_argument("pdf", type=Path)
    args = parser.parse_args()
    domain = tomllib.loads(args.site.read_text(encoding="utf-8"))["domain"]
    base = f"https://{domain}"
    url = urlsplit(base)
    if (url.scheme != "https" or not url.hostname or url.path or url.query or
            url.fragment or url.username or url.password or any(ch.isspace() for ch in base)):
        parser.error("Provide an HTTPS origin such as https://quest.example.org")
    source = Path(__file__).resolve().parents[1] / "config/puzzles.toml"
    puzzles = tomllib.loads(source.read_text(encoding="utf-8"))["puzzles"]
    with cairo.PDFSurface(str(args.pdf), 595, 842) as pdf:
        ctx = cairo.Context(pdf)
        poster(ctx, "Доска команды", base + "/")
        for index, puzzle in enumerate(puzzles, 1):
            poster(ctx, f"Загадка {index:02}", f"{base}/q/{puzzle['id']}")


if __name__ == "__main__":
    main()
