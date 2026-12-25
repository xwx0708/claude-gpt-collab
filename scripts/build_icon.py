"""Render an SVG to a multi-size Windows .ico: python scripts/build_icon.py <icon.svg> [out.ico]

Rasterises each size with headless Edge (no image libraries needed), then packs the PNGs into an
ICO container (Windows Vista+ reads PNG-compressed entries).
"""
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
EDGE = [Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")]


def edge():
    for p in EDGE:
        if p.exists():
            return str(p)
    sys.exit("没找到 Microsoft Edge，无法渲染 SVG")


def render(svg_text, size, out_png, tmp):
    page = Path(tmp, f"icon-{size}.html")
    page.write_text(
        "<!doctype html><html><head><style>html,body{margin:0;background:transparent}"
        f"svg{{display:block;width:{size}px;height:{size}px}}</style></head><body>{svg_text}</body></html>",
        encoding="utf-8")
    subprocess.run([edge(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                    f"--user-data-dir={Path(tmp, 'profile')}", "--default-background-color=00000000",
                    f"--window-size={size},{size}", f"--screenshot={out_png}", page.as_uri()],
                   check=True, capture_output=True, timeout=60)
    data = Path(out_png).read_bytes()
    w, h = struct.unpack(">II", data[16:24])
    if (w, h) != (size, size):
        raise RuntimeError(f"rendered {w}x{h}, expected {size}x{size}")
    return data


def pack_ico(pngs):
    header = struct.pack("<HHH", 0, 1, len(pngs))
    entries, blobs = b"", b""
    offset = 6 + 16 * len(pngs)
    for size, data in pngs:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    return header + entries + blobs


def main():
    svg = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "assets" / "app.ico"
    text = svg.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        pngs = [(s, render(text, s, Path(tmp, f"{s}.png"), tmp)) for s in SIZES]
        # keep a 256px PNG next to the icon for the page favicon
        out.with_suffix(".png").write_bytes(pngs[-1][1])
    out.write_bytes(pack_ico(pngs))
    print(f"{out}（{', '.join(str(s) for s in SIZES)} px）")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
