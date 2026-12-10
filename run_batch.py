#!/usr/bin/env python
"""Invert Syscal surveys using edited GPS workbooks in topo/."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from ertlib.topography import read_workbook
from ertlib import rawio

ROOT = Path(__file__).resolve().parent


def current_result(survey, directory):
    path = directory / f"{survey.key}.npz"
    dependencies = (survey.path, survey.topo_path, ROOT / "ertlib" / "rawio.py",
                    ROOT / "ertlib" / "topography.py", ROOT / "ertlib" / "process.py")
    if not path.is_file() or path.stat().st_mtime < max(p.stat().st_mtime for p in dependencies):
        return False
    try:
        with np.load(path, allow_pickle=True) as result:
            return result["meta"][0]["import_version"] == rawio.IMPORT_VERSION
    except (OSError, ValueError, KeyError, EOFError):
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data", help="raw survey directory")
    parser.add_argument("--topo", type=Path, default=ROOT / "topo", help="edited GPS workbook directory")
    parser.add_argument("--out", type=Path, default=ROOT / "output")
    parser.add_argument("--stage", choices=("all", "invert", "plots"), default="all")
    language = parser.add_mutually_exclusive_group()
    language.add_argument("--fr", dest="lang", action="store_const", const="fr",
                          help="French figure labels (default)")
    language.add_argument("--eng", dest="lang", action="store_const", const="eng",
                          help="English figure labels")
    parser.set_defaults(lang="fr")
    parser.add_argument("--only", nargs="*", help="survey name substrings")
    parser.add_argument("--force", action="store_true", help="recompute saved inversions")
    args = parser.parse_args(argv)

    entries = [read_workbook(path, args.data, args.topo) for path in sorted(args.topo.glob("*.xlsx"))
               if not path.name.startswith("~$")]
    if args.only:
        entries = [(s, t) for s, t in entries if any(token.lower() in s.key.lower() for token in args.only)]
    if not entries:
        parser.error(f"no GPS .xlsx workbooks found in {args.topo}; run python parse_topo.py first")
    if len({s.path.resolve() for s, _ in entries}) != len(entries):
        parser.error("more than one GPS workbook refers to the same raw survey")

    results_dir = args.out / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    failures = []
    if args.stage in ("all", "invert"):
        from ertlib.process import Params, invert_survey

        for survey, topo in entries:
            if current_result(survey, results_dir) and not args.force:
                print(f"cached {survey.key}", flush=True)
                continue
            try:
                result = invert_survey(survey, topo, Params(), results_dir)
                print(f"inverted {survey.key}: chi2={result['chi2']:.2f}", flush=True)
            except Exception as error:
                failures.append(survey.key)
                print(f"FAILED {survey.key}: {error}", file=sys.stderr, flush=True)

    if args.stage in ("all", "plots"):
        from ertlib import plots

        figures_dir = args.out / "1_surveys"
        figures_dir.mkdir(parents=True, exist_ok=True)
        planches_dir = args.out / "2_planche"
        planches_dir.mkdir(parents=True, exist_ok=True)
        ready = [(s, t) for s, t in entries if current_result(s, results_dir)]
        if ready:
            loaded = [(plots.load_result(s, results_dir), t) for s, t in ready]
            values = np.concatenate([r.rho_grid[np.isfinite(r.rho_grid) & (r.rho_grid > 0)] for r, _ in loaded])
            lo, hi = np.percentile(values, [2, 98])
            if hi <= lo:
                hi = lo * 1.01
            for result, topo in loaded:
                try:
                    path = figures_dir / f"{result.key}.png"
                    plots.survey_page(result, topo, (lo, hi), path, lang=args.lang)
                    print(f"figure {path}", flush=True)
                    planche = planches_dir / f"{result.key}.png"
                    plots.planche_page(result, topo, (lo, hi), planche, lang=args.lang)
                    print(f"planche {planche}", flush=True)
                except Exception as error:
                    failures.append(result.key)
                    print(f"FAILED figure {result.key}: {error}", file=sys.stderr, flush=True)
        else:
            print("no current inversions available for plotting", file=sys.stderr)
            return 1
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
