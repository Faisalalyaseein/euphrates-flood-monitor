"""Two-page Arabic summary report: figures (maps, charts), a summary dictionary with ready Arabic text, and an RTL HTML page.

The same `summary.json` feeds the QGIS print layout (PDF), so the HTML and the PDF say the same thing.
Matplotlib cannot shape Arabic, so the pictures carry only numbers, dates and units; every Arabic word is written by the
HTML page or by the QGIS layout, which shape it correctly.
"""
from __future__ import annotations

import base64
import html
import json
from datetime import datetime
from pathlib import Path

import numpy as np

from . import __version__
from . import place
from . import sources
from . import water as W
from .lang import T, english

# colours shared by the pictures, the HTML key and the layout key
COL = {"new": "#e65014", "water": "#1f78b4", "rec": "#ffd228", "excl": "#c8cdd2", "unobs": "#9a9a9a", "event": "#5aaae6", "aoi": "#c00000", "missed": "#8e6bbf"}


FAIR_PCT = 50.0              # a date must have seen this share of the area to be compared with others

def L(t):
    """Keep a Latin run (date, id, number) in its own left-to-right isolate so Arabic sentences order it correctly."""
    return "‪" + str(t) + "‬"


def km_of(sid: str) -> tuple:
    """EUPH_<start>_<end> -> (start km, end km) along the river from its upstream end."""
    try:
        _, a, b = sid.split("_")
        return int(a), int(b)
    except Exception:
        return None, None


def km_text(sid: str) -> str:
    a, b = km_of(sid)
    return T(f"{a} إلى {b} كم", f"{a} to {b} km") if a is not None else sid


def _f(x, nd=2):
    return f"{x:,.{nd}f}"


# ---------------------------------------------------------------- figures

def _downsample(a, step):
    return a[::step, ::step] if step > 1 else a


def _shade_missed(ax, geoms, scale=1.0):
    """Sections that were never observed, so they do not read as excluded or dry land on the map."""
    for geom in geoms or []:
        for g in (geom.geoms if hasattr(geom, "geoms") else [geom]):
            xy = np.array(g.exterior.coords) / scale
            ax.fill(xy[:, 0], xy[:, 1], facecolor=COL["missed"], alpha=0.6, edgecolor=COL["missed"], lw=0.8, zorder=2.5)


def make_figures(folder: Path, extras: dict, arr: dict, rgb: dict, ggrid, aoi_geom, route_geom, missed=None) -> dict:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    folder.mkdir(parents=True, exist_ok=True)
    out = {}

    # ---- map: flood on the event picture
    cf = arr["cls_filled"]
    ys, xs = np.where(cf != 255)
    if len(ys):
        m = 15
        r0, r1 = max(ys.min() - m, 0), min(ys.max() + m + 1, cf.shape[0])
        c0, c1 = max(xs.min() - m, 0), min(xs.max() + m + 1, cf.shape[1])
        step = max(1, int(np.ceil(max(r1 - r0, c1 - c0) / 2200)))
        sub = _downsample(cf[r0:r1, c0:c1], step)
        res = ggrid.res * step
        x0, y1 = ggrid.x0 + c0 * ggrid.res, ggrid.y0 - r0 * ggrid.res
        x1, y0 = x0 + sub.shape[1] * res, y1 - sub.shape[0] * res
        ext = (x0 / 1000, x1 / 1000, y0 / 1000, y1 / 1000)
        h, w = sub.shape
        fig_w = 7.2
        fig_h = min(max(fig_w * h / w, 3.0), 9.0)
        fig, ax = plt.subplots(figsize=(fig_w, fig_h))
        ax.set_facecolor("#f4f4f4")
        if "event" in rgb:
            img = np.moveaxis(rgb["event"][:, r0:r1, c0:c1], 0, -1)
            img = _downsample(img, step)
            ax.imshow(np.where(img > 0, img, 235).astype(np.uint8), extent=ext, interpolation="nearest")
        for val, col, alpha in ((W.EXCLUDED, COL["excl"], 0.55), (W.BASELINE_WATER, COL["water"], 0.55),
                                (W.RECESSION, COL["rec"], 0.9), (W.NEW_INUNDATION, COL["new"], 0.95)):
            ax.imshow(np.ma.masked_where(sub != val, np.ones_like(sub, float)), extent=ext, cmap=ListedColormap([col]),
                      alpha=alpha, interpolation="nearest", vmin=0, vmax=1)
        _shade_missed(ax, missed, 1000.0)
        for part in ([] if route_geom is None else getattr(route_geom, "geoms", [route_geom])):
            xy = np.array(part.coords) / 1000.0
            ax.plot(xy[:, 0], xy[:, 1], color="#14289f", lw=0.6, alpha=0.8)
        if aoi_geom is not None:
            for g in (aoi_geom.geoms if hasattr(aoi_geom, "geoms") else [aoi_geom]):
                ex = np.array(g.exterior.coords) / 1000.0
                ax.plot(ex[:, 0], ex[:, 1], color=COL["aoi"], lw=1.6)
        for g in missed or []:                          # show the whole unobserved part, not a clipped corner of it
            a, b, c, d = (v / 1000.0 for v in g.bounds)
            ext = (min(ext[0], a), max(ext[1], c), min(ext[2], b), max(ext[3], d))
        ax.set_xlim(ext[0], ext[1]); ax.set_ylim(ext[2], ext[3])
        ax.tick_params(labelsize=6); ax.set_xlabel("E (km)", fontsize=6); ax.set_ylabel("N (km)", fontsize=6)
        ax.annotate("N", xy=(0.96, 0.95), xytext=(0.96, 0.84), xycoords="axes fraction", fontsize=10, ha="center",
                    arrowprops=dict(arrowstyle="-|>", color="k"), bbox=dict(boxstyle="round", fc="w", ec="none", alpha=0.7))
        span = ext[1] - ext[0]
        bar = 1 if span < 12 else 2 if span < 25 else 5 if span < 60 else 10
        bx, by = ext[0] + 0.04 * span, ext[2] + 0.04 * (ext[3] - ext[2])
        ax.plot([bx, bx + bar], [by, by], color="k", lw=3)
        ax.text(bx + bar / 2, by + 0.01 * (ext[3] - ext[2]), f"{bar} km", ha="center", va="bottom", fontsize=7,
                bbox=dict(fc="w", ec="none", alpha=0.7, pad=1))
        fig.tight_layout(pad=0.3)
        fig.savefig(folder / "map_flood.png", dpi=200); plt.close(fig)
        out["map"] = str(folder / "map_flood.png")

    out.update(chart_dates(folder, extras))
    return out


