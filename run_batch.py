#!/usr/bin/env python
"""Invert Syscal surveys using edited GPS workbooks in topo/."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

from ertlib.topography import read_workbook
from ertlib import rawio

ROOT = Path(__file__).resolve().parent


def current_result(survey, directory, params=None):
    path = directory / f"{survey.key}.npz"
    dependencies = (survey.path, survey.topo_path, ROOT / "ertlib" / "rawio.py",
                    ROOT / "ertlib" / "topography.py", ROOT / "ertlib" / "process.py")
    if not path.is_file() or path.stat().st_mtime < max(p.stat().st_mtime for p in dependencies):
        return False
    try:
        with np.load(path, allow_pickle=True) as result:
            meta = result["meta"][0]
            return (meta["import_version"] == rawio.IMPORT_VERSION
                    and (params is None or meta.get("params") == vars(params)))
    except (OSError, ValueError, KeyError, EOFError):
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=ROOT,
                        help="project directory containing data/, topo/, and output/")
    parser.add_argument("--data", type=Path, help="override the project's raw survey directory")
    parser.add_argument("--topo", type=Path, help="override the project's GPS workbook directory")
    parser.add_argument("--out", type=Path, help="override the project's output directory")
    parser.add_argument("--stage", choices=("all", "invert", "plots"), default="all")
    language = parser.add_mutually_exclusive_group()
    language.add_argument("--fr", dest="lang", action="store_const", const="fr",
                          help="French figure labels (default)")
    language.add_argument("--eng", dest="lang", action="store_const", const="eng",
                          help="English figure labels")
    parser.set_defaults(lang="fr")
    parser.add_argument("--only", nargs="*", help="survey name substrings")
    parser.add_argument("--force", action="store_true", help="recompute saved inversions")
    parser.add_argument("--inversion-test", action="store_true",
                        help="compare robust/blocky settings and a lambda sweep")
    parser.add_argument("--robust", choices=("true", "false"), default="false")
    parser.add_argument("--blocky", choices=("true", "false"), default="false")
    parser.add_argument("--lambda", dest="lam", type=int, default=20)
    parser.add_argument("--prior", type=Path,
                        help="JSON file with resistivity_min_ohm_m and resistivity_max_ohm_m")
    args = parser.parse_args(argv)
    args.data = args.data or args.project / "data"
    args.topo = args.topo or args.project / "topo"
    args.out = args.out or args.project / "output"
    if args.lam <= 0:
        parser.error("--lambda must be a positive integer")
    if args.inversion_test and args.stage == "plots":
        parser.error("--inversion-test needs an inversion stage")
    limits = None
    if args.prior:
        try:
            prior = json.loads(args.prior.read_text(encoding="utf-8-sig"))
            limits = (float(prior["resistivity_min_ohm_m"]),
                      float(prior["resistivity_max_ohm_m"]))
            if not (np.isfinite(limits).all() and 0 < limits[0] < limits[1]):
                raise ValueError("bounds must be finite, positive, and increasing")
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.error(f"invalid --prior file: {error}")

    workbooks = [path for path in sorted(args.topo.glob("*.xlsx"))
                 if not path.name.startswith("~$")]
    if args.only:
        workbooks = [path for path in workbooks
                     if any(token.lower() in path.stem.lower() for token in args.only)]
    if not workbooks:
        parser.error(f"no matching GPS .xlsx workbooks found in {args.topo}; run python parse_topo.py first")
    entries = []
    for path in workbooks:
        try:
            entries.append(read_workbook(path, args.data, args.topo))
        except (OSError, ValueError, KeyError) as error:
            parser.error(str(error))
    if len({s.path.resolve() for s, _ in entries}) != len(entries):
        parser.error("more than one GPS workbook refers to the same raw survey")

    from ertlib.process import Params
    params = Params(lam=args.lam, robust=args.robust == "true",
                    blocky=args.blocky == "true", limits=limits)

    results_dir = args.out / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    failures = []
    if args.inversion_test:
        from ertlib.process import invert_survey
        from ertlib import plots

        for survey, topo in entries:
            test_dir = args.out / "inversion_tests" / survey.key
            cases = {(robust, blocky, args.lam) for robust in (False, True)
                     for blocky in (False, True)}
            cases.update((params.robust, params.blocky, lam)
                         for lam in {max(1, args.lam // 4), args.lam, args.lam * 4})
            results = {}
            for robust, blocky, lam in sorted(cases):
                setting = replace(params, robust=robust, blocky=blocky, lam=lam)
                directory = test_dir / f"robust_{int(robust)}_blocky_{int(blocky)}_lambda_{lam}"
                directory.mkdir(parents=True, exist_ok=True)
                try:
                    if not current_result(survey, directory, setting) or args.force:
                        invert_survey(survey, topo, setting, directory)
                    results[(robust, blocky, lam)] = plots.load_result(survey, directory)
                    print(f"tested {survey.key}: robust={robust} blocky={blocky} lambda={lam}", flush=True)
                except Exception as error:
                    failures.append(survey.key)
                    print(f"FAILED test {survey.key} {setting}: {error}", file=sys.stderr, flush=True)
            if len(results) == len(cases):
                plots.inversion_test_page(results, topo, args.lam, test_dir / "comparison.png")
                plots.lambda_test_page(results, params.robust, params.blocky,
                                       test_dir / "lambda.png")
                print(f"test plots {test_dir}", flush=True)
        return int(bool(failures))

    if args.stage in ("all", "invert"):
        from ertlib.process import invert_survey

        for survey, topo in entries:
            if current_result(survey, results_dir, params) and not args.force:
                print(f"cached {survey.key}", flush=True)
                continue
            try:
                result = invert_survey(survey, topo, params, results_dir)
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
        ready = [(s, t) for s, t in entries if current_result(s, results_dir,
                 None if args.stage == "plots" else params)]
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
