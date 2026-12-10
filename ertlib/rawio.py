"""Readers for the raw IRIS Instruments files and workbook electrode mapping.

Raw formats (reverse-engineered, validated against rho = K * Vp / I):

* Syscal Pro  ``*.bin`` : header + fixed 304-byte records (little endian).
* Syscal Terra ``*.rpp`` : one 4096-byte block per measurement.

Every reader returns a pandas DataFrame with the common columns

    a, b, m, n   electrode numbers (1-based after workbook mapping).
    vp_mv        potential [mV]
    i_ma         injected current [mA]
    k_file       geometric factor stored by the instrument [m] (flat earth)
    rho_file     apparent resistivity stored by the instrument [Ohm.m]
    dev          instrument deviation/quality [%]
    sp_mv        self potential [mV]   (Pro only, NaN for Terra)
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

IMPORT_VERSION = 4

# --------------------------------------------------------------------------- #
#  Syscal Pro .bin
# --------------------------------------------------------------------------- #
_PRO_REC = 304


def read_pro_bin(path: str | Path, positions: np.ndarray) -> pd.DataFrame:
    raw = Path(path).read_bytes()
    first = re.search(rb"[A-Z]{2,4}\d+[A-Za-z0-9]*", raw)
    if first is None:
        raise ValueError(f"{path}: no sequence name found, unknown .bin layout")
    start = first.start() - 8
    # The first measurement has no sequence name; the first match is record two.
    def measurement_at(offset):
        if offset < 0 or offset + _PRO_REC > len(raw):
            return False
        pos = struct.unpack_from("<4f", raw, offset + 0x4C)
        current = struct.unpack_from("<f", raw, offset + 0x84)[0]
        return (all(np.isfinite(pos)) and all(np.min(np.abs(positions - x)) < 1e-3 for x in pos)
                and len(set(pos)) == 4 and np.isfinite(current) and current > 0)

    while measurement_at(start - _PRO_REC):
        start -= _PRO_REC
    if not measurement_at(start):
        raise ValueError(f"{path}: invalid first measurement record")
    n = 0
    while measurement_at(start + n * _PRO_REC):
        n += 1
    arr = np.frombuffer(raw, np.uint8, n * _PRO_REC, start).reshape(n, _PRO_REC)

    def f(off):
        return np.ascontiguousarray(arr[:, off:off + 4]).view("<f4")[:, 0].astype(float)

    pos = np.c_[f(0x4C), f(0x50), f(0x54), f(0x58)]
    elec = np.abs(pos[:, :, None] - positions[None, None, :]).argmin(axis=2) + 1
    return pd.DataFrame({
        "a": elec[:, 0], "b": elec[:, 1], "m": elec[:, 2], "n": elec[:, 3],
        "vp_mv": f(0x80), "i_ma": f(0x84), "rho_file": f(0x88),
        "dev": f(0x90), "sp_mv": f(0x7C), "k_file": np.nan,
    })


# --------------------------------------------------------------------------- #
#  Syscal Terra .rpp
# --------------------------------------------------------------------------- #
_BLK = 4096


def _electrode_list(blk: bytes) -> list[int]:
    """Electrode numbers stored in the sequence table of a measurement block.

    Table entries are 0x28 bytes apart, flagged with type 2 or 10 followed by
    the electrode number; the table start differs between sequence formats.
    """
    best: list[int] = []
    for o in range(0x100, 0x240, 4):
        e, p = [], o
        while p + 8 < 0x300:
            t, v = struct.unpack_from("<ii", blk, p)
            if t not in (2, 10) or not 1 <= v <= 99999:
                break
            e.append(v)
            p += 0x28
        if len(e) > len(best):
            best = e
    return best


def read_rpp(path: str | Path) -> pd.DataFrame:
    raw = Path(path).read_bytes()
    if not raw or len(raw) % _BLK:
        raise ValueError(f"{path}: expected complete {_BLK}-byte measurement blocks")
    nb = len(raw) // _BLK
    rows = []
    for i in range(nb):
        blk = raw[i * _BLK:(i + 1) * _BLK]
        e = _electrode_list(blk)
        if len(e) == 3:       # pole-dipole: A, M, N ; B is the remote electrode
            a, m, n = e
            b = 0
        elif len(e) == 4:
            a, b, m, n = e
        else:
            raise ValueError(f"{path}: invalid electrode table in measurement block {i + 1}")
        sp, vp, cur, k, rho, dev = (struct.unpack_from("<d", blk, o)[0]
                                    for o in (0x260, 0x268, 0x270, 0x320, 0x328, 0x330))
        rows.append((a, b, m, n, vp / 1e3, cur / 1e3, k, rho, dev, sp / 1e3))
    df = pd.DataFrame(rows, columns=["a", "b", "m", "n", "vp_mv", "i_ma", "k_file",
                                      "rho_file", "dev", "sp_mv"])
    return df


# --------------------------------------------------------------------------- #
#  Survey metadata comes from the editable GPS workbook
# --------------------------------------------------------------------------- #
ARRAY_NAMES = {"DD": "Dipole-Dipole", "WSN": "Wenner-Schlumberger",
               "WSR": "Wenner-Schlumberger + Reciprocal"}


@dataclass
class Survey:
    key: str
    path: Path
    array: str
    project: str
    place: str
    client: str
    spacing: float
    electrodes: int
    orientation: str
    topo_path: Path

    @property
    def title(self) -> str:
        return f"{ARRAY_NAMES[self.array]} - {self.place} - {self.client}"

    @property
    def short(self) -> str:
        return f"{self.array} | {self.spacing:g} m | {self.electrodes} electrodes"


def read_survey(s: Survey, topo: Topo) -> pd.DataFrame:
    if s.path.suffix.lower() == ".bin":
        return read_pro_bin(s.path, topo.raw_position_m)
    df = read_rpp(s.path)
    lookup = {int(raw): i + 1 for i, raw in enumerate(topo.raw_electrode)}
    for column in ("a", "b", "m", "n"):
        values = df[column].map(lookup)
        if values.isna().any():
            missing = sorted(set(df.loc[values.isna(), column]))
            raise ValueError(f"{s.path}: {column} contains raw electrodes absent from {s.topo_path.name}: {missing[:10]}")
        df[column] = values.astype(int)
    return df


# --------------------------------------------------------------------------- #
#  GNSS topography (LV95)
# --------------------------------------------------------------------------- #
@dataclass
class Topo:
    elec_e: np.ndarray       # LV95 easting  (Y in the Leica export)
    elec_n: np.ndarray       # LV95 northing (X in the Leica export)
    elec_z: np.ndarray       # elevation [m a.s.l.]
    remote: dict             # name -> (E, N, Z)
    raw_electrode: np.ndarray | None = None
    raw_position_m: np.ndarray | None = None
    electrode_id: np.ndarray | None = None

    @property
    def x(self) -> np.ndarray:
        """Cumulative horizontal distance, retaining nonuniform spacing."""
        return np.r_[0.0, np.cumsum(np.hypot(np.diff(self.elec_e), np.diff(self.elec_n)))]

    def _fit(self):
        delta = np.array([self.elec_e[-1] - self.elec_e[0], self.elec_n[-1] - self.elec_n[0]])
        return delta / np.linalg.norm(delta)

    @property
    def azimuth(self) -> float:
        """Azimuth of the profile (E1 -> last electrode) in degrees from north."""
        u = self._fit()
        return float(np.degrees(np.arctan2(u[0], u[1])) % 360)

    def remote_xz(self, name: str) -> tuple[float, float, float]:
        """Remote electrode placed on the profile axis (2D approximation).

        The remote electrode is put on the axis extension at the same
        horizontal distance as in the field, on the side of the nearest end
        electrode.  Returns (x, z, true_distance).
        """
        e, n, z = self.remote[name]
        d1 = np.hypot(e - self.elec_e[0], n - self.elec_n[0])
        d_last = np.hypot(e - self.elec_e[-1], n - self.elec_n[-1])
        x = self.x
        if d1 <= d_last:
            return float(x[0] - d1), float(z), float(d1)
        return float(x[-1] + d_last), float(z), float(d_last)


