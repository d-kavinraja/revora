#!/usr/bin/env python3
"""Derive the platform app icons for the Revora Cloud desktop shell.

Artwork source of truth: desktop/icons/revora-source.png, a verbatim copy of
frontend/public/revora-logo.png from this repository. Nothing here invents a
new brand: the logo is trimmed, fitted into a square canvas and re-encoded for
each platform.

Outputs in desktop/icons/:
  revora-master.png  1024x1024 RGBA master
  revora.png          512x512  (Linux)
  revora.ico          multi-resolution (Windows)
  revora.icns         multi-resolution (macOS)

No year, version label or extra text is added to the artwork.

Usage: python desktop/scripts/make-icons.py [--source PATH] [--out-dir PATH]
"""
from __future__ import annotations

import argparse
import os
import sys

from PIL import Image

MASTER = 1024
FIT_BOX = 896  # logo fitted inside this box, centered (64px padding per side)


def trimmed(img: Image.Image) -> Image.Image:
    """Crop to the artwork, ignoring transparent padding and sparse speckles."""
    alpha = img.split()[3]
    factor = 8
    small = alpha.resize(
        (max(1, img.width // factor), max(1, img.height // factor)), Image.BOX
    )
    small = small.point(lambda v: 255 if v > 40 else 0)
    bbox = small.getbbox()
    if not bbox:
        return img
    pad = 6  # in downscaled pixels (~48 source pixels)
    left = max(0, (bbox[0] - pad) * factor)
    upper = max(0, (bbox[1] - pad) * factor)
    right = min(img.width, (bbox[2] + pad) * factor)
    lower = min(img.height, (bbox[3] + pad) * factor)
    return img.crop((left, upper, right, lower))


def build_master(src_path: str) -> Image.Image:
    img = trimmed(Image.open(src_path).convert("RGBA"))
    scale = min(FIT_BOX / img.width, FIT_BOX / img.height)  # may upscale: source is small
    img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    master = Image.new("RGBA", (MASTER, MASTER), (0, 0, 0, 0))
    offset = ((MASTER - img.width) // 2, (MASTER - img.height) // 2)
    master.alpha_composite(img, offset)
    return master


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        default=None,
        help="Logo PNG (default: desktop/icons/revora-source.png)",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Icon output directory (default: desktop/icons)",
    )
    args = parser.parse_args(argv)

    here = os.path.dirname(os.path.abspath(__file__))
    desktop_dir = os.path.normpath(os.path.join(here, ".."))
    icons_dir = args.out_dir or os.path.join(desktop_dir, "icons")
    os.makedirs(icons_dir, exist_ok=True)
    src = args.source or os.path.join(icons_dir, "revora-source.png")
    if not os.path.isfile(src):
        print(f"ERROR: icon source not found: {src}", file=sys.stderr)
        return 2
    print(f"source: {src}")

    master = build_master(src)
    master_path = os.path.join(icons_dir, "revora-master.png")
    master.save(master_path)
    print(f"wrote {master_path} {master.size} {master.mode}")

    png_path = os.path.join(icons_dir, "revora.png")
    master.resize((512, 512), Image.LANCZOS).save(png_path)
    print(f"wrote {png_path} 512x512")

    ico_path = os.path.join(icons_dir, "revora.ico")
    master.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"wrote {ico_path}")

    icns_path = os.path.join(icons_dir, "revora.icns")
    try:
        master.save(
            icns_path,
            format="ICNS",
            sizes=[(16, 16), (32, 32), (128, 128), (256, 256), (512, 512), (1024, 1024)],
        )
        print(f"wrote {icns_path}")
    except Exception as exc:  # noqa: BLE001 - Pillow's ICNS writer raises format-specific errors
        print(
            f"WARNING: ICNS generation failed ({exc}); macOS workflow must regenerate it.",
            file=sys.stderr,
        )
        if os.path.exists(icns_path):
            os.remove(icns_path)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
