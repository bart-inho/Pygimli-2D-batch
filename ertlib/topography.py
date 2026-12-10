"""Editable GPS workbook boundary for ERT processing."""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from .rawio import Survey, Topo

FIELDS = ("electrode_id", "raw_electrode", "raw_position_m",
          "easting_m", "northing_m", "elevation_m", "source_name")
ARRAYS = {"wsn", "wsr", "dd"}


def parse_gps(path: Path) -> dict[str, list[tuple[str, float, float, float]]]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin1")
    text = text.split("Koordinatenverzeichnis (Zusammenfassung)")[-1]
    groups = defaultdict(list)
    plain_profile = 1
    previous_plain = None
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.split("¦")] if "¦" in line else line.split()
        if len(cells) < 4:
            continue
        label = cells[0]
        if label.upper().startswith("EI"):
            continue
        try:
            east, north, elev = map(float, cells[2:5] if "¦" in line else cells[1:4])
        except (ValueError, IndexError):
            continue
        if not np.isfinite([east, north, elev]).all():
            continue
        number = re.search(r"(\d+)$", label)
        if label.isdigit():
            value = int(label)
            if value >= 1000:
                group = str(value // 1000)
            else:
                if previous_plain is not None and value <= previous_plain:
                    plain_profile += 1
                group = f"plain_{plain_profile}"
                previous_plain = value
        elif number and label[:number.start()].strip("-_ "):
            group = label[:number.start()].strip("-_ ")
        else:
            group = "1"
        groups[group].append((label, east, north, elev))
    if not groups:
        raise ValueError(f"{path}: no GPS electrode rows found")
    return dict(groups)


def _suggestions(stem: str):
    stem = stem.removesuffix("_topo")
    match = re.search(r"_(wsn|wsr|dd)_", stem, re.IGNORECASE)
    array = match.group(1).lower() if match else ""
    prefix = stem[:match.start()] if match else stem
    parts = [part for part in re.split(r"[-_]", prefix) if part]
    if parts and parts[0].isdigit():
        project = " ".join(parts[:2]) if len(parts) >= 3 else parts[0]
        place = " ".join(parts[2:]) if len(parts) >= 3 else (parts[1] if len(parts) == 2 else "")
        client = ""
    else:
        project, client = (parts[0], parts[-1]) if len(parts) >= 3 else ("", "")
        place = " ".join(parts[1:-1]) if len(parts) >= 3 else ""
    orientation = stem.split("_")[-1] if array else ""
    return stem, array, project, place, client, orientation


def export_gps(path: Path, out_dir: Path, force: bool = False) -> list[Path]:
    groups = parse_gps(path)
    stem, array, project, place, client, orientation = _suggestions(path.stem)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    for group, points in groups.items():
        suffix = "" if len(groups) == 1 else f"_profile_{group}"
        output = out_dir / f"{stem}{suffix}.xlsx"
        if output.exists() and not force:
            outputs.append(output)
            continue
        numbered = []
        for index, (label, east, north, elev) in enumerate(points, 1):
            match = re.search(r"(\d+)$", label)
            raw_id = int(match.group(1)) % 1000 if match else index
            if raw_id == 0:
                raw_id = index
            profile = int(group.removeprefix("plain_")) if group.isdigit() or group.startswith("plain_") else 1
            electrode_id = int(label) if label.isdigit() and int(label) >= 1000 else profile * 1000 + raw_id
            numbered.append((electrode_id, raw_id, east, north, elev, label))
        numbered.sort(key=lambda row: row[0])
        distances = [np.hypot(b[2] - a[2], b[3] - a[3]) for a, b in zip(numbered, numbered[1:])]
        spacing = float(np.median(distances)) if distances else 0
        named_spacing = re.search(r"_(\d+(?:\.\d+)?)m_", path.stem, re.IGNORECASE)
        if named_spacing:
            spacing = float(named_spacing.group(1))
        else:
            rounded = round(spacing * 2) / 2
            spacing = rounded if rounded > 0 and abs(rounded / spacing - 1) < 0.02 else round(spacing, 2)
        if spacing <= 0:
            raise ValueError(f"{path}: profile {group} has no usable electrode spacing")

        book = Workbook()
        meta = book.active
        meta.title = "Survey"
        meta["B2"] = "ERT survey settings"
        meta["B3"] = "Survey"
        settings = [
            ("source_txt", path.name),
            ("profile", group),
            ("raw_file", stem if len(groups) == 1 else ""),
            ("array", array),
            ("spacing_m", spacing),
            ("project", project),
            ("place", place),
            ("client", client),
            ("orientation", orientation),
        ]
        for row, (key, value) in enumerate(settings, 5):
            meta.cell(row, 2, key)
            meta.cell(row, 3, value)
        meta["B16"] = "Edit raw_file and array if needed; edit electrode IDs and mappings on Electrodes."
        meta.column_dimensions["B"].width = 24
        meta.column_dimensions["C"].width = 55
        electrodes = book.create_sheet("Electrodes")
        electrodes.append([*FIELDS])
        first_raw = min(row[1] for row in numbered)
        for electrode_id, raw_id, east, north, elev, label in numbered:
            electrodes.append([electrode_id, raw_id, (raw_id - first_raw) * spacing,
                               east, north, elev, label])
        electrodes.freeze_panes = "A2"
        electrodes.auto_filter.ref = f"A1:G{electrodes.max_row}"
        for col, width in {"A": 18, "B": 18, "C": 20, "D": 20,
                           "E": 20, "F": 20, "G": 24}.items():
            electrodes.column_dimensions[col].width = width
        for sheet, heading in ((meta, "B2:C2"), (electrodes, "A1:G1")):
            for row in sheet[heading]:
                for cell in row:
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill("solid", fgColor="233B50")
            sheet.sheet_view.showGridLines = False
        for row in electrodes.iter_rows(min_row=2, max_col=3):
            for cell in row:
                cell.fill = PatternFill("solid", fgColor="FFF2CC")
        book.save(output)
        outputs.append(output)
    return outputs


def read_workbook(path: Path, data_dir: Path, topo_dir: Path) -> tuple[Survey, Topo]:
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        meta = {str(key): value for key, value in book["Survey"].iter_rows(
            min_row=5, max_row=13, min_col=2, max_col=3, values_only=True) if key}
        sheet = book["Electrodes"]
        headings = [cell.value for cell in sheet[1]]
        if headings[:len(FIELDS)] != list(FIELDS):
            raise ValueError("Electrodes sheet has changed column names")
        rows = [dict(zip(FIELDS, row)) for row in sheet.iter_rows(min_row=2, max_col=len(FIELDS), values_only=True)
                if any(value is not None for value in row)]
    finally:
        book.close()
    if len(rows) < 4:
        raise ValueError(f"{path}: at least four electrodes are needed")
    for field in FIELDS[:-1]:
        if any(row[field] is None for row in rows):
            raise ValueError(f"{path}: blank {field} in electrode table")
    for field in ("electrode_id", "raw_electrode"):
        values = [row[field] for row in rows]
        if any(not isinstance(value, (int, float)) or value != int(value) or value <= 0 for value in values):
            raise ValueError(f"{path}: {field} must contain positive integers")
        if len(set(values)) != len(values):
            raise ValueError(f"{path}: duplicate {field}")
    rows.sort(key=lambda row: row["electrode_id"])
    coords = np.array([[row[field] for field in ("easting_m", "northing_m", "elevation_m", "raw_position_m")]
                       for row in rows], dtype=float)
    if not np.isfinite(coords).all():
        raise ValueError(f"{path}: nonfinite coordinate or raw position")
    if len(set(coords[:, 3])) != len(rows):
        raise ValueError(f"{path}: duplicate raw_position_m")
    spacing = float(meta.get("spacing_m") or 0)
    if not np.isfinite(spacing) or spacing <= 0:
        raise ValueError(f"{path}: Survey spacing_m must be positive")
    array = str(meta.get("array") or "").lower()
    if array not in ARRAYS:
        raise ValueError(f"{path}: Survey array must be wsn, wsr, or dd")
    raw_name = str(meta.get("raw_file") or "").strip()
    if not raw_name:
        raise ValueError(f"{path}: fill Survey raw_file with a .rpp or .bin filename")
    directories = {data_dir.resolve(), topo_dir.resolve()}
    candidates = [p for directory in directories if directory.is_dir()
                  for p in directory.iterdir() if p.suffix.lower() in (".rpp", ".bin")
                  and (p.name.lower() == raw_name.lower() or p.stem.lower() == raw_name.lower())]
    if len(candidates) != 1:
        available = sorted(p.name for directory in directories if directory.is_dir()
                           for p in directory.iterdir() if p.suffix.lower() in (".rpp", ".bin"))
        raise ValueError(f"{path}: raw_file {raw_name!r} matched {len(candidates)} raw files; "
                         f"available: {', '.join(available) or '(none)'}. "
                         "Set Survey raw_file to the exact filename.")
    raw_path = candidates[0]
    _, _, suggested_project, suggested_place, suggested_client, suggested_orientation = _suggestions(raw_path.stem)
    topo = Topo(coords[:, 0], coords[:, 1], coords[:, 2], {},
                np.array([int(row["raw_electrode"]) for row in rows]),
                coords[:, 3], np.array([int(row["electrode_id"]) for row in rows]))
    if np.any(np.diff(topo.x) <= 0):
        raise ValueError(f"{path}: duplicate GPS positions in electrode order")
    survey = Survey(raw_path.stem, raw_path, array.upper(), str(meta.get("project") or suggested_project),
                    str(meta.get("place") or suggested_place), str(meta.get("client") or suggested_client), spacing,
                    len(rows), str(meta.get("orientation") or suggested_orientation), path)
    return survey, topo
