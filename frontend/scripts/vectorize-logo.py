"""Rebuild the transparent SVG from the original NEX mark, preserving its four folds.

Install Pillow 12.2.0 and vtracer 0.6.15 in a development environment. Run
`python frontend/scripts/vectorize-logo.py` from the repository root.
"""

import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import vtracer
from PIL import Image


def main():
    """Trace only the dark mark, then restore restrained shading without a background."""
    project_root = Path(__file__).resolve().parent.parent
    source = project_root / "public/brand/nex-logo.png"
    image = Image.open(source).convert("L")
    ink = image.point(lambda value: 255 if value < 160 else 0)
    bounds = ink.getbbox()
    if bounds is None:
        raise ValueError("The source image does not contain a visible NEX mark")
    left, top, right, bottom = bounds
    side = max(right - left, bottom - top) + 20
    crop_left = (left + right - side) // 2
    crop_top = (top + bottom - side) // 2
    mask = image.point(lambda value: 0 if value < 160 else 255)
    with tempfile.TemporaryDirectory(prefix="nex-logo-") as directory:
        mask_path = Path(directory) / "mask.png"
        trace_path = Path(directory) / "trace.svg"
        mask.crop((crop_left, crop_top, crop_left + side, crop_top + side)).save(
            mask_path
        )
        vtracer.convert_image_to_svg_py(
            str(mask_path),
            str(trace_path),
            colormode="binary",
            mode="spline",
            filter_speckle=16,
            corner_threshold=60,
            length_threshold=3.5,
            max_iterations=10,
            splice_threshold=45,
            path_precision=2,
        )
        paths = (
            ET.parse(trace_path).getroot().findall("{http://www.w3.org/2000/svg}path")
        )
    if len(paths) != 4:
        raise ValueError(f"Expected four NEX folds, received {len(paths)}")
    shades = [
        ("#30353e", "#1e232b", "#0e1118"),
        ("#080b10", "#22272f", "#14181f"),
        ("#252a32", "#11151b", "#252a30"),
        ("#0e1218", "#272d35", "#101419"),
    ]
    gradients = []
    folds = []
    for index, (path, colors) in enumerate(zip(paths, shades, strict=True)):
        gradients.append(
            f'    <linearGradient id="fold-{index}" x1="0" y1="0" x2="1" y2="1">\n'
            f'      <stop stop-color="{colors[0]}" />\n'
            f'      <stop offset=".55" stop-color="{colors[1]}" />\n'
            f'      <stop offset="1" stop-color="{colors[2]}" />\n'
            "    </linearGradient>"
        )
        folds.append(
            f'  <path fill="url(#fold-{index})" transform="{path.attrib["transform"]}" '
            f'd="{path.attrib["d"].strip()}" />'
        )
    svg = (
        "<!-- Reconstructed from nex-logo.png by scripts/vectorize-logo.py. No raster or background. -->\n"
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{side}" height="{side}" viewBox="0 0 {side} {side}" fill="none">\n'
        "  <title>NEX</title>\n  <defs>\n"
        + "\n".join(gradients)
        + "\n  </defs>\n"
        + "\n".join(folds)
        + "\n</svg>\n"
    )
    destination = project_root / "public/brand/nex-logo.svg"
    destination.write_text(svg, encoding="utf-8", newline="\n")
    print(
        f"Generated {destination.name}: {len(paths)} vector folds, {len(svg.encode())} bytes"
    )


if __name__ == "__main__":
    main()
