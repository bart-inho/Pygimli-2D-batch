"""Quality control, meshing and pyGIMLi inversion of one survey.

The same inversion settings are used for every survey so that the results are
directly comparable (see ``Params``).  Results are written to one ``.npz`` per
survey: everything the plotting code needs (data, response, section on a
regular grid, coverage, statistics).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np
import pandas as pd
import pygimli as pg
import pygimli.meshtools as mt
from pygimli.physics import ert

from . import rawio as R


# --------------------------------------------------------------------------- #
#  Settings shared by every inversion
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Params:
    # quality control
    max_dev: float = 5.0          # % instrument deviation
    rho_min: float = 5.0          # Ohm.m   plausible apparent resistivity window
    rho_max: float = 5000.0
    # error model (same for all hardware)
    rel_err: float = 0.03         # 3 %
    abs_u_err: float = 1e-4       # 0.1 mV absolute floor  (needs u = R*I)
    # inversion
    lam: int = 20                 # regularisation
    z_weight: float = 0.7         # mild preference for horizontal structures
    max_iter: int = 8
    robust: bool = False          # IRLS (L1) data weighting against outliers
    blocky: bool = False          # IRLS (L1) model roughness for sharp contacts
    limits: tuple[float, float] | None = None  # optional prior resistivity bounds
    # mesh
    para_dx: float = 0.5          # 1 extra node between electrodes -> 2.5 m surface cells
    para_depth: float = 90.0      # m below lowest electrode
    para_max_cell: float = 80.0   # m^2 maximum cell area in the parameter domain
    quality: float = 33.5
    # common regular grid used for plots/comparison
    grid_dx: float = 1.0
    grid_dz: float = 1.0


# --------------------------------------------------------------------------- #
#  Data preparation
# --------------------------------------------------------------------------- #
def nominal_k(a, b, m, n, x_nom, remote=False):
    """Flat-earth geometric factor with nominal electrode positions (signed)."""
    xa, xm, xn = x_nom[a - 1], x_nom[m - 1], x_nom[n - 1]
    with np.errstate(divide="ignore", invalid="ignore"):
        if remote:   # pole-dipole, B at infinity
            return 2 * np.pi / (1 / np.abs(xa - xm) - 1 / np.abs(xa - xn))
        xb = x_nom[b - 1]
        return 2 * np.pi / (1 / np.abs(xa - xm) - 1 / np.abs(xb - xm)
                            - 1 / np.abs(xa - xn) + 1 / np.abs(xb - xn))


def prepare(df: pd.DataFrame, prm: Params, x_nom: np.ndarray) -> pd.DataFrame:
    """Add R (Ohm), flags and QC reason; nothing is dropped here."""
    df = df.copy()
    xn = np.asarray(x_nom, float)
    electrodes = len(xn)
    ids = df[["a", "b", "m", "n"]].to_numpy()
    valid_ids = np.all(np.isfinite(ids) & (ids == np.rint(ids)), axis=1)
    valid_ids &= np.all((ids >= 1) & (ids <= electrodes), axis=1)
    safe = np.clip(np.where(np.isfinite(ids), ids, 1).astype(int), 1, electrodes)
    df["k_nom"] = nominal_k(safe[:, 0], safe[:, 1], safe[:, 2], safe[:, 3], xn)
    with np.errstate(divide="ignore", invalid="ignore"):
        df["r"] = df.vp_mv / df.i_ma
    df["rhoa_file"] = df.rho_file

    reason = np.full(len(df), "", dtype=object)

    def flag(mask, text):
        nonlocal reason
        new = mask & (reason == "")
        reason[new] = text

    flag(~valid_ids, "invalid electrode")
    flag(~np.isfinite(df.rho_file) | ~np.isfinite(df.r) | ~np.isfinite(df.k_nom)
         | ~np.isfinite(df.dev), "non-finite")
    flag(df.i_ma <= 0, "current <= 0")
    flag(~np.isclose(df.rho_file, df.k_nom * df.r, rtol=0.01, atol=0.01), "voltage/resistivity mismatch")
    flag(df.rho_file <= 0, "rho <= 0")
    flag(df.dev > prm.max_dev, f"dev > {prm.max_dev:g}%")
    flag((df.rho_file < prm.rho_min) | (df.rho_file > prm.rho_max), "rho out of window")
    # identical electrodes in a quadrupole
    flag(np.array([len(set(row)) != len(row) for row in ids]), "duplicate electrode")
    df["reject"] = reason
    return df


# --------------------------------------------------------------------------- #
#  Mesh
# --------------------------------------------------------------------------- #
def build_mesh(x, z, prm: Params, remote_xz=None):
    """Parameter mesh with real surface topography.

    ``remote_xz`` = (x, z) of a remote electrode that must be a mesh node.
    Cell sizes grow quickly away from the electrodes (quality mesh generator).
    """
    x = np.asarray(x, float)
    z = np.asarray(z, float)
    n = len(x)
    es = np.median(np.diff(x))
    pb = 2 * es                                   # lateral margin of para domain
    depth = prm.para_depth
    zbot = min(z[0], z[-1]) - depth
    x0, x1 = x[0] - pb, x[-1] + pb

    L = x[-1] - x[0]
    bound = 4 * L
    if remote_xz is not None:
        bound = max(bound, 2.5 * abs(remote_xz[0] - (x[0] if remote_xz[0] < x[0] else x[-1])) + 2000)
    xl, xr = x0 - bound, x1 + bound
    zb = zbot - bound

    poly = pg.Mesh(dim=2, isGeometry=True)
    # para domain (marker 2) inside world (marker 1)
    n_p = [poly.createNode([x0, z[0]]), poly.createNode([x0, zbot]),
           poly.createNode([x1, zbot]), poly.createNode([x1, z[-1]])]
    poly.createEdge(n_p[0], n_p[1], 1)
    poly.createEdge(n_p[1], n_p[2], 1)
    poly.createEdge(n_p[2], n_p[3], 1)
    nl = poly.createNode([xl, z[0]])
    nr = poly.createNode([xr, z[-1]])
    nbl = poly.createNode([xl, zb])
    nbr = poly.createNode([xr, zb])
    poly.createEdge(nl, nbl, pg.core.MARKER_BOUND_MIXED)
    poly.createEdge(nbl, nbr, pg.core.MARKER_BOUND_MIXED)
    poly.createEdge(nbr, nr, pg.core.MARKER_BOUND_MIXED)
    poly.addRegionMarker([x0 + 1e-3, zbot + 1e-3], 2, prm.para_max_cell)
    poly.addRegionMarker([xl + 1e-3, zb + 1e-3], 1, 0)

    # surface nodes: sensors, refinement nodes between them, para-domain corners
    surface = [(x0, z[0], "corner")]
    for i in range(n):
        if i > 0:
            surface.append((x[i] - (x[i] - x[i - 1]) * prm.para_dx, None, "aux"))
        surface.append((x[i], z[i], "sensor"))
        if i < n - 1:
            surface.append((x[i] + (x[i + 1] - x[i]) * prm.para_dx, None, "aux"))
    surface.append((x1, z[-1], "corner"))
    surface = [(sx, np.interp(sx, x, z) if sz is None else sz, k) for sx, sz, k in surface]
    if remote_xz is not None:
        surface.append((remote_xz[0], remote_xz[1], "remote"))
    surface.append((xl, z[0], "end"))
    surface.append((xr, z[-1], "end"))
    surface.sort(key=lambda t: t[0])
    # drop duplicated x
    uniq, last = [], None
    for s in surface:
        if last is not None and abs(s[0] - last) < 1e-6:
            continue
        uniq.append(s)
        last = s[0]
    nodes = []
    for sx, sz, kind in uniq:
        if kind in ("sensor", "remote"):
            nodes.append(poly.createNode([sx, sz], pg.core.MARKER_NODE_SENSOR))
        elif kind == "end":
            nodes.append(nl if sx == xl else nr)
        elif kind == "corner":
            nodes.append(n_p[0] if abs(sx - x0) < 1e-9 else n_p[3])
        else:
            nodes.append(poly.createNode([sx, sz]))
    for i in range(len(nodes) - 1):
        poly.createEdge(nodes[i], nodes[i + 1], pg.core.MARKER_BOUND_HOMOGEN_NEUMANN)
    mesh = mt.createMesh(poly, quality=prm.quality, smooth=(1, 10))
    return mesh


# --------------------------------------------------------------------------- #
#  Inversion
# --------------------------------------------------------------------------- #
def make_container(df: pd.DataFrame, x, z, remote_xz=None) -> pg.DataContainerERT:
    data = pg.DataContainerERT()
    for xi, zi in zip(x, z):
        data.createSensor([float(xi), 0.0, float(zi)])
    rem = None
    if remote_xz is not None:
        rem = data.createSensor([float(remote_xz[0]), 0.0, float(remote_xz[1])])
    data.resize(len(df))
    data["a"] = df.a.values.astype(float) - 1
    data["m"] = df.m.values.astype(float) - 1
    data["n"] = df.n.values.astype(float) - 1
    data["b"] = (df.b.values.astype(float) - 1) if rem is None else np.full(len(df), float(rem))
    data["i"] = df.i_ma.values / 1e3
    data["r"] = df.r.values
    data["valid"] = 1
    return data


def invert_survey(s: R.Survey, topo: R.Topo, prm: Params, out_dir: Path, verbose=False) -> dict:
    t0 = time.time()
    raw = R.read_survey(s, topo)
    df = prepare(raw, prm, topo.raw_position_m)
    keep = df[df.reject == ""].reset_index(drop=True)
    if keep.empty:
        raise ValueError(f"{s.key}: no valid measurements after quality control")

    x, z = topo.x, topo.elec_z
    remote_xz, remote_dist = None, None

    mesh = build_mesh(x, z, prm, remote_xz)
    data = make_container(keep, x, z, remote_xz)

    # topography-aware numerical geometric factors on the inversion mesh
    k = ert.createGeometricFactors(data, mesh=mesh, numerical=True)
    data["k"] = k
    data["rhoa"] = data["k"] * data["r"]
    bad = ~np.isfinite(data["rhoa"]) | (np.asarray(data["rhoa"]) <= 0)
    if bad.any():                                  # e.g. sign mismatch -> reject
        data["valid"] = (~bad).astype(float)
        data.removeInvalid()
        keep = keep[~bad].reset_index(drop=True)
    if keep.empty:
        raise ValueError(f"{s.key}: no valid measurements after geometric-factor check")
    data["u"] = data["r"] * data["i"]
    data["err"] = ert.estimateError(data, relativeError=prm.rel_err,
                                    absoluteUError=prm.abs_u_err)

    mgr = ert.ERTManager(verbose=verbose)
    # paraDomain is the marker==2 region
    model = mgr.invert(data, mesh=mesh, lam=prm.lam, zWeight=prm.z_weight,
                       maxIter=prm.max_iter, robustData=prm.robust,
                       blockyModel=prm.blocky,
                       **({"limits": prm.limits} if prm.limits else {}),
                       verbose=verbose, startModel=float(np.median(data["rhoa"])))
    para = mgr.paraDomain
    cov = mgr.coverage()
    resp = np.asarray(mgr.inv.response)
    rhoa_obs = np.asarray(data["rhoa"])
    rhoa_pred = resp                                  # the manager's response is already apparent resistivity
    err = np.asarray(data["err"])
    chi2 = float(mgr.inv.chi2())
    rms_pct = float(np.sqrt(np.mean(((rhoa_obs - rhoa_pred) / rhoa_obs) ** 2)) * 100)

    # regular grid for plotting / comparison
    gx = np.arange(x[0] - 2 * s.spacing, x[-1] + 2 * s.spacing + 1e-9, prm.grid_dx)
    zmax = z.max() + 1
    zmin = min(z[0], z[-1]) - prm.para_depth
    gz = np.arange(np.floor(zmin), np.ceil(zmax) + 1e-9, prm.grid_dz)
    X, Z = np.meshgrid(gx, gz)
    pos = np.c_[X.ravel(), Z.ravel()]
    mod_vec = np.asarray(model)
    rho_grid = _interp(para, mod_vec, pos).reshape(X.shape)
    cov_grid = _interp(para, np.asarray(cov), pos).reshape(X.shape)

    topo_line = np.interp(gx, x, z)
    below = Z < topo_line[None, :]                   # inside the ground
    rho_grid = np.where(below, rho_grid, np.nan)
    cov_grid = np.where(below, cov_grid, np.nan)

    rej = df[df.reject != ""].reject.value_counts().to_dict()
    result = dict(
        key=s.key, import_version=R.IMPORT_VERSION, n_raw=len(df), n_used=len(keep), reject=rej,
        chi2=chi2, rms_pct=rms_pct, n_iter=int(mgr.inv.iter) if hasattr(mgr.inv, "iter") else -1,
        fit_ok=bool(np.isfinite(chi2) and chi2 <= 1.0),
        runtime=time.time() - t0, remote_dist=remote_dist,
        k_ratio_median=float(np.median(np.asarray(data["k"]) / keep.k_nom.values)),
        params=asdict(prm),
    )
    np.savez_compressed(
        out_dir / f"{s.key}.npz",
        meta=np.array([result], dtype=object),
        gx=gx, gz=gz, rho_grid=rho_grid.astype(np.float32), cov_grid=cov_grid.astype(np.float32),
        elec_x=x, elec_z=z, electrode_id=topo.electrode_id,
        remote_xz=np.array(remote_xz if remote_xz else [np.nan, np.nan]),
        a=keep.a.values, b=keep.b.values, m=keep.m.values, n=keep.n.values,
        rhoa_obs=rhoa_obs, rhoa_pred=rhoa_pred, err=err, k=np.asarray(data["k"]),
        i_ma=keep.i_ma.values, vp_mv=keep.vp_mv.values, dev=keep.dev.values,
        raw=df[["a", "b", "m", "n", "rho_file", "dev", "i_ma", "vp_mv", "r", "k_nom"]].to_records(index=False),
        reject=df.reject.values.astype(str),
    )
    return result


def _interp(mesh, vals, pos):
    """Cell values -> points: linear interpolation between cell centres, nearest cell outside the hull.

    (matplotlib + numpy only: no scipy dependency.)
    """
    from matplotlib.tri import Triangulation, LinearTriInterpolator
    cc = np.array([[c.center().x(), c.center().y()] for c in mesh.cells()])
    vals = np.asarray(vals, float)
    tri = Triangulation(cc[:, 0], cc[:, 1])
    out = np.ma.filled(LinearTriInterpolator(tri, vals)(pos[:, 0], pos[:, 1]), np.nan)
    nan = np.where(~np.isfinite(out))[0]
    for i0 in range(0, len(nan), 2000):            # nearest cell centre for the remaining points
        idx = nan[i0:i0 + 2000]
        d = (pos[idx, None, 0] - cc[None, :, 0]) ** 2 + (pos[idx, None, 1] - cc[None, :, 1]) ** 2
        out[idx] = vals[np.argmin(d, axis=1)]
    return out