def chart_dates(folder: Path, extras: dict) -> dict:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    out = {}
    rows = [r for r in extras["by_date"] if r["observed_pct"] >= FAIR_PCT]     # a date that saw little is not a low bar
    if rows:
        fig, ax = plt.subplots(figsize=(7.2, 3.1))
        x = np.arange(len(rows))
        ax.bar(x - 0.17, [r["new_km2"] for r in rows], 0.32, color=COL["new"])
        ax.bar(x + 0.17, [r["event_water_km2"] for r in rows], 0.32, color=COL["event"])
        bw = extras["study"]["baseline_water_km2"]
        ax.axhline(bw, color=COL["water"], ls="--", lw=1.2)
        for i, r in enumerate(rows):
            ax.text(i - 0.17, r["new_km2"], _f(r["new_km2"]), ha="center", va="bottom", fontsize=7)
            ax.text(i + 0.17, r["event_water_km2"], _f(r["event_water_km2"]), ha="center", va="bottom", fontsize=7, color="#245")
        ax.set_xticks(x); ax.set_xticklabels([f"{r['date']}\n{r['observed_pct']:.0f}%" for r in rows], fontsize=8); ax.set_xlim(-0.7, len(rows) - 0.3)
        ax.set_ylabel("km²", fontsize=8); ax.tick_params(axis="y", labelsize=7)
        ax.set_ylim(0, max([bw] + [r["event_water_km2"] for r in rows] + [r["new_km2"] for r in rows] + [0.1]) * 1.18)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        fig.tight_layout(pad=0.4)
        fig.savefig(folder / "chart_dates.png", dpi=200); plt.close(fig)
        out["chart_dates"] = str(folder / "chart_dates.png")
    return out




