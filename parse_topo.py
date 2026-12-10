#!/usr/bin/env python
"""Convert GPS .txt exports to editable, per-profile ERT workbooks."""
from __future__ import annotations

import argparse
from pathlib import Path

from ertlib.topography import export_gps

ROOT = Path(__file__).resolve().parent


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path, help="GPS text files (default: topo/*.txt)")
    parser.add_argument("--project", type=Path, default=ROOT,
                        help="project directory containing topo/ (default: script directory)")
    parser.add_argument("--topo", type=Path, help="override the project's topo/ directory")
    parser.add_argument("--force", action="store_true", help="replace existing edited workbooks")
    args = parser.parse_args(argv)
    args.topo = args.topo or args.project / "topo"
    paths = args.files or sorted(args.topo.glob("*.txt"))
    if not paths:
        parser.error(f"no GPS .txt files found in {args.topo}")
    for path in paths:
        for output in export_gps(path, args.topo, args.force):
            print(output)


if __name__ == "__main__":
    main()
