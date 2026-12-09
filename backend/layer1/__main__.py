"""CLI: python -m layer1 FILE [--json out.json] [--overlay dir/]"""
import argparse
import os

from . import extract, overlays
from .model import to_json

ap = argparse.ArgumentParser(prog="python -m layer1")
ap.add_argument("file")
ap.add_argument("--json", help="write the Doc JSON here (default: stdout)")
ap.add_argument("--overlay", help="directory for per-page debug PNGs (PDF only)")
a = ap.parse_args()

doc = extract(a.file)
out = to_json(doc)
if a.json:
    with open(a.json, "w", encoding="utf-8") as f:
        f.write(out)
else:
    print(out)
if a.overlay:
    os.makedirs(a.overlay, exist_ok=True)
    for i, png in enumerate(overlays(a.file, doc), 1):
        with open(os.path.join(a.overlay, f"page{i}.png"), "wb") as f:
            f.write(png)
