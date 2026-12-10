# ERT 2D batch processing

Batch import, inversion, and plotting of Syscal `.rpp` and `.bin` surveys with pyGIMLi. Supported arrays are Wenner–Schlumberger normal (`wsn`), Wenner–Schlumberger reciprocal (`wsr`), and dipole–dipole (`dd`). Each survey uses an editable GPS workbook. The figures are saved as a survey page and a landscape inversion planche.

## Start a project

1. Install Python dependencies:

   ```powershell
   python -m pip install -r requirements.txt
   ```

2. Put the raw `.rpp` or `.bin` files in `data/` (or `topo/`). Put GPS `.txt` exports in `topo/`. Both folders exist in a fresh clone and their contents stay local to that project.
3. Convert the GPS exports to editable workbooks:

   ```powershell
   python parse_topo.py
   ```

   One `.xlsx` is created per detected profile. Existing workbooks are kept so manual edits are not lost. Use `python parse_topo.py --force` only to regenerate them. You can also pass specific `.txt` paths to the parser.
4. Open each workbook in `topo/`. On **Survey**, set `raw_file` to the matching `.rpp` or `.bin` filename (or its stem), verify `array` (`wsn`, `wsr`, or `dd`) and `spacing_m`, and edit the displayed project information. For a text export containing several profiles, `raw_file` is initially blank and must be filled in. On **Electrodes**, review and correct electrode IDs, raw mappings, and coordinates.
5. Run the batch:

   ```powershell
   python run_batch.py
   ```

The raw filename can be arbitrary. A numeric prefix such as `26187_MUNCH_Champéry_wsn_2m_48_NS` suggests project `26187 MUNCH` and place `Champéry`. Other names following `PROJECT-PLACE-CLIENT_array_spacing_count_orientation` use those parts as suggestions. The edited workbook controls processing; blank project fields fall back to suggestions from the raw filename. `run_batch.py` reads every `.xlsx` in `topo/` and locates its raw file in `data/` or `topo/`.

To switch projects without mixing workbooks, raw data, or results, keep each project's `data/` and `topo/` in its own directory and run both commands with the same path:

```powershell
python parse_topo.py --project 'C:\path\to\project'
python run_batch.py --project 'C:\path\to\project'
```

Results are written to that project's `output/`. `--data`, `--topo`, and `--out` can override individual directories. `--only` selects workbooks by filename before loading them, so an unrelated workbook with an outdated `raw_file` does not block a selected survey. Keep `Survey!C7` (`raw_file`) aligned with the actual raw filename; the program lists available raw files when it cannot find a match. A filename's electrode count is only a label: inspect the measurements and electrode mapping before changing that count.

## Workbook columns

`Electrodes` has one row per electrode:

| Column | Meaning |
| --- | --- |
| `electrode_id` | Profile numbering used for ordering and plot labels, such as 1001–1096 or 3025–3072. |
| `raw_electrode` | Electrode number encoded in an `.rpp` file. |
| `raw_position_m` | Nominal electrode position used to match `.bin` measurements and check geometry. |
| `easting_m`, `northing_m`, `elevation_m` | GPS coordinates and height in metres. |
| `source_name` | Original GPS point label for reference. |

The parser recognizes profile prefixes such as 1001/2001, repeated plain numbering, and named prefixes. It estimates spacing from GPS coordinates unless the text filename contains a spacing token such as `_5m_`. Check the workbook before inversion, especially where field naming differs or numbering starts partway through a profile. Rows are sorted by `electrode_id` during import; electrode IDs and raw mappings must be unique, coordinates finite, and the profile must contain at least four electrodes.

## Commands and results

```powershell
python run_batch.py --stage invert           # update inversions only
python run_batch.py --stage plots --eng      # redraw figures in English
python run_batch.py --fr                     # French figure labels (default)
python run_batch.py --only profile_token     # select matching survey names
python run_batch.py --force                  # recompute saved inversions
python run_batch.py --robust=true --blocky=true --lambda=20
python run_batch.py --inversion-test         # four model styles and lambda sweep
python run_batch.py --prior prior.json       # optional global resistivity bounds
python run_batch.py --data PATH --topo PATH --out PATH
python run_batch.py --project PATH
python -m unittest discover -s tests -v
```

`--robust` and `--blocky` default to `false`; `--lambda` defaults to `20` and must be a positive integer. Changed settings invalidate the saved inversion. The optional `prior.json` has the form `{"resistivity_min_ohm_m": 10, "resistivity_max_ohm_m": 2000}`. These are global bounds on the inverted resistivity, not spatially located borehole or structural constraints. Omit `--prior` for no prior bounds. Inversion test mode runs all four robust/blocky combinations at the selected lambda, plus a three-value lambda sweep for the selected combination. It writes `comparison.png`, `lambda.png`, and separate result files under `output/inversion_tests/<survey>/` without replacing the normal inversion result.

Results go to `output/results/` (`.npz` inversion data), `output/1_surveys/` (survey figures), and `output/2_planche/` (landscape inversion figures). Orthophoto tiles from the swisstopo service are cached in `output/basemap_cache/` when available; plotting has an offline map fallback. The output folder is generated and ignored by Git.

The repository keeps code, dependencies, tests, and empty `data/` and `topo/` folders. `.gitignore` excludes project inputs, edited workbooks, inversions, figures, and local Python caches. If survey files are already tracked in an existing Git repository, `.gitignore` alone does not remove them from its index; untrack those files in that repository before pushing.
