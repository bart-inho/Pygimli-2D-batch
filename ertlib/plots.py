"""Figures: per-survey report pages and cross-survey comparison plots."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from textwrap import fill

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import patheffects as pe
from matplotlib.colors import LogNorm, Normalize
from matplotlib.ticker import AutoMinorLocator, FuncFormatter, FixedLocator, MaxNLocator, NullLocator, NullFormatter
from PIL import Image

from . import rawio as R
from .basemap import orthophoto

CMAP = "turbo"
COV_MIN = -2.0            # log10 coverage used to cap the display envelope
PAGE = (8.27, 11.69)      # A4 portrait [in]
PLANCHE_PAGE = (11.69, 8.27)  # A4 landscape [in]
ACCENT = "#ED1C24"        # logo red
ARRAY_FR = {"WSN": "Wenner-Schlumberger", "WSR": "Wenner-Schlumberger réciproque",
            "DD": "Dipôle-dipôle"}
REJECT_FR = {
    "invalid electrode": "électrode invalide",
    "non-finite": "valeur non finie",
    "current <= 0": "courant ≤ 0",
    "voltage/resistivity mismatch": "tension/résistivité incohérentes",
    "rho <= 0": "résistivité ≤ 0",
    "rho out of window": "résistivité hors plage",
    "duplicate electrode": "électrode en double",
}
plt.rcParams.update({
    "font.size": 9, "axes.titlesize": 10, "axes.labelsize": 9, "figure.dpi": 100,
    "axes.spines.top": False, "axes.spines.right": False, "savefig.dpi": 170,
})


def tr(lang, fr, eng):
    if lang not in ("fr", "eng"):
        raise ValueError(f"unknown plot language: {lang}")
    return fr if lang == "fr" else eng


def array_name(array, lang):
    return ARRAY_FR[array] if lang == "fr" else R.ARRAY_NAMES[array]


def reject_name(reason, lang):
    if lang == "eng":
        return reason
    if reason.startswith("dev >"):
        return reason.replace("dev >", "écart >")
    return REJECT_FR.get(reason, reason)


def save_figure(fig, out: Path):
    """Replace finished figures atomically; synced folders can reject direct overwrites."""
    temp = out.with_name(f".{out.stem}.tmp{out.suffix}")
    try:
        fig.savefig(temp)
        os.replace(temp, out)
    finally:
        temp.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
#  Loading
# --------------------------------------------------------------------------- #
@dataclass
class Res:
    key: str
    survey: R.Survey
    meta: dict
    d: dict            # raw npz content

    def __getattr__(self, k):
        try:
            return self.d[k]
        except KeyError as e:
            raise AttributeError(k) from e


def load_result(survey: R.Survey, res_dir: Path) -> Res:
    z = np.load(res_dir / f"{survey.key}.npz", allow_pickle=True)
    d = {k: z[k] for k in z.files}
    return Res(survey.key, survey, d["meta"][0], d)


_LOGO = None


def logo():
    global _LOGO
    if _LOGO is None:
        p = next(Path(__file__).resolve().parents[1].glob("logo/*.jpg"))
        _LOGO = np.asarray(Image.open(p).convert("RGB"))
    return _LOGO


def add_logo(fig, x=0.035, y=0.945, w=0.20):
    im = logo()
    h = w * im.shape[0] / im.shape[1] * fig.get_figwidth() / fig.get_figheight()
    ax = fig.add_axes([x, y, w, h])
    ax.imshow(im)
    ax.axis("off")
    return ax


def header(fig, title, subtitle="", hdr_in=1.25, w=0.2):
    """Logo + title block in the top ``hdr_in`` inches of the figure."""
    H = fig.get_figheight()
    add_logo(fig, x=0.06, y=1 - 0.15 / H - w * 575 / 1960 * fig.get_figwidth() / H, w=w)
    fig.text(0.30, 1 - 0.16 / H, fill(title, width=50), fontsize=11.5, weight="bold", va="top")
    if subtitle:
        subtitle = "\n".join(fill(line, width=78) for line in subtitle.splitlines())
        fig.text(0.30, 1 - 0.73 / H, subtitle, fontsize=7.8, va="top", color="0.3", linespacing=1.3)


def footer(fig, text="GEO2X  |  ERT inversion"):
    fig.text(0.5, 0.015, text, ha="center", va="bottom", fontsize=6.5, color="0.35")


# --------------------------------------------------------------------------- #
#  Location map
# --------------------------------------------------------------------------- #
def compass(az):
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return names[int(((az + 22.5) % 360) // 45)]


def draw_map(ax, topo: R.Topo, remote_names=(), pad=70, highlight_remote=None,
             label_remote=True, cache_dir=None, lang="fr"):
    e0, e1, n0, n1 = topo.elec_e.min(), topo.elec_e.max(), topo.elec_n.min(), topo.elec_n.max()
    xs = [e0, e1] + [topo.remote[r][0] for r in remote_names]
    ys = [n0, n1] + [topo.remote[r][1] for r in remote_names]
    xmin, xmax, ymin, ymax = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    # square-ish extent
    w, h = xmax - xmin, ymax - ymin
    if w > h:
        ymin -= (w - h) / 2; ymax += (w - h) / 2
    else:
        xmin -= (h - w) / 2; xmax += (h - w) / 2
    ax.set_facecolor("#f4f4f4")
    photo = orthophoto((xmin, ymin, xmax, ymax), Path(cache_dir)) if cache_dir else None
    if photo is not None:
        ax.imshow(photo, extent=(xmin, xmax, ymin, ymax), origin="upper", zorder=1)
        ax.text(0.98, 0.02, "© swisstopo", transform=ax.transAxes, ha="right", va="bottom",
                fontsize=6, color="black", zorder=10,
                bbox=dict(facecolor="white", edgecolor="none", alpha=0.75, pad=1))
    else:
        ax.text(0.98, 0.02, tr(lang, "Fond de carte indisponible", "Basemap unavailable"),
                transform=ax.transAxes, ha="right", va="bottom",
                fontsize=6, color="0.35", zorder=10)
    ax.plot(topo.elec_e, topo.elec_n, "-", color=ACCENT, lw=1.8, zorder=5,
            path_effects=[pe.withStroke(linewidth=3, foreground="white")])
    ax.plot(topo.elec_e, topo.elec_n, "o", ms=2.0, color=ACCENT, mec="white",
            mew=0.25, zorder=6)
    marked = [0, *range(23, len(topo.elec_e), 24)]
    ax.plot(topo.elec_e[marked], topo.elec_n[marked], "o", ms=4,
            mfc="white", mec=ACCENT, mew=0.6, zorder=7)
    for i in (0, -1):
        lab = f"E{topo.electrode_id[i]}"
        ax.annotate(lab, (topo.elec_e[i], topo.elec_n[i]),
                    xytext=(6, -12 if i == 0 else 6), textcoords="offset points",
                    fontsize=8, weight="bold", zorder=8,
                    path_effects=[pe.withStroke(linewidth=2.5, foreground="white")])
    for r in remote_names:
        re_, rn, rz = topo.remote[r]
        hl = (highlight_remote == r) or highlight_remote is None
        ax.plot(re_, rn, "*", ms=13 if hl else 9, color="#ffd400" if hl else "0.6", mec="k", mew=0.8, zorder=7)
        if label_remote:
            ax.annotate(f"{r[2:]}", (re_, rn), xytext=(8, -3), textcoords="offset points", fontsize=8,
                        weight="bold", zorder=8, path_effects=[pe.withStroke(linewidth=2.5, foreground="white")])
        ax.plot([topo.elec_e[0], re_], [topo.elec_n[0], rn], ls=":", color="k", lw=0.8, zorder=4)
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("equal")
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 1000:.2f}"))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 1000:.2f}"))
    ax.xaxis.set_major_locator(FixedLocator(np.linspace(xmin, xmax, 3)))
    ax.yaxis.set_major_locator(FixedLocator(np.linspace(ymin, ymax, 3)))
    ax.tick_params(labelsize=6.5, length=2)
    ax.set_xlabel("E LV95 [km]", fontsize=7, labelpad=1)
    ax.set_ylabel("N LV95 [km]", fontsize=7, labelpad=1)
    for s in ("top", "right"):
        ax.spines[s].set_visible(True)
    # north arrow
    ax.annotate("", xy=(0.92, 0.93), xytext=(0.92, 0.77), xycoords="axes fraction",
                arrowprops=dict(arrowstyle="-|>", lw=1.6, color="k"), zorder=10)
    ax.text(0.92, 0.95, "N", transform=ax.transAxes, ha="center", va="bottom", weight="bold", fontsize=9,
            zorder=10, path_effects=[pe.withStroke(linewidth=2.5, foreground="white")])
    # scale bar
    span = xmax - xmin
    L = 50 if span < 450 else (100 if span < 900 else (500 if span < 3500 else 1000))
    x0 = xmin + 0.05 * span
    y0 = ymin + 0.06 * span
    ax.plot([x0, x0 + L], [y0, y0], "-", color="k", lw=3, zorder=10, solid_capstyle="butt")
    ax.text(x0 + L / 2, y0 + 0.015 * span, f"{L} m", ha="center", fontsize=7, zorder=10,
            path_effects=[pe.withStroke(linewidth=2.5, foreground="white")])
    return (xmin, xmax, ymin, ymax)


# --------------------------------------------------------------------------- #
#  Section helpers
# --------------------------------------------------------------------------- #
def rho_norm(rng):
    return LogNorm(vmin=rng[0], vmax=rng[1])


def fmt_rho(ax_cbar):
    lo, hi = ax_cbar.norm.vmin, ax_cbar.norm.vmax
    ticks = [t for t in (10, 20, 50, 100, 200, 500, 1000, 2000, 5000) if lo <= t <= hi]
    ax_cbar.set_ticks(ticks)
    ax_cbar.set_ticklabels([f"{t:g}" for t in ticks])
    ax_cbar.ax.yaxis.set_minor_locator(NullLocator())
    ax_cbar.ax.yaxis.set_minor_formatter(NullFormatter())


def data_fit_ticks(limits):
    """A few readable decimal ticks for the small logarithmic fit panel."""
    lo, hi = limits
    ticks = [v * 10.0 ** decade
             for decade in range(int(np.floor(np.log10(lo))), int(np.ceil(np.log10(hi))) + 1)
             for v in (1, 2, 5)
             if lo <= v * 10.0 ** decade <= hi]
    if not ticks:
        return [float(np.sqrt(lo * hi))]
    if len(ticks) > 4:
        ticks = [ticks[i] for i in np.rint(np.linspace(0, len(ticks) - 1, 4)).astype(int)]
    return ticks


def section_limits(res: Res, kind="model"):
    x0, x1 = res.elec_x[[0, -1]]
    xpad = max((x1 - x0) * .01, (x1 - x0) / (len(res.elec_x) - 1) / 2)
    if kind == "pseudo":
        bottom = np.min(pseudo_xz(res)[1])
    else:
        mask, _ = model_mask(res)
        bottom = res.gz[np.any(mask, axis=1)][0]
    depth = res.elec_z.max() - bottom
    ypad = max(depth * .1, 2)
    return (x0 - xpad, x1 + xpad), (bottom - ypad, res.elec_z.max() + ypad)


def decorate_section(ax, res: Res, topo: R.Topo, ylim, xlim, label_ends=True,
                     ylabel=True, lang="fr"):
    x, z = res.elec_x, res.elec_z
    ax.fill_between(np.r_[res.gx], np.interp(res.gx, x, z), ylim[1], color="white", zorder=3)
    ax.plot(res.gx, np.interp(res.gx, x, z), "-", color="k", lw=1.3, zorder=5)
    ax.plot(x, z + 1.2, "v", ms=2.6, mfc="white", mec="k", mew=0.5, zorder=6, clip_on=False)
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    ax.set_aspect("auto")
    if ylabel:
        ax.set_ylabel(tr(lang, "Altitude [m]", "Elevation [m a.s.l.]"))
    ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 2.5, 5, 10]))
    ax.xaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 2.5, 5, 10]))
    ax.xaxis.set_minor_locator(AutoMinorLocator(2))
    ax.tick_params(which="both", direction="out")
    ax.grid(True, which="major", ls=":", lw=0.4, color="0.6", alpha=0.7)
    sec = ax.secondary_xaxis("top")
    count = len(x)
    step = max(5, int(np.ceil(count / 10 / 5)) * 5)
    ticks = sorted(set([1] + list(range(step, count, step)) + [count]))
    sec.xaxis.set_major_locator(FixedLocator(x[np.array(ticks) - 1]))
    sec.set_xticklabels([str(res.electrode_id[t - 1]) for t in ticks], fontsize=7)
    sec.tick_params(length=2, pad=1)
    if label_ends:
        az = topo.azimuth
        ax.text(0.003, 1.095, f"{compass((az + 180) % 360)}  (E{res.electrode_id[0]})", transform=ax.transAxes, ha="left",
                va="bottom", weight="bold", fontsize=9, color=ACCENT)
        ax.text(0.997, 1.095, f"(E{res.electrode_id[-1]})  {compass(az)}", transform=ax.transAxes, ha="right",
                va="bottom", weight="bold", fontsize=9, color=ACCENT)
        ax.text(0.5, 1.095,
                f"{tr(lang, 'numéro d’électrode  -  azimut du profil', 'electrode number  -  profile azimuth')} {az:.0f}°",
                transform=ax.transAxes,
                ha="center", va="bottom", fontsize=7.5, color="0.25")


def scale_bar(ax, length=50, loc=(0.02, 0.06)):
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    xs = x0 + loc[0] * (x1 - x0)
    ys = y0 + loc[1] * (y1 - y0) + 0
    ax.plot([xs, xs + length], [ys, ys], "-", color="k", lw=3, zorder=10, solid_capstyle="butt")
    ax.text(xs + length / 2, ys + 2.5, f"{length} m", ha="center", fontsize=7.5, zorder=10,
            path_effects=[pe.withStroke(linewidth=2.5, foreground="white")])


def draw_model(ax, res: Res, rng, cov_min=COV_MIN):
    X, Z = np.meshgrid(res.gx, res.gz)
    rho = np.ma.masked_invalid(res.rho_grid)
    mask, bottom = model_mask(res, cov_min)
    im = ax.pcolormesh(X, Z, np.ma.masked_where(~mask, rho), cmap=CMAP, norm=rho_norm(rng),
                       shading="auto", zorder=2, rasterized=True)
    ax.fill_between(res.gx, res.gz[0] - 1, bottom, color="white", zorder=3, linewidth=0)
    return im


def model_mask(res: Res, cov_min=COV_MIN):
    """Smooth display envelope from pseudosection geometry, capped by coverage."""
    x0, x1 = res.elec_x[[0, -1]]
    length = x1 - x0
    surface = np.interp(res.gx, res.elec_x, res.elec_z)
    depth = surface[None, :] - res.gz[:, None]
    supported = (res.cov_grid > cov_min) & np.isfinite(res.rho_grid) & (depth >= 0)
    deepest = np.max(np.where(supported, depth, -np.inf), axis=0)
    center = np.median(deepest[(res.gx >= x0 + .4 * length) & (res.gx <= x0 + .6 * length)])
    px, pz = pseudo_xz(res)
    pd = np.interp(px, res.elec_x, res.elec_z) - pz
    projected = np.percentile(pd, 99)
    deep_x = px[pd >= .8 * projected]
    xl, xr = np.percentile(deep_x, [5, 95])
    left_depths = pd[(px >= x0) & (px <= x0 + .03 * length)]
    right_depths = pd[(px >= x0 + .97 * length) & (px <= x1)]
    left = np.percentile(left_depths, 95) if left_depths.size else pd[np.argmin(px)]
    right = np.percentile(right_depths, 95) if right_depths.size else pd[np.argmax(px)]
    middle = (res.gx >= x0 + .4 * length) & (res.gx <= x0 + .6 * length)
    center_elev = np.median(surface[middle]) - min(center, projected)
    bottom = np.interp(res.gx, [x0, xl, xr, x1],
                       [surface[np.argmin(abs(res.gx - x0))] - left, center_elev,
                        center_elev, surface[np.argmin(abs(res.gx - x1))] - right])
    mask = ((res.gz[:, None] >= bottom[None, :]) & (res.gx[None, :] >= x0) & (res.gx[None, :] <= x1)
            & np.isfinite(res.rho_grid))
    return mask, bottom


def pseudo_xz(res: Res):
    a, b, m, n = (res.d[k].astype(float) for k in "abmn")
    x = res.elec_x
    pole = (b == 0)
    xa, xm, xn = x[a.astype(int) - 1], x[m.astype(int) - 1], x[n.astype(int) - 1]
    xb = np.where(pole, np.nan, x[np.clip(b.astype(int) - 1, 0, len(x) - 1)])
    cen_c = np.where(pole, xa, (xa + xb) / 2)
    cen_p = (xm + xn) / 2
    xc = (cen_c + cen_p) / 2
    dist = np.nanmean([np.abs(xa - xm), np.abs(xa - xn), np.abs(xb - xm), np.abs(xb - xn)], axis=0)
    depth = 0.35 * dist
    zs = np.interp(xc, x, res.elec_z) - depth
    return xc, zs


def pseudosection(ax, res: Res, rng, ms=7):
    xc, zs = pseudo_xz(res)
    order = np.argsort(res.rhoa_obs)
    im = ax.scatter(xc[order], zs[order], c=res.rhoa_obs[order], s=ms, cmap=CMAP, norm=rho_norm(rng),
                    marker="s", linewidths=0, zorder=2, rasterized=True)
    return im


def cbar(fig, im, ax, label="Resistivity [Ω·m]", **kw):
    cb = fig.colorbar(im, ax=ax, label=label, pad=0.012, fraction=0.025, aspect=30, **kw)
    fmt_rho(cb)
    cb.ax.tick_params(labelsize=7.5)
    return cb


# --------------------------------------------------------------------------- #
#  Per-survey report page
# --------------------------------------------------------------------------- #
def survey_page(res: Res, topo: R.Topo, rng, out: Path, ref_name=None, lang="fr"):
    s = res.survey
    fig = plt.figure(figsize=PAGE)
    gs = fig.add_gridspec(4, 6, height_ratios=[1.5, 2.55, 2.55, 2.25], hspace=0.58, wspace=0.7,
                          left=0.09, right=0.94, top=0.97, bottom=0.07)
    add_logo(fig, x=0.06, y=0.91, w=0.18)

    # --- header text
    axh = fig.add_axes([0.28, 0.79, 0.39, 0.17])
    axh.axis("off")
    meta = res.meta
    axh.text(0.0, 0.98, array_name(s.array, lang), fontsize=12, weight="bold", va="top")
    axh.text(0.0, 0.76,
             f"{s.project}  |  {s.orientation}  |  {s.electrodes} "
             f"{tr(lang, 'électrodes espacées de', 'electrodes at')} {s.spacing:g} m",
             fontsize=8, va="top")
    rej = meta["reject"]
    rej_txt = ", ".join(f"{reject_name(k, lang)}: {v}" for k, v in rej.items()) or tr(lang, "aucune", "none")
    lines = [f"{tr(lang, 'fichier', 'file')} : {s.path.name}",
             f"{tr(lang, 'données', 'data')} : {meta['n_raw']} {tr(lang, 'mesurées', 'measured')}, "
             f"{meta['n_used']} {tr(lang, 'inversées', 'inverted')} "
             f"({100 * meta['n_used'] / meta['n_raw']:.0f} %)",
             f"{tr(lang, 'rejetées', 'rejected')} : {rej_txt}",
             f"χ² = {meta['chi2']:.2f}   |   RMS = {meta['rms_pct']:.1f} %   |   λ = {meta['params']['lam']:g}",
             f"{tr(lang, 'modèle d’erreur', 'error model')} "
             f"{100 * meta['params']['rel_err']:g} % + {meta['params']['abs_u_err'] * 1e3:g} mV"]
    if meta.get("remote_dist"):
        lines.append(f"{tr(lang, 'électrode distante', 'remote electrode')} : {meta['remote_dist']:.0f} m")
    axh.text(0.0, 0.53, "\n".join(lines), fontsize=7, va="top", linespacing=1.35, color="0.2",
             family="DejaVu Sans")

    axm = fig.add_subplot(gs[0, 4:])  # location map
    draw_map(axm, topo, pad=60, cache_dir=out.parent.parent / "basemap_cache", lang=lang)
    axm.set_title(tr(lang, "Localisation", "Location"), fontsize=9, pad=2)

    xlim, pseudo_ylim = section_limits(res, "pseudo")
    _, model_ylim = section_limits(res)
    # --- pseudosection
    ax1 = fig.add_subplot(gs[1, :])
    im1 = pseudosection(ax1, res, rng)
    decorate_section(ax1, res, topo, pseudo_ylim, xlim, lang=lang)
    ax1.set_title(tr(lang,
                     "Résistivité apparente mesurée  |  pseudo-profondeur ≈ 0,35 × distance moyenne C–P",
                     "Measured apparent resistivity  |  pseudo-depth ≈ 0.35 × mean C–P distance"),
                  loc="left", fontsize=8.5, pad=34)
    cbar(fig, im1, ax1, tr(lang, "Résistivité apparente [Ω·m]", "Apparent resistivity [Ω·m]"))
    scale_bar(ax1)

    # --- inversion
    ax2 = fig.add_subplot(gs[2, :])
    im2 = draw_model(ax2, res, rng)
    decorate_section(ax2, res, topo, model_ylim, xlim, lang=lang)
    ax2.set_xlabel(tr(lang, "Distance le long du profil [m]", "Distance along profile [m]"))
    ax2.set_title(tr(lang, "Résistivité inversée  |  blanc = masque d’affichage",
                     "Inverted resistivity  |  white = display mask"),
                  loc="left", fontsize=8.5, pad=34)
    cbar(fig, im2, ax2, tr(lang, "Résistivité [Ω·m]", "Resistivity [Ω·m]"))
    scale_bar(ax2)

    # --- diagnostics
    ax3 = fig.add_subplot(gs[3, 0:2])
    o, p = res.rhoa_obs, res.rhoa_pred
    hb = ax3.hexbin(o, p, gridsize=45, xscale="log", yscale="log", bins="log", cmap="Greys", mincnt=1)
    lim = [min(o.min(), p.min()) * 0.8, max(o.max(), p.max()) * 1.25]
    ax3.plot(lim, lim, "-", color=ACCENT, lw=1)
    ax3.set_xlim(lim); ax3.set_ylim(lim)
    ticks = data_fit_ticks(lim)
    for axis in (ax3.xaxis, ax3.yaxis):
        axis.set_major_locator(FixedLocator(ticks))
        axis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}"))
        axis.set_minor_formatter(NullFormatter())
    ax3.set_aspect("equal")
    ax3.set_xlabel(tr(lang, "ρa mesurée [Ω·m]", "measured ρa [Ω·m]"), fontsize=7)
    ax3.set_ylabel(tr(lang, "ρa calculée [Ω·m]", "model response ρa [Ω·m]"), fontsize=7)
    ax3.set_title(tr(lang, "Ajustement des données", "Data fit"), fontsize=9)

    ax4 = fig.add_subplot(gs[3, 2:4])
    mis = np.log(o / p) / res.err
    ax4.hist(np.clip(mis, -6, 6), bins=np.linspace(-6, 6, 49), color="0.35")
    ax4.axvline(0, color=ACCENT, lw=1)
    ax4.set_xlabel(tr(lang, "écart normalisé", "normalised misfit"), fontsize=7)
    ax4.set_ylabel(tr(lang, "effectif", "count"))
    ax4.set_title(f"{tr(lang, 'Écart', 'Misfit')}  (|{tr(lang, 'écart', 'misfit')}| < 1 : "
                  f"{100 * np.mean(np.abs(mis) < 1):.0f} %)", fontsize=9)

    ax5 = fig.add_subplot(gs[3, 4:6])
    dev = np.clip(res.dev, 1e-3, None)
    ax5.hist(np.log10(dev), bins=40, color="0.35")
    ax5.set_xlabel(tr(lang, "écart instrumental [%]", "instrument deviation [%]"), fontsize=7)
    ax5.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{10 ** v:g}"))
    ax5.set_ylabel(tr(lang, "effectif", "count"))
    ax5.set_title(f"{tr(lang, 'Qualité des mesures (médiane', 'Measurement quality (median')} "
                  f"{np.median(res.dev):.2f} %)", fontsize=9)

    footer(fig, f"GEO2X  |  {s.project}  |  {s.place}  |  {s.client}  |  {s.orientation}")
    save_figure(fig, out)
    plt.close(fig)


def planche_page(res: Res, topo: R.Topo, rng, out: Path, lang="fr"):
    """Landscape presentation page with one large inversion section."""
    s, meta = res.survey, res.meta
    fig = plt.figure(figsize=PLANCHE_PAGE)
    add_logo(fig, x=0.055, y=0.885, w=0.17)
    fig.text(0.255, 0.952, tr(lang, "ERT  |  Résistivité inversée",
                             "ERT  |  Inverted resistivity"), fontsize=17,
             weight="bold", va="top")
    fig.text(0.255, 0.906,
             f"{s.project}  |  {s.place}  |  {tr(lang, 'Profil', 'Profile')} "
             f"{res.electrode_id[0] // 1000}  |  {array_name(s.array, lang)}",
             fontsize=10, color="0.28", va="top")

    ax = fig.add_axes([0.075, 0.405, 0.82, 0.385])
    im = draw_model(ax, res, rng)
    xlim, ylim = section_limits(res)
    decorate_section(ax, res, topo, ylim, xlim, lang=lang)
    ax.grid(True, which="major", color="black", ls=":", lw=0.65, alpha=0.45, zorder=8)
    ax.xaxis.set_zorder(4)
    ax.yaxis.set_zorder(4)
    ax.set_xlabel(tr(lang, "Distance le long du profil [m]", "Distance along profile [m]"), labelpad=5)
    fig.text(0.075, 0.85,
             tr(lang, "Coupe inversée  |  blanc = masque d’affichage  |  échelle verticale exagérée",
                "Inversion section  |  white = display mask  |  vertical scale exaggerated"),
             fontsize=9, color="0.25")
    scale_bar(ax, length=50 if xlim[1] - xlim[0] > 130 else 10)
    cb_ax = fig.add_axes([0.915, 0.44, 0.018, 0.30])
    cb = fig.colorbar(im, cax=cb_ax,
                      label=tr(lang, "Résistivité [Ω·m]", "Resistivity [Ω·m]"))
    fmt_rho(cb)
    cb.ax.tick_params(labelsize=8)

    map_ax = fig.add_axes([0.075, 0.085, 0.18, 0.23])
    draw_map(map_ax, topo, pad=60, cache_dir=out.parent.parent / "basemap_cache", lang=lang)
    map_ax.set_title(tr(lang, "Localisation du profil", "Survey location"), fontsize=9, pad=2)

    profile = int(res.electrode_id[0] // 1000)
    rejected = meta["n_raw"] - meta["n_used"]
    lines = [
        f"{tr(lang, 'Projet', 'Project')}  {s.project}   |   "
        f"{tr(lang, 'Lieu', 'Place')}  {s.place}",
        f"{tr(lang, 'Profil', 'Profile')} {profile}: "
        f"E{res.electrode_id[0]}–E{res.electrode_id[-1]}   |   {s.orientation}",
        f"{tr(lang, 'Séquence', 'Sequence')}  {array_name(s.array, lang)}",
        f"{tr(lang, 'Électrodes', 'Electrodes')}  {s.electrodes}   |   "
        f"{tr(lang, 'espacement', 'spacing')}  {s.spacing:g} m",
        f"{tr(lang, 'Données', 'Data')}  {meta['n_used']}/{meta['n_raw']} "
        f"{tr(lang, 'inversées', 'inverted')}   |   {rejected} "
        f"{tr(lang, 'rejetées', 'rejected')}",
        f"Inversion  χ² {meta['chi2']:.2f}   |   RMS {meta['rms_pct']:.1f}%"
        f"   |   λ {meta['params']['lam']:g}",
        f"{tr(lang, 'Modèle d’erreur', 'Error model')}  "
        f"{100 * meta['params']['rel_err']:g}%"
        f" + {meta['params']['abs_u_err'] * 1e3:g} mV",
        f"{tr(lang, 'Fichier', 'File')}  {s.path.name}",
    ]
    info = fig.add_axes([0.295, 0.075, 0.395, 0.255])
    info.axis("off")
    info.text(0, 1.02,
              tr(lang, "Informations sur le profil et l’inversion",
                 "Survey and inversion information"), fontsize=10,
              weight="bold", va="top")
    info.text(0, 0.88, "\n".join(lines), fontsize=8, va="top",
              linespacing=1.43, color="0.2")

    fig.text(0.72, 0.33, tr(lang, "CLIENT", "CLIENT"), fontsize=8, weight="bold", color="0.35")
    fig.text(0.72, 0.295, s.client or "—", fontsize=11, weight="bold")
    from matplotlib.patches import Rectangle
    fig.add_artist(Rectangle((0.72, 0.07), 0.22, 0.20, transform=fig.transFigure,
                             facecolor="white", edgecolor="0.45", lw=0.8))
    fig.text(0.075, 0.025,
             tr(lang, "GEO2X  |  fond de carte © swisstopo si affiché",
                "GEO2X  |  © swisstopo basemap where shown"),
             fontsize=7, color="0.4", va="bottom")
    save_figure(fig, out)
    plt.close(fig)


def _test_range(results):
    values = np.concatenate([r.rho_grid[np.isfinite(r.rho_grid) & (r.rho_grid > 0)]
                             for r in results])
    lo, hi = np.percentile(values, [2, 98])
    return lo, max(hi, lo * 1.01)


def inversion_test_page(results, topo, lam, out):
    """Four inversions at one lambda, drawn with a shared colour scale."""
    fig, axes = plt.subplots(2, 2, figsize=(12, 8), constrained_layout=True)
    rng = _test_range(results.values())
    for ax, robust, blocky in ((axes[0, 0], False, False), (axes[0, 1], True, False),
                              (axes[1, 0], False, True), (axes[1, 1], True, True)):
        res = results[(robust, blocky, lam)]
        im = draw_model(ax, res, rng)
        xlim, ylim = section_limits(res)
        decorate_section(ax, res, topo, ylim, xlim, label_ends=False)
        ax.set_title(f"robust={robust}  blocky={blocky}  λ={lam}  χ²={res.meta['chi2']:.2f}")
        ax.set_xlabel("Distance [m]")
    cb = fig.colorbar(im, ax=axes, label="Resistivity [Ω·m]", shrink=.75)
    fmt_rho(cb)
    save_figure(fig, out)
    plt.close(fig)


def lambda_test_page(results, robust, blocky, out):
    """Data fit across the tested lambda values for the selected model style."""
    series = sorted((lam, res) for (r, b, lam), res in results.items()
                    if r == robust and b == blocky)
    fig, ax = plt.subplots(figsize=(8, 5), constrained_layout=True)
    ax.plot([lam for lam, _ in series], [res.meta["chi2"] for _, res in series], "o-")
    ax.axhline(1, color="0.5", ls="--", label="χ² = 1")
    for lam, res in series:
        ax.annotate(f"λ={lam}  RMS={res.meta['rms_pct']:.1f}%", (lam, res.meta["chi2"]),
                    xytext=(4, 7), textcoords="offset points", fontsize=8)
    ax.set_xscale("log")
    ax.set_xticks([lam for lam, _ in series], [str(lam) for lam, _ in series])
    ax.xaxis.set_minor_locator(NullLocator())
    ax.set_xlim(series[0][0] * .75, series[-1][0] * 1.3)
    ax.set_xlabel("Regularization λ")
    ax.set_ylabel("χ²")
    ax.set_title(f"Lambda test  |  robust={robust}  blocky={blocky}")
    ax.grid(True, ls=":")
    ax.legend()
    save_figure(fig, out)
    plt.close(fig)