def chart_sections(folder: Path, tab) -> dict:
    """New inundation of every 10 km section along the river (for runs over a long stretch)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    sec = tab[tab.segment_id != "CORRIDOR"]
    sec = sec[sec.status == "ok"]
    if sec.empty:
        return {}
    x = sec.start_chainage_km.to_numpy(float)
    y = sec.newly_inundated_area_km2_filled.fillna(0).to_numpy(float)
    q = sec.valid_coverage_pct_filled.fillna(0).to_numpy(float)
    fig, ax = plt.subplots(figsize=(7.2, 2.5))
    ax.bar(x + 5, y, width=8.4, color=COL["new"])
    for r in tab[(tab.segment_id != "CORRIDOR") & (tab.status != "ok")].itertuples():          # not observed: grey, not zero
        ax.axvspan(r.start_chainage_km, r.end_chainage_km, color=COL["missed"], alpha=0.45, lw=0)
    ax.set_xlabel("km", fontsize=8); ax.set_ylabel("km²", fontsize=8); ax.tick_params(labelsize=7)
    for xi, yi, qi in zip(x + 5, y, q):                       # a section seen only in part says so; no second axis
        if qi < 95:
            ax.annotate(f"{qi:.0f}%", (xi, yi), textcoords="offset points", xytext=(0, 2), ha="center", fontsize=6, color="#555")
    ax.spines["top"].set_visible(False); ax.spines["right"].set_visible(False)
    fig.tight_layout(pad=0.4)
    fig.savefig(folder / "chart_sections.png", dpi=200); plt.close(fig)
    return {"chart_sections": str(folder / "chart_sections.png")}


def map_from_vectors(folder: Path, gpkg: Path, crs_authid="EPSG:32638", missed=None) -> dict:
    """Overview map for a long stretch, drawn from the vector results: corridor, sections, river, new inundation."""
    import geopandas as gpd
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    lay = {}
    for n in ("corridor", "sections", "river_route", "new_inundation_filled", "study_area"):
        try:
            lay[n] = gpd.read_file(gpkg, layer=n)
        except Exception:
            pass
    if "sections" not in lay:
        return {}
    minx, miny, maxx, maxy = lay["sections"].total_bounds
    w, h = maxx - minx, maxy - miny
    fig_w = 7.2
    fig_h = min(max(fig_w * h / max(w, 1), 3.0), 9.0)
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    ax.set_facecolor("#f4f4f4")
    lay["sections"].plot(ax=ax, facecolor="#dbe7f0", edgecolor="#9fb4c6", linewidth=0.3)
    if "river_route" in lay:
        lay["river_route"].plot(ax=ax, color="#14289f", linewidth=0.7)
    if "new_inundation_filled" in lay and not lay["new_inundation_filled"].empty:
        g = lay["new_inundation_filled"]
        g.plot(ax=ax, facecolor=COL["new"], edgecolor=COL["new"], linewidth=0.9)
    if "study_area" in lay:
        lay["study_area"].boundary.plot(ax=ax, color=COL["aoi"], linewidth=1.4)
    _shade_missed(ax, missed)
    if missed:                          # a part that gave no result has no section polygon in the vectors
        for g in missed:
            a, b, c, d = g.bounds
            minx, miny, maxx, maxy = min(minx, a), min(miny, b), max(maxx, c), max(maxy, d)
        w, h = maxx - minx, maxy - miny
    pad = max(w, h) * 0.06
    ax.set_xlim(minx - pad, maxx + pad); ax.set_ylim(miny - pad, maxy + pad)
    ax.set_aspect("equal")
    ticks = lambda v: f"{v / 1000:.0f}"
    ax.tick_params(labelsize=6)
    ax.set_xticklabels([ticks(t) for t in ax.get_xticks()]); ax.set_yticklabels([ticks(t) for t in ax.get_yticks()])
    ax.set_xlabel("E (km)", fontsize=6); ax.set_ylabel("N (km)", fontsize=6)
    ax.annotate("N", xy=(0.95, 0.97), xytext=(0.95, 0.88), xycoords="axes fraction", fontsize=10, ha="center",
                arrowprops=dict(arrowstyle="-|>", color="k"))
    fig.tight_layout(pad=0.3)
    fig.savefig(folder / "map_flood.png", dpi=200); plt.close(fig)
    return {"map": str(folder / "map_flood.png")}


# ---------------------------------------------------------------- what could not be observed

def unobserved(tab, radar: bool = False) -> dict | None:
    """Sections that are left out of every total (no clear image, or they failed), in words for the report."""
    sec = tab[tab.segment_id != "CORRIDOR"].sort_values("start_chainage_km")
    bad = sec[sec.status != "ok"]
    if bad.empty:
        return None
    spans = []
    for r in bad.itertuples():
        a, b = float(r.start_chainage_km), float(r.end_chainage_km)
        if spans and abs(spans[-1][1] - a) < 0.01:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    reasons = []
    for m in (str(x) for x in bad.get("message", [])):
        if "baseline:" in m:
            reasons.append(T("لا صورة رادار من المدار نفسه في فترة المقارنة", "no radar image of the same orbit in the comparison period") if radar
                           else T("لا صورة صافية كفاية في فترة المقارنة", "no clear enough image in the comparison period"))
        if "event:" in m:
            reasons.append(T("لا صورة رادار تغطيه في فترة الغمر", "no radar image covers it in the inundation period") if radar
                           else T("لا صورة صافية كفاية في فترة الغمر", "no clear enough image in the inundation period"))
        if "baseline:" not in m and "event:" not in m:
            reasons.append(T("تعذّر تحليلها (الصور أو الاتصال)", "could not be analysed (images or connection)"))
    total = float(sec.actual_length_km.sum())
    missed = float(bad.actual_length_km.sum())
    where = T("، ", ", ").join(T(f"من كم {L(format(round(a), 'd'))} إلى {L(format(round(b), 'd'))} من نقطة البداية", f"km {round(a)} to {round(b)} from the start") for a, b in spans)
    return {"km": missed, "total_km": total, "seen_km": total - missed, "n": len(bad), "n_all": len(sec), "where": where,
            "spans": spans, "ids": list(bad.segment_id), "reason": T(" و", " and ").join(dict.fromkeys(reasons))}


def _flow_rows(cfg) -> list:
    """The discharge figures the user typed, as report rows. The tool neither measures nor checks them."""
    from . import flowlog
    flow = flowlog.clean(cfg.flow)
    if not flow:
        return []
    num = lambda v: L(f"{v:,.0f}") + T(" م³/ثا", " m³/s")
    parts = []
    if "release_m3s" in flow:
        parts.append(T("إطلاق سد حديثة ", "Haditha dam release ") + num(flow['release_m3s']))
    if "syria_m3s" in flow:
        parts.append(T("الوارد من سوريا ", "inflow from Syria ") + num(flow['syria_m3s']))
    extra = [T("بتاريخ ", "dated ") + L(flow['date'])] if "date" in flow else []
    extra.append(T("المصدر: ", "source: ") + flow['source'] if "source" in flow else T("المصدر لم يُذكر", "source not given"))
    sep = T("، ", ", ")
    return [(T("التصريف (مُدخَل من المستخدم)", "Discharge (typed by the user)"), sep.join(parts) + " (" + sep.join(extra) + ")")]


# ---------------------------------------------------------------- summary with Arabic text

def _spot(cfg, sec, run_dir) -> dict | None:
    """The stretch's two ends and surroundings; None when the run's river line cannot be read."""
    if run_dir is None or sec.empty:
        return None
    try:
        from . import priority
        line = priority._route_line(Path(run_dir), cfg.to_dict())
        return place.describe(line, float(sec.start_chainage_km.min()), float(sec.end_chainage_km.max()), float(sec.actual_length_km.sum()))
    except Exception:                                  # a description must never stop the report
        return None


def build_summary(cfg, tab, extras: dict, prov: dict, msgs: list, images: dict, seconds: float, run_dir=None) -> dict:
    c = tab[tab.segment_id == "CORRIDOR"].iloc[0]
    sec = tab[tab.segment_id != "CORRIDOR"]
    st, acc, val = extras["study"], extras["accuracy"], extras["validation"]
    rows = extras["by_date"]
    new_km2 = float(c["newly_inundated_area_km2_filled"])
    new_du = float(c["newly_inundated_area_dunam_filled"])
    an = max(st["analysed_km2"], 1e-9)
    pct = 100.0 * new_km2 / an
    best = max(rows, key=lambda r: (r["comparable_pct"], r["date"])) if rows else None
    fair = [r for r in rows if r["observed_pct"] >= FAIR_PCT]          # a date that saw little cannot be "the smallest"
    partial = [r for r in rows if r["observed_pct"] < FAIR_PCT]
    biggest = max(fair, key=lambda r: r["new_km2"]) if fair else None
    smallest = min(fair, key=lambda r: r["new_km2"]) if fair else None
    radar = cfg.sensor == "s1"
    gap = unobserved(tab, radar)
    secs = list(sec.sort_values("start_chainage_km").segment_id)          # every chosen section, observed or not
    a0, b0 = km_of(secs[0]); a1, b1 = km_of(secs[-1])
    sec_txt = (T(f"من الكيلومتر {a0} إلى {b1} على مجرى النهر (قطاعات الـ 10 كم)", f"km {a0} to {b1} along the river (10 km sections)") if a0 is not None
               else T(f"القطاعات {secs[0]} إلى {secs[-1]}", f"sections {secs[0]} to {secs[-1]}"))
    where = (T("المنطقة المرسومة (مضلع/مستطيل) على نهر الفرات، ", "Drawn area (polygon or rectangle) on the Euphrates, ") if st["given"]
             else T("المقطع المختار من نهر الفرات، ", "Chosen stretch of the Euphrates, ")) + sec_txt
    spot = _spot(cfg, sec, run_dir)
    if spot:
        length = L(f"{spot['length_km']:g}")
        where = (T("منطقة مرسومة: ", "Drawn area: ") if st["given"] else "") + spot["title"] + T(f"، بطول {length} كم", f", {spot['length_km']:g} km")
    where_full = where
    base_src = extras.get("baseline_sources") or []
    if radar:
        day = L(cfg.baseline[0]) if cfg.baseline[0] == cfg.baseline[1] else T(f"{L(cfg.baseline[0])} إلى {L(cfg.baseline[1])}", f"{cfg.baseline[0]} to {cfg.baseline[1]}")
        base_txt = (T(f"وسيط آخر {cfg.s1.single_date_passes} صور رادار {L('Sentinel-1')} من كل مدار حتى يوم {day}",
                      f"median of {cfg.s1.single_date_passes} radar images per orbit up to {day}")
                    if cfg.baseline[0] == cfg.baseline[1]
                    else T(f"صور رادار {L('Sentinel-1')} للفترة {day}", f"Sentinel-1 radar images of {day}"))
        base_txt += T("، من المدارات نفسها لصور الغمر", ", same orbits")
        if "radar+reference" in base_src:
            base_txt += T("، مع خريطة مياه آب المخزّنة لتقليل الخطأ", ", with the stored August water map to reduce errors")
    elif base_src == ["stored reference"]:
        base_txt = T("الخريطة المرجعية المخزّنة لمياه النهر في موسم الجفاف (آب 2026)، دون تنزيل صور جديدة",
                     "the stored reference map of river water in the dry season (August 2026), no new images downloaded")
    elif base_src == ["downloaded"] and cfg.baseline[0] == cfg.baseline[1]:
        base_txt = T(f"صورة يوم {L(cfg.baseline[0])}", f"the image of {cfg.baseline[0]}")
    elif base_src == ["downloaded"]:
        base_txt = T(f"صور حُمّلت للفترة {L(cfg.baseline[0])} إلى {L(cfg.baseline[1])}", f"images downloaded for {cfg.baseline[0]} to {cfg.baseline[1]}")
    elif base_src:
        base_txt = T("طبقة مياه مرجعية (مضلعات) قدّمها المستخدم، دون تنزيل صور", "a water layer (polygons) given by the user, no images downloaded")
    else:
        base_txt = T("غير محدد", "not specified")

    inside = (T("ضمن منطقة الدراسة", "in the study area") if gap is None else
              T(f"في الجزء الذي أمكن رصده ({_f(gap['seen_km'], 0)} كم من {_f(gap['total_km'], 0)} كم)",
                f"in the part that could be seen ({_f(gap['seen_km'], 0)} of {_f(gap['total_km'], 0)} km)"))
    read = [T(f"المساحة المغمورة الجديدة {inside}: {_f(new_km2)} كم² ({new_du:,.0f} دونم)، أي {_f(pct, 1)}٪ من المساحة المفحوصة ({_f(an, 1)} كم²).",
              f"Newly inundated area {inside}: {_f(new_km2)} km² ({new_du:,.0f} dunam), {_f(pct, 1)}% of the area checked ({_f(an, 1)} km²).")]
    if len(fair) > 1 and biggest["date"] != smallest["date"]:
        why = (T("الفرق سببه تغيّر الماء، وقد تؤثر الرياح على صور الرادار.", "The difference is the water changing; wind can also affect radar images.") if radar else
               T("الفرق سببه تغيّر الماء ونسبة الغيوم.", "The difference is the water changing and the cloud cover."))
        read.append(T(f"أكبر مساحة: {L(biggest['date'])} ({_f(biggest['new_km2'])} كم²). أصغر مساحة: {L(smallest['date'])} ({_f(smallest['new_km2'])} كم²). ",
                      f"Largest: {biggest['date']} ({_f(biggest['new_km2'])} km²). Smallest: {smallest['date']} ({_f(smallest['new_km2'])} km²). ") + why)
    if partial and len(rows) > 1:
        which_ar = "، ".join(f"{L(r['date'])} ({r['observed_pct']:.0f}٪)" for r in partial)
        which_en = ", ".join(f"{r['date']} ({r['observed_pct']:.0f}%)" for r in partial)
        read.append(T(f"لم تدخل المقارنة لأنها رصدت أقل من نصف المنطقة: {which_ar}.",
                      f"Left out of the comparison, they saw less than half of the area: {which_en}."))
    if radar:
        read.append(T(f"الرادار يرى خلال الغيوم (التغطية {_f(acc['valid_coverage_pct'], 1)}٪). قد يحسب الأرض الملساء ماءً، وقد لا يرى الماء تحت النخيل. "
                      "راجع البقع على الخريطة قبل اعتماد الرقم.",
                      f"Radar sees through cloud (coverage {_f(acc['valid_coverage_pct'], 1)}%). It can read smooth ground as water and miss water under palms. "
                      "Check the patches on the map before using the figure."))
    else:
        read.append(T(f"الرقم من أوضح تاريخ، وسُدّت فجوات الغيوم من تواريخ أخرى (التغطية {_f(acc['valid_coverage_pct'], 1)}٪). "
                      "إذا كانت أقل من 100٪ فالرقم حدّ أدنى.",
                      f"The figure is from the clearest date, with cloud gaps filled from other dates (coverage {_f(acc['valid_coverage_pct'], 1)}%). "
                      "Below 100% it is a minimum."))

    acc_rows = [
        (T("نسبة المنطقة التي رُصدت بوضوح في الفترتين", "Share of the area seen clearly in both periods")
         + ("" if gap is None else T(" (للقطاعات المحسوبة)", " (counted sections)")), f"{_f(acc['valid_coverage_pct'], 1)}" + T("٪", "%")),
        (T("المدى التقديري للمساحة (± نصف بكسل على الحدود، أي ± {} م)", "Likely range of the area (± half a pixel on the edges, ± {} m)").format(L("%g" % (acc["pixel_m"] / 2))),
         T(f"{_f(acc['low_km2'])} إلى {_f(acc['high_km2'])} كم²", f"{_f(acc['low_km2'])} to {_f(acc['high_km2'])} km²")),
        (T("الجزء الأوثق (بعيد عن عتبة التصنيف)", "Most certain part (far from the classification threshold)"),
         T(f"{_f(acc['confident_km2'])} كم²", f"{_f(acc['confident_km2'])} km²") if acc["confident_km2"] == acc["confident_km2"] else "-"),
        (T("نسبة المنطقة المستبعدة (أرض عالية، منحدرات، عمران)", "Excluded share (high ground, slopes, built-up)"), f"{_f(acc['excluded_pct'], 1)}" + T("٪", "%")),
        (T("دقة الصورة / أصغر بقعة تُحتسب", "Pixel size / smallest patch counted"),
         T(f"{L('%g' % acc['pixel_m'])} م / {L(format(acc['min_patch_m2'], ',.0f'))} م²", f"{acc['pixel_m']:g} m / {acc['min_patch_m2']:,.0f} m²")),
    ]
    if val and "error" not in val and val.get("precision") is not None:
        acc_rows += [(T("الدقة مقابل الطبقة المرجعية التي أدخلتها: الدقة الإيجابية (Precision)", "Against your reference layer: Precision"), f"{val['precision']*100:.0f}" + T("٪", "%")),
                     (T("الاسترجاع (Recall)", "Recall"), f"{val['recall']*100:.0f}" + T("٪", "%") if val["recall"] is not None else "-"),
                     (T("درجة F1 / التقاطع على الاتحاد (IoU)", "F1 score / intersection over union (IoU)"), f"{val['f1']:.2f} / {val['iou']:.2f}"),
                     (T("الدقة الكلية", "Overall accuracy"), f"{val['overall_accuracy']*100:.0f}" + T("٪", "%"))]
        acc_note = T("الدقة أعلاه مقاسة مقابل المضلعات المرجعية التي أدخلتها داخل منطقة الدراسة.",
                     "The accuracy above is measured against the reference polygons you gave, inside the study area.")
    else:
        acc_note = T("لم تُدخل طبقة مرجعية من الميدان أو من تحليل آخر، لذلك الأرقام أعلاه مؤشرات جودة وليست دقة مُتحقَّقاً منها. "
                     "لقياس الدقة الفعلية أدخل مضلعات الغمر المرسومة يدوياً في الخيار «طبقة مرجعية للتحقق».",
                     "No reference layer from the field or another analysis was given, so the figures above are quality indicators, not a verified "
                     "accuracy. To measure accuracy, give hand-drawn inundation polygons in the option for a validation layer.")

    if radar:
        acc_rows.append((T("عتبة الماء في صورة الرادار (VV)", "Radar water threshold (VV)"), L(f"{cfg.s1.threshold_db:g} dB")))
        acc_note += T(" عتبة الرادار ضُبطت على أربعة قطاعات جوة سد حديثة مقابل تصنيف " + L("Sentinel-2") + " بفارق يوم واحد "
                      "(تطابق " + L("IoU 0.78") + ")، وهذا ليس تحققاً ميدانياً.",
                      " The threshold was set on four sections below Haditha dam against a Sentinel-2 classification one day apart "
                      "(IoU 0.78); this is not a field check.")

    top = sec.sort_values("newly_inundated_area_km2_filled", ascending=False).head(5)
    top_rows = [(km_text(r.segment_id), _f(r.newly_inundated_area_km2_filled), f"{r.valid_coverage_pct_filled:.0f}" + T("٪", "%")) for r in top.itertuples()
                if r.newly_inundated_area_km2_filled == r.newly_inundated_area_km2_filled]

    source = (T("مصدر الصور: رادار القمر الصناعي " + L("Sentinel-1") + " (دقة 10 م، استقطاب " + L("VV") + ")",
                "Images: Sentinel-1 satellite radar (10 m, VV polarisation)") if radar else
              T("مصدر الصور: القمر الصناعي Sentinel-2 (دقة 10 م)", "Images: Sentinel-2 satellite (10 m)"))
    notes = [T(f"{source} من Microsoft Planetary Computer. فترة البحث: {L(cfg.event[0])} إلى {L(cfg.event[1])}.",
               f"{source} from Microsoft Planetary Computer. Period searched: {cfg.event[0]} to {cfg.event[1]}."),
             T(f"المقارنة مع: {base_txt}.", f"Compared with: {base_txt}."),
             T("التقرير يقيس مساحة الماء على السطح فقط، لا العمق ولا التصريف.", "The report measures the area of surface water only, not depth or discharge."),
             (T("حدود الرادار: الأرض الملساء والإسفلت قد تظهر ماءً، والرياح والنخيل قد تخفي الماء.",
                "Radar limits: smooth ground and asphalt can look like water; wind and palms can hide water.")
              if radar else T("الغيوم وظلالها لا تُحسب يابسة، وتُذكر كنسبة غير مرصودة.",
                              "Cloud and shadow are not counted as dry; they are reported as not observed.")),
             T("النتيجة تصنيف آلي للصور وليست مسحاً ميدانياً. تحقق ميدانياً قبل أي قرار مهم.",
               "The result is an automatic classification of images, not a field survey. Check in the field before an important decision."),
             T("خط النهر ومواقع السدود: OpenStreetMap (ODbL). الارتفاعات: Copernicus DEM. غطاء الأرض: ESA WorldCover. حدود الأقضية: OCHA.",
               "River line and dam positions: OpenStreetMap (ODbL). Elevation: Copernicus DEM. Land cover: ESA WorldCover. District boundaries: OCHA.")]
    if extras.get("parts"):
        length = _f(float(sec.actual_length_km.sum()), 0)
        notes.insert(0, T(f"المقطع طويل ({length} كم)، فحُلّل على {extras['parts']} أجزاء ثم جُمعت النتائج.",
                          f"The stretch is long ({length} km), so it was analysed in {extras['parts']} parts and merged."))
        if top_rows:
            read.append(T("أكثر القطاعات غمراً (كم من نقطة البداية): ", "Sections with most inundation (km from the start): ")
                        + T("، ", ", ").join(T(f"{r[0]} ({r[1]} كم²)", f"{r[0]} ({r[1]} km²)") for r in top_rows[:3]) + ".")
    if msgs:
        skip = gap["ids"] if gap else []                    # said in Arabic below, not as raw engine messages
        notes += [m for m in msgs if m and "stored" not in m.lower() and not any(i in m for i in skip) and not m.startswith("Part ")][:2]
    warning = ""
    if gap:
        warning = T(f"تنبيه: {_f(gap['km'], 0)} كم من أصل {_f(gap['total_km'], 0)} كم لم تُرصد ({gap['where']})، {gap['reason']}. "
                    "هذا الجزء خارج كل الأرقام، ولا يعني عدم وجود غمر فيه.",
                    f"Warning: {_f(gap['km'], 0)} of {_f(gap['total_km'], 0)} km were not observed ({gap['where']}): {gap['reason']}. "
                    "This part is outside every figure; it does not mean there is no inundation there.")
        notes.insert(0, T(f"قطاعات لم تُرصد: {gap['n']} من {gap['n_all']} ({gap['where']}). السبب: {gap['reason']}. جرّب مدة أطول أو تاريخاً آخر.",
                          f"Sections not observed: {gap['n']} of {gap['n_all']} ({gap['where']}). Reason: {gap['reason']}. Try a longer period or another date."))

    source_rows = []
    info = sources.describe(cfg.to_dict(), sources.used_dates(run_dir)) if run_dir else None
    if info:
        source_rows = [(T("القمر الصناعي", "Satellite"), info["satellite_line"]),
                       (T("تواريخ صور الغمر", "Inundation image dates"), info["event_dates"])]
        if info["full"]:
            notes.insert(0, info["full"])

    ends = []
    if spot:
        where_bits = [spot["position"]] if spot["position"] else []
        if spot["districts"]:
            where_bits.append(T("يمر بأقضية: ", "districts: ") + T("، ", ", ").join(spot["districts"]))
        if where_bits:
            ends.append((T("الموقع", "Location"), T("؛ ", "; ").join(where_bits)))
        ends += [(T("نقطة البداية (أعلى النهر)", "Start point (upstream)"), place.end_text(spot["start"])),
                 (T("نقطة النهاية (أسفل النهر)", "End point (downstream)"), place.end_text(spot["end"]))]
        km = [spot["start"]["river_km"], spot["end"]["river_km"]]
        if None not in km:
            a_km, b_km = L(f"{km[0]:.0f}"), L(f"{km[1]:.0f}")
            ends.append((T("المسافة من الحدود السورية", "Distance from the Syrian border"),
                         T(f"من {a_km} إلى {b_km} كم على مجرى النهر", f"{km[0]:.0f} to {km[1]:.0f} km along the river")))

    summary = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"), "engine_version": __version__, "runtime_s": seconds,
        "lang": "en" if english() else "ar",
        "title": T("تقرير المساحات المغمورة على نهر الفرات", "Inundated areas along the Euphrates"),
        "subtitle": where, "place": spot,
        "warning": warning, "unobserved_spans": gap["spans"] if gap else [],
        "meta": [(T("منطقة الدراسة", "Study area"), where)] + ends + ([] if spot else [(T("طول المقطع", "Length"), T(f"{_f(float(sec.actual_length_km.sum()), 1)} كم", f"{_f(float(sec.actual_length_km.sum()), 1)} km"))]) + [
                 (T("فترة الغمر", "Inundation period"), T(f"{L(cfg.event[0])} إلى {L(cfg.event[1])}", f"{cfg.event[0]} to {cfg.event[1]}")), (T("المقارنة مع", "Compared with"), base_txt),
                 (T("أفضل تاريخ رصداً", "Best observed date"), T(f"{L(best['date'])} (تغطية {best['comparable_pct']:.0f}٪)", f"{best['date']} (coverage {best['comparable_pct']:.0f}%)") if best else "-")]
                + source_rows + _flow_rows(cfg),
        "kpis": [(T("المساحة المغمورة حديثاً", "Newly inundated area"), T(f"{_f(new_km2)} كم²", f"{_f(new_km2)} km²")), (T("بالدونم", "In dunam"), f"{new_du:,.0f}"),
                 (T("من المساحة المحلَّلة", "Of the analysed area"), f"{_f(pct, 1)}" + T("٪", "%")),
                 (T("نسبة الرصد الواضح", "Clearly observed") if gap is None else T("الرصد في الجزء المحسوب", "Observed, counted part"),
                  f"{_f(acc['valid_coverage_pct'], 1)}" + T("٪", "%"))],
        "read": read,
        "legend": [(T("مياه جديدة (غمر)", "New water (inundation)"), COL["new"]), (T("مياه دائمة في المرجع", "Water in the reference"), COL["water"]),
                   (T("انحسار الماء", "Water receded"), COL["rec"]), (T("مستبعد (أرض عالية/عمران)", "Excluded (high or built-up)"), COL["excl"]),
                   (T("حدود منطقة الدراسة", "Study area") if st["given"] else T("خط النهر", "River line"), COL["aoi"] if st["given"] else "#14289f")],
        "date_table_head": [T("التاريخ", "Date"), T("غمر جديد (كم²)", "New inundation (km²)"), T("مياه الغمر الكلية (كم²)", "All water (km²)"), T("نسبة الرصد٪", "Observed %")],
        "date_table": [[L(r["date"]), _f(r["new_km2"]) if r["observed_pct"] >= FAIR_PCT else "-",
                        _f(r["event_water_km2"]) if r["observed_pct"] >= FAIR_PCT else "-", f"{r['observed_pct']:.0f}"] for r in rows]
                      + [[T("النتيجة النهائية (دمج التواريخ)", "Final result (dates merged)"), _f(new_km2), "-", f"{acc['valid_coverage_pct']:.0f}"]],
        "baseline_water_km2": st["baseline_water_km2"],
        "chart_note": T("البرتقالي = غمر جديد، الأزرق الفاتح = كل المياه (كم²). الخط المتقطع = مياه المرجع. تحت كل تاريخ نسبة ما رُصد من المنطقة. التاريخ الذي رصد أقل من نصفها لا يُرسم.",
                        "Orange = new inundation, light blue = all water (km²). Dashed line = reference water. Under each date: the share of the area observed. A date that saw less than half of it is not drawn."),
        "accuracy_rows": acc_rows, "accuracy_note": acc_note,
        "top_head": [T("القطاع", "Section"), T("غمر جديد (كم²)", "New inundation (km²)"), T("الرصد", "Observed")], "top_rows": top_rows,
        "notes": notes, "images": images,
    }
    return summary


# ---------------------------------------------------------------- HTML

def _b64(path):
    return base64.b64encode(Path(path).read_bytes()).decode()


def write_html(path: Path, s: dict) -> None:
    e = html.escape
    img = lambda k, w="100%": (f'<img style="width:{w}" src="data:image/png;base64,{_b64(s["images"][k])}">' if k in s["images"] else "")
    kp = "".join(f'<div class="k"><b>{e(v)}</b>{e(l)}</div>' for l, v in s["kpis"])
    meta = "".join(f"<tr><th>{e(a)}</th><td>{e(b)}</td></tr>" for a, b in s["meta"])
    leg = "".join(f'<span class="lg"><i style="background:{c}"></i>{e(t)}</span>' for t, c in s["legend"])
    dh = "".join(f"<th>{e(h)}</th>" for h in s["date_table_head"])
    dr = "".join("<tr>" + "".join(f"<td>{e(str(x))}</td>" for x in r) + "</tr>" for r in s["date_table"])
    ar = "".join(f"<tr><th>{e(a)}</th><td>{e(b)}</td></tr>" for a, b in s["accuracy_rows"])
    th = "".join(f"<th>{e(h)}</th>" for h in s["top_head"])
    tr = "".join("<tr>" + "".join(f"<td>{e(str(x))}</td>" for x in r) + "</tr>" for r in s["top_rows"])
    en = s.get("lang") == "en"
    css = """@page{{size:A4;margin:11mm}}body{{font-family:Cairo,Tahoma,'Segoe UI',Arial,sans-serif;color:#1d2733;margin:0;font-size:11.5px;line-height:1.55}}
.page{{width:188mm;margin:0 auto;page-break-after:always;padding:4mm 0}}h1{{font-size:21px;margin:0 0 2px;color:#0b3c5d}}h2{{font-size:13.5px;margin:10px 0 4px;color:#0b3c5d;border-bottom:2px solid #1f78b4;padding-bottom:2px}}
.sub{{color:#555;margin:0 0 6px}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #cfd8e0;padding:3px 7px;text-align:right}}th{{background:#eef3f7;font-weight:600}}
.kp{{display:flex;gap:8px;margin:8px 0}}.k{{flex:1;background:#f1f6fa;border-right:4px solid #e65014;border-radius:4px;padding:6px 9px;text-align:right}}.k b{{display:block;font-size:17px;color:#b03a0a;direction:ltr;text-align:right}}
.lg{{display:inline-block;margin-left:12px}}.lg i{{display:inline-block;width:12px;height:12px;margin-left:4px;vertical-align:middle;border:1px solid #888}}
.box{{background:#fff8e6;border-right:4px solid #e69100;padding:5px 10px;margin:6px 0}}ul{{margin:3px 0;padding-right:18px}}img{{display:block;margin:4px auto}}.ft{{color:#777;font-size:9.5px;margin-top:6px}}"""
    css = css.replace("{{", "{").replace("}}", "}")
    if en:                                   # the same page read from the left
        css = (css.replace("text-align:right", "text-align:left").replace("border-right", "border-left")
               .replace("margin-left", "margin-right").replace("padding-right", "padding-left"))
    heads = {
        "map": T("خريطة الغمر", "Inundation map"), "along": T("الغمر على طول المقطع (كل 10 كم من نقطة البداية", "Along the stretch (every 10 km from the start"),
        "purple": T("، البنفسجي لم يُرصد", ", purple = not observed"), "read": T("ماذا تعني الأرقام؟", "What the figures mean"),
        "dates": T("المساحات المغمورة حسب التاريخ ومقارنتها", "Inundated area by date"),
        "base": T(f"مساحة مياه المرجع في المنطقة: {_f(s['baseline_water_km2'])} كم².", f"Reference water area in the region: {_f(s['baseline_water_km2'])} km²."),
        "accuracy": T("الدقة وجودة النتيجة", "Accuracy and quality"), "top": T("أكثر القطاعات غمراً", "Sections with most inundation"),
        "notes": T("معلومات مهمة", "Important information"),
        "footer": T(f"أُنشئ في {s['generated']} بواسطة أداة Euphrates Inundation Monitor {s['engine_version']}. للطباعة: افتح الملف في المتصفح واختر طباعة ثم حفظ كـ PDF.",
                    f"Made on {s['generated']} by Euphrates Inundation Monitor {s['engine_version']}. To print: open the file in a browser, choose Print, then Save as PDF."),
    }
    doc = f"""<!doctype html><html lang="{'en' if en else 'ar'}" dir="{'ltr' if en else 'rtl'}"><head><meta charset="utf-8"><title>{e(s['title'])}</title>
<style>{css}</style></head><body>
<div class="page"><h1>{e(s['title'])}</h1><p class="sub">{e(s['subtitle'])}</p>
<table>{meta}</table><div class="kp">{kp}</div>{('<div class="box"><b>' + e(s["warning"]) + '</b></div>') if s.get("warning") else ''}
<h2>{heads['map']}</h2>{img('map')}<div>{leg}</div>{('<h2>' + heads['along'] + (heads['purple'] if s.get('warning') else '') + ')</h2>' + img('chart_sections')) if 'chart_sections' in s['images'] else ''}
<h2>{heads['read']}</h2><ul>{''.join(f'<li>{e(x)}</li>' for x in s['read'])}</ul></div>
<div class="page"><h2>{heads['dates']}</h2>{img('chart_dates')}<p class="sub">{e(s['chart_note'])}</p>
<table><tr>{dh}</tr>{dr}</table>
<p class="sub">{heads['base']}</p>
<h2>{heads['accuracy']}</h2><table>{ar}</table><div class="box">{e(s['accuracy_note'])}</div>
<h2>{heads['top']}</h2><table><tr>{th}</tr>{tr}</table>
<h2>{heads['notes']}</h2><ul>{''.join(f'<li>{e(x)}</li>' for x in s['notes'])}</ul>
<p class="ft">{e(heads['footer'])}</p></div>
{priority_html(s["priority"]) if s.get("priority") else ''}
</body></html>"""
    path.write_text(doc, encoding="utf-8")


def _keep_inputs(folder: Path, extras: dict, msgs: list, seconds: float) -> None:
    """What the summary was made from, so it can be written again in English without repeating the analysis."""
    (folder / "inputs.json").write_text(json.dumps({"extras": extras, "msgs": list(msgs), "seconds": seconds}, ensure_ascii=False, default=str),
                                        encoding="utf-8")


def _legend_missed(s: dict) -> dict:
    if s.get("warning"):                                # a sixth entry: shorten the long one so none wraps
        s["legend"] = [(T("مستبعد", "Excluded") if c == COL["excl"] else t, c) for t, c in s["legend"]] + [(T("لم يُرصد", "Not observed"), COL["missed"])]
    return s


def _priority(cfg, run_dir, msgs):
    """The places that deserve attention, as the report shows them. A failure here never costs the report."""
    if not getattr(cfg, "priority", True):
        return None
    try:
        from . import priority
        return priority.for_report(priority.compute(run_dir, assets=cfg.assets or []))
    except Exception as e:
        msgs.append(f"The priority list could not be worked out: {e}")
        return None


def priority_html(p: dict) -> str:
    e = html.escape
    head = "".join(f"<th>{e(h)}</th>" for h in p["head"])
    rows = "".join("<tr>" + "".join(f"<td>{e(str(x))}</td>" for x in r) + "</tr>" for r in p["rows"])
    table = f"<table><tr>{head}</tr>{rows}</table>" if p["rows"] else ""
    return (f'<div class="page"><h2>{e(p["title"])}</h2><p class="sub">{e(p["line"])}</p>{table}'
            f'<h2>{T("كيف حُددت الدرجة؟", "How the level is decided")}</h2><ul>{"".join(f"<li>{e(x)}</li>" for x in p["rules"] + p["notes"])}</ul></div>')


def write_report(cfg, run_dir: Path, tab, extras, prov, msgs, arr, rgb, ggrid, aoi_geom, route_geom, seconds, missed=None) -> dict:
    folder = Path(run_dir) / "report"
    images = make_figures(folder, extras, arr, rgb, ggrid, aoi_geom, route_geom, missed)
    _keep_inputs(folder, extras, msgs, seconds)
    places = _priority(cfg, run_dir, msgs)
    s = _legend_missed(build_summary(cfg, tab, extras, prov, msgs, images, seconds, run_dir))
    if places:
        s["priority"] = places
    (folder / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    write_html(folder / "تقرير_الغمر.html", s)
    return {"report_ar": str(folder / "تقرير_الغمر.html"), "summary": str(folder / "summary.json"), **{k: v for k, v in images.items()}}


def write_report_long(cfg, run_dir: Path, tab, extras, msgs, gpkg: Path, seconds, missed=None) -> dict:
    """Report for a run made of several parts: overview map from the vectors, chart by date, chart along the river."""
    folder = Path(run_dir) / "report"
    folder.mkdir(parents=True, exist_ok=True)
    images = {}
    images.update(map_from_vectors(folder, gpkg, missed=missed))
    images.update(chart_dates(folder, extras))
    images.update(chart_sections(folder, tab))
    _keep_inputs(folder, extras, msgs, seconds)
    places = _priority(cfg, run_dir, msgs)
    s = _legend_missed(build_summary(cfg, tab, extras, {}, msgs, images, seconds, run_dir))
    if places:
        s["priority"] = places
    (folder / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    write_html(folder / "تقرير_الغمر.html", s)
    return {"report_ar": str(folder / "تقرير_الغمر.html"), "summary": str(folder / "summary.json"), **images}
