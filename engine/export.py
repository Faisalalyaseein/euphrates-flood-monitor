"""Exports: GeoTIFF rasters, GeoPackage vectors, CSV, Excel, JSON metadata, HTML report, QGIS style files.

All files open in QGIS and ArcGIS Pro without conversion: plain GeoTIFF (EPSG:32638, internal overviews,
palette on class rasters) and GeoPackage (simple feature types, lower-case layer names).
"""
from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
from openpyxl.styles import Font
import pandas as pd
from osgeo import gdal

from . import __version__
from . import compat, s2, water as W

CLASS_COLORS = {0: (154, 154, 154, 200), 1: (255, 255, 255, 0), 2: (31, 120, 180, 255),
                3: (230, 80, 20, 255), 4: (255, 210, 40, 255), 5: (200, 205, 210, 255), 255: (0, 0, 0, 0)}

GLOSSARY = {
    "segment_id": "Section id, EUPH_<start km>_<end km>, measured along the river from Haditha. The end of the last section is rounded up.",
    "start_chainage_km / end_chainage_km": "Distance along the river centerline from the upstream end.",
    "actual_length_km": "Length of the section measured along the river.",
    "section_area_km2": "Area of the section's non-overlapping analysis polygon (corridor buffer partitioned by chainage).",
    "baseline_water_area_km2": "Baseline water (water on at least the configured share of valid baseline dates) over all baseline-valid pixels.",
    "event_water_area_km2": "Event water of the best-observed date over all pixels valid on that date.",
    "newly_inundated_area_km2": "Pixels non-water in the baseline and water in the event, both validly observed. Missing observations are never counted as land.",
    "recession_area_km2": "Pixels water in the baseline and non-water in the event, both validly observed.",
    "net_water_area_change_km2": "Newly inundated minus recession, i.e. event minus baseline water on pixels valid in both periods. It can differ from event_water_area_km2 minus baseline_water_area_km2 because those two use all their own valid pixels.",
    "newly_inundated_area_m2 / _dunam": "Same as newly_inundated_area_km2 in square metres and Iraqi dunams (1 dunam = 2,500 m2).",
    "valid_coverage_pct": "Share of the section's pixels observed validly in BOTH the baseline and the event (the comparable area).",
    "observation_quality": "good: valid_coverage_pct >= 90; fair: >= 70; poor: >= 40; insufficient: below 40; no_data: nothing could be analysed.",
    "event_best_date": "Acquisition date used for the best-observed event extent (one real date).",
    "event_dates_used / baseline_dates_used": "Acquisition dates that entered the period (dates below the minimum valid coverage are excluded).",
    "unobserved_area_km2": "Pixels not validly observed in the baseline or the event (cloud, shadow, no data). Not counted as land or water.",
    "event_water_on_unobserved_baseline_km2": "Event water on pixels with no valid baseline. Reported, not counted as new inundation.",
    "edge_water_pct / edge_flag": "Share of the corridor's lateral edge ring covered by event water; the flag means floodwater reaches the corridor boundary, so extent is possibly underestimated. Widen the buffer to check.",
    "near_threshold_pct_of_event_water": "Share of event water pixels whose index was within 0.05 of the threshold, or that were accepted only by the relaxed turbid-water rule (the classification is least certain there).",
    "geometry_quality": "coarse_vertices: the river centerline in this section has vertex gaps over 2 km, so the corridor may not follow the channel closely.",
    "*_max columns": "Same quantities using the maximum observed event extent: water on ANY valid event date. A composite across dates, not one instant and not necessarily the flood peak.",
    "*_filled columns": "Cloud-reduced version: the best-observed date, with its cloud, shadow and no-data pixels filled from the other event dates that saw them (nearest in time first). The extent mixes dates, so flood water that changed between dates can be mixed. event_filled_from_other_dates_pct is the share of the section's event pixels that came from other dates; event_fill_dates lists them; rasters/event_source_date.tif shows the source date of every pixel.",
    "newly_inundated_confident_area_km2 / recession_confident_area_km2": "The part of the change whose water index was NOT within 0.05 of the threshold in the baseline or the event. The difference to the full figure is the uncertain part.",
    "newly_inundated_near_threshold_pct / recession_near_threshold_pct": "Share of the change area that is near the threshold. High values mean the change may be a classification artefact (for example turbid or shallow water).",
    "excluded_area_km2 / excluded_pct": "Part of the section left out of the analysis because it is ground the river cannot flood (more than the allowed height above the river surface, or steeper than the allowed slope) or built-up (ESA WorldCover). These pixels are never counted as water, land or change; they are class 5 in the change rasters.",
    "analysis_area_km2": "section_area_km2 minus excluded_area_km2: the area the statistics refer to. valid_coverage_pct is measured on this area.",
    "flags": "Semicolon list: mask_unavailable, edge_underestimation_possible, coarse_centerline, single_event_date, event_water_on_unobserved_baseline, recession_mostly_near_threshold, new_inundation_mostly_near_threshold, no_imagery.",
}

LIMITATIONS = [
    "The tool measures surface-water extent only, not water level, depth or discharge.",
    "Water is detected with fixed spectral thresholds (default 'turbid-aware': NDWI > 0, or NDWI above -0.10 together with low NIR and SWIR reflectance). The limits were set from one turbid river date and checked for agreement with an earlier Al-Qaim analysis; accuracy against ground truth was not checked. Dark land (shadow, wet or burnt ground) can be mistaken for water, and pixels accepted only by the relaxed rule are counted as uncertain.",
    "20 m SWIR bands are resampled to the 10 m grid; this does not add real spatial detail.",
    "Cloud, shadow and cirrus are masked with the Sentinel-2 scene classification (SCL). Errors in SCL (for example bright sand or turbid water labelled cloud) are not corrected.",
    "Best-observed extent is one date. Maximum-observed extent is a composite across dates, not an instantaneous observation.",
    "Water under dense vegetation, very small or narrow water bodies, and shadowed areas can be missed or confused.",
    "The corridor is a buffer around the supplied centerline; flooding beyond it is not measured (see the edge flag).",
    "Areas are pixel counts times pixel area in EPSG:32638.",
    "Ground far above the river, steep ground and built-up land are excluded using the Copernicus 30 m elevation model and ESA WorldCover. The height test is a simple height above the nearest river level, not a hydraulic model, and a real flood on high ground (for example a depression behind a levee) would be excluded too. Small water patches and thin slivers are removed by the cleaning rules, and so is any new flood patch that is not connected to the river and lies more than 100 m from its water (ponds, canals and wet fields away from the river).",
    "The August baseline can come from a stored reference built once; it does not change between runs. Rebuild it when the river bed or the season changes.",
]

RADAR_LIMIT = ("Radar water: smooth bare ground, tarmac and radar shadow can look like water, wind roughens water so it can be missed, and water under palms "
               "or reeds is often not seen. The threshold was tuned below Haditha dam against Sentinel-2 one day apart (intersection over union 0.78), "
               "which is agreement with another classification, not a field validation.")


# ---------------------------------------------------------------- styles (QML)

def _fill_qml(fill, outline, alpha=0.9, outline_w=0.15, style="solid"):
    return f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.34.0" styleCategories="Symbology">
 <renderer-v2 type="singleSymbol" symbollevels="0" enableorderby="0" forceraster="0">
  <symbols>
   <symbol type="fill" name="0" alpha="{alpha}" clip_to_extent="1" force_rhr="0">
    <layer class="SimpleFill" enabled="1" locked="0" pass="0">
     <Option type="Map">
      <Option name="color" value="{fill}" type="QString"/>
      <Option name="outline_color" value="{outline}" type="QString"/>
      <Option name="outline_style" value="solid" type="QString"/>
      <Option name="outline_width" value="{outline_w}" type="QString"/>
      <Option name="outline_width_unit" value="MM" type="QString"/>
      <Option name="style" value="{style}" type="QString"/>
     </Option>
    </layer>
   </symbol>
  </symbols>
 </renderer-v2>
</qgis>
"""


def _line_qml(color, width=0.6):
    return f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.34.0" styleCategories="Symbology">
 <renderer-v2 type="singleSymbol" symbollevels="0" enableorderby="0" forceraster="0">
  <symbols>
   <symbol type="line" name="0" alpha="1" clip_to_extent="1" force_rhr="0">
    <layer class="SimpleLine" enabled="1" locked="0" pass="0">
     <Option type="Map">
      <Option name="line_color" value="{color}" type="QString"/>
      <Option name="line_style" value="solid" type="QString"/>
      <Option name="line_width" value="{width}" type="QString"/>
      <Option name="line_width_unit" value="MM" type="QString"/>
     </Option>
    </layer>
   </symbol>
  </symbols>
 </renderer-v2>
</qgis>
"""


def _paletted_qml(entries):
    pal = "\n".join(f'    <paletteEntry value="{v}" color="{c}" label="{html.escape(l)}" alpha="{a}"/>'
                    for v, c, l, a in entries)
    return f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.34.0" styleCategories="Symbology">
 <pipe>
  <rasterrenderer type="paletted" band="1" opacity="1" alphaBand="-1" nodataColor="">
   <rasterTransparency/>
   <colorPalette>
{pal}
   </colorPalette>
  </rasterrenderer>
  <brightnesscontrast brightness="0" contrast="0" gamma="1"/>
  <huesaturation saturation="0" grayscaleMode="0" colorizeOn="0"/>
  <rasterresampler maxOversampling="2"/>
 </pipe>
 <blendMode>0</blendMode>
</qgis>
"""


STYLES = {
    "change_classes.qml": _paletted_qml([(0, "#9a9a9a", "Unobserved or uncertain", 200), (1, "#ffffff", "Non-water", 0),
                                         (2, "#1f78b4", "Baseline (permanent) water", 255), (3, "#e65014", "New inundation", 255),
                                         (4, "#ffd228", "Water recession", 255),
                                         (5, "#c8cdd2", "Excluded (high ground, steep slope, built-up)", 255)]),
    "excluded.qml": _fill_qml("200,205,210,255", "150,155,160,255", alpha=0.55),
    "binary_water.qml": _paletted_qml([(0, "#ffffff", "Non-water", 0), (1, "#1f78b4", "Water", 255)]),
    "new_inundation.qml": _fill_qml("230,80,20,255", "150,40,0,255"),
    "recession.qml": _fill_qml("255,210,40,255", "170,130,0,255"),
    "water_baseline.qml": _fill_qml("31,120,180,255", "20,80,130,255"),
    "water_event.qml": _fill_qml("90,170,230,255", "40,110,170,255", alpha=0.8),
    "unobserved.qml": _fill_qml("154,154,154,255", "110,110,110,255", alpha=0.6),
    "sections.qml": _fill_qml("0,0,0,0", "30,30,30,255", outline_w=0.5, style="no"),
    "corridor.qml": _fill_qml("0,0,0,0", "120,60,160,255", outline_w=0.4, style="no"),
    "river_route.qml": _line_qml("20,40,160,255", 0.7),
    "study_area.qml": _fill_qml("0,0,0,0", "192,0,0,255", outline_w=0.9, style="no"),
}


def write_styles(folder: Path) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in STYLES.items():
        (folder / name).write_text(text, encoding="utf-8")
    return sorted(STYLES)


# ---------------------------------------------------------------- rasters

def _palette(path: Path):
    ds = gdal.Open(str(path), gdal.GA_Update)
    ct = gdal.ColorTable()
    for v, rgba in CLASS_COLORS.items():
        ct.SetColorEntry(v, rgba)
    b = ds.GetRasterBand(1)
    b.SetColorTable(ct)
    b.SetRasterColorInterpretation(gdal.GCI_PaletteIndex)
    ds.FlushCache(); ds = None


def _write_rasters(arr, rgb, ggrid, folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    f = {}
    for key, name in (("cls_best", "change_classes_best.tif"), ("cls_max", "change_classes_max.tif"),
                      ("cls_filled", "change_classes_filled.tif")):
        p = s2.write_geotiff(folder / name, arr[key], ggrid, nodata=255, overviews="NEAREST",
                             descriptions=["0 unobserved, 1 non-water, 2 baseline water, 3 new inundation, 4 recession, 5 excluded (high ground, steep slope, built-up)"])
        _palette(p); f[name] = str(p)
    for key, name in (("baseline_water", "baseline_water.tif"), ("event_water_best", "event_water_best.tif"),
                      ("event_water_max", "event_water_max.tif"), ("event_water_filled", "event_water_filled.tif")):
        f[name] = str(s2.write_geotiff(folder / name, arr[key], ggrid, nodata=255, overviews="NEAREST",
                                       descriptions=["1 water, 0 non-water, 255 unobserved or outside corridor"]))
    f["event_source_date.tif"] = str(s2.write_geotiff(
        folder / "event_source_date.tif", arr["event_source"], ggrid, nodata=255, overviews="NEAREST",
        descriptions=["0 = best date, 1.. = fill date in order of closeness to the best date (metadata.json: "
                      "event_fill_dates_priority), 255 = unobserved"]))
    for key, name in (("baseline_obs", "baseline_valid_obs_count.tif"), ("event_obs", "event_valid_obs_count.tif")):
        f[name] = str(s2.write_geotiff(folder / name, arr[key], ggrid, nodata=0, overviews="NEAREST",
                                       descriptions=["number of valid acquisition dates per pixel"]))
    if "wet_count" in arr:
        f["event_wet_count.tif"] = str(s2.write_geotiff(folder / "event_wet_count.tif", arr["wet_count"], ggrid, nodata=255,
                                                        overviews="NEAREST", descriptions=["event dates on which the pixel was water"]))
    if "landcover" in arr and arr["landcover"].any():
        f["landcover.tif"] = str(s2.write_geotiff(folder / "landcover.tif", arr["landcover"], ggrid, nodata=0, overviews="NEAREST",
                                                  descriptions=["ESA WorldCover class"]))
    for k, a in rgb.items():
        f[f"truecolor_{k}.tif"] = str(s2.write_geotiff(folder / f"truecolor_{k}.tif", a, ggrid, nodata=0,
                                                       overviews="AVERAGE", descriptions=["R", "G", "B"]))
    return f


# ---------------------------------------------------------------- vectors

def _merge(parts: list, crs) -> gpd.GeoDataFrame:
    if not parts:
        return gpd.GeoDataFrame({"segment_id": []}, geometry=[], crs=crs)
    return pd.concat(parts, ignore_index=True).pipe(lambda d: gpd.GeoDataFrame(d, geometry="geometry", crs=crs))


def _dissolved(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    if gdf.empty:
        return gdf.drop(columns=["segment_id"], errors="ignore")
    g = compat.union_all(gdf.geometry)
    out = gpd.GeoDataFrame({"value": [1]}, geometry=[g], crs=gdf.crs).explode(index_parts=False).reset_index(drop=True)
    return out


def _areas(gdf):
    gdf = gdf.copy()
    if not gdf.empty:
        gdf["area_m2"] = gdf.area.round(1)
        gdf["area_km2"] = (gdf.area / 1e6).round(6)
        gdf["area_dunam"] = (gdf.area / W.DUNAM_M2).round(2)
    return gdf


def _write_vectors(path: Path, route, sel, polys, corridor, tab, vec, crs) -> list[str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    layers = []

    def put(gdf, name):
        if gdf is None or gdf.empty:
            return
        gdf.to_file(path, layer=name, driver="GPKG"); layers.append(name)

    put(gpd.GeoDataFrame({"route_id": ["EUPH_ROUTE"], "length_km": [round(route.length / 1000, 3)]}, geometry=[route], crs=crs), "river_route")
    put(gpd.GeoDataFrame({"name": ["analysis corridor"]}, geometry=[corridor], crs=crs), "corridor")
    st = tab[tab.segment_id != "CORRIDOR"].copy()
    st["edge_flag"] = st["edge_flag"].map({True: 1, False: 0})
    secs = polys.reset_index().merge(sel.drop(columns="geometry"), on="segment_id", how="left").merge(
        st.drop(columns=[c for c in st.columns if c in sel.columns and c != "segment_id"]), on="segment_id", how="left")
    put(gpd.GeoDataFrame(secs, geometry="geometry", crs=crs), "sections")
    put(gpd.GeoDataFrame(sel, geometry="geometry", crs=crs), "sections_centerline")
    for name, parts in vec.items():
        raw = _merge(parts, crs)
        put(_areas(_dissolved(raw)), name)
        if name.startswith(("new_inundation", "recession")):
            put(_areas(raw), name + "_by_section")
    return layers


# ---------------------------------------------------------------- tables

def _write_tables(folder: Path, tab, obs, checks, cfg, files) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    tab.to_csv(folder / "section_statistics.csv", index=False, encoding="utf-8-sig")
    tab[tab.segment_id == "CORRIDOR"].to_csv(folder / "corridor_summary.csv", index=False, encoding="utf-8-sig")
    obs.to_csv(folder / "observations.csv", index=False, encoding="utf-8-sig")
    flat_checks = []
    for k, v in checks.items():
        if isinstance(v, dict):
            flat_checks.append({"check": k, "ok": v.get("ok"), "detail": json.dumps({a: b for a, b in v.items() if a != "ok"}, default=str)})
    chk = pd.DataFrame(flat_checks)
    summary = tab[tab.segment_id == "CORRIDOR"].T.reset_index()
    summary.columns = ["quantity", "value"]
    params = pd.DataFrame([{"quantity": f"setting: {k}", "value": str(v)} for k, v in
                           {"baseline": cfg.baseline, "event": cfg.event, "buffer_m": cfg.buffer_m, "section_km": cfg.section_km,
                            "water_method": cfg.water.method, "ndwi_thr": cfg.water.ndwi_thr, "mndwi_thr": cfg.water.mndwi_thr,
                            "awei_thr": cfg.water.awei_thr, "min_valid_cover_pct": cfg.min_valid_cover_pct,
                            "improved_cloud_mask": cfg.cloud.improved, "max_dates_baseline": cfg.max_dates_baseline,
                            "resolution_m": cfg.s2.res_m}.items()])
    with pd.ExcelWriter(folder / "flood_summary.xlsx", engine="openpyxl") as xw:
        pd.concat([summary, params], ignore_index=True).to_excel(xw, sheet_name="Summary", index=False)
        tab.to_excel(xw, sheet_name="Sections", index=False)
        obs.to_excel(xw, sheet_name="Observations", index=False)
        chk.to_excel(xw, sheet_name="Checks", index=False)
        pd.DataFrame([{"column": k, "meaning": v} for k, v in GLOSSARY.items()]).to_excel(xw, sheet_name="Glossary", index=False)
        pd.DataFrame({"limitation": LIMITATIONS}).to_excel(xw, sheet_name="Limitations", index=False)
        for ws in xw.book.worksheets:
            ws.freeze_panes = "A2"
            for c in ws[1]:
                c.font = Font(bold=True)
            for col in ws.columns:
                w = max(len(str(c.value)) if c.value is not None else 0 for c in list(col)[:60])
                ws.column_dimensions[col[0].column_letter].width = min(max(10, w + 2), 70)


# ---------------------------------------------------------------- html report

def _fig_png(tab, vec, polys, crs) -> str:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ok = tab[(tab.segment_id != "CORRIDOR")]
    fig, ax = plt.subplots(1, 2, figsize=(14, 6), gridspec_kw={"width_ratios": [1.1, 1]})
    p = polys.reset_index().merge(ok[["segment_id", "newly_inundated_area_km2_filled", "observation_quality"]], on="segment_id", how="left")
    p.plot(ax=ax[0], column="newly_inundated_area_km2_filled", cmap="OrRd", edgecolor="k", linewidth=.4, legend=True,
           legend_kwds={"label": "new inundation (km2)", "shrink": .6}, missing_kwds={"color": "lightgrey", "label": "no data"})
    raw = _merge(vec.get("new_inundation_filled", []), crs)
    if not raw.empty:
        raw.plot(ax=ax[0], color="#c03000", linewidth=0)
    ax[0].set_title("Newly inundated area by section (best date, cloud gaps filled)"); ax[0].set_aspect("equal"); ax[0].tick_params(labelsize=6)
    x = np.arange(len(ok))
    ax[1].bar(x, ok["newly_inundated_area_km2_filled"].fillna(0), color="#e65014", label="new inundation")
    ax[1].bar(x, -ok["recession_area_km2_filled"].fillna(0), color="#ffd228", label="recession")
    ax[1].set_xticks(x); ax[1].set_xticklabels([s[5:] for s in ok.segment_id], rotation=75, fontsize=7)
    ax[1].set_ylabel("km2"); ax[1].legend(); ax[1].set_title("Per section (km from Haditha)")
    buf = io.BytesIO(); fig.savefig(buf, format="png", dpi=100, bbox_inches="tight"); plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def _water_text(w) -> str:
    if w.method == "turbid":
        return (f"turbid-aware rule: a pixel is water if NDWI is above {w.ndwi_thr:g}, or if NDWI is above {w.turbid_ndwi_lower:g} and "
                f"the pixel is dark in NIR (below {w.dark_nir_max:g}) and in both SWIR bands (below {w.dark_swir1_max:g} and {w.dark_swir2_max:g}). "
                "This keeps sediment-laden water, whose NIR is close to its green reflectance, while bright sand, soil and vegetation stay out. "
                "Pixels accepted only by the relaxed part are counted as near-threshold (uncertain).")
    thr = {"ndwi": w.ndwi_thr, "mndwi": w.mndwi_thr}.get(w.method, w.awei_thr)
    return f"{w.method.upper()} index with threshold {thr:g}."


def _write_html(path: Path, cfg, tab, obs, checks, msgs, prov, png_b64, files, secs) -> None:
    c = tab[tab.segment_id == "CORRIDOR"].iloc[0]
    sec = tab[tab.segment_id != "CORRIDOR"]
    show = ["segment_id", "start_chainage_km", "end_chainage_km", "baseline_water_area_km2", "event_water_area_km2",
            "newly_inundated_area_km2", "newly_inundated_confident_area_km2", "newly_inundated_area_km2_filled",
            "valid_coverage_pct_filled", "recession_area_km2",
            "recession_near_threshold_pct", "net_water_area_change_km2", "newly_inundated_area_dunam",
            "valid_coverage_pct", "observation_quality", "event_best_date", "flags"]
    tbl = sec[show].copy()
    for col in tbl.columns:
        if tbl[col].dtype.kind == "f":
            tbl[col] = tbl[col].round(3)
    th = "".join(f"<th>{html.escape(x)}</th>" for x in show)
    trs = "".join("<tr class='q-%s'>%s</tr>" % (r["observation_quality"], "".join(f"<td>{html.escape(str(r[x]) if pd.notna(r[x]) else '')}</td>" for x in show))
                  for _, r in tbl.iterrows())
    warn = []
    if (sec.observation_quality.isin(["poor", "insufficient", "no_data"])).any():
        warn.append("Some sections have poor or no valid observation (cloud or no imagery). Their figures are minimum values, not zeros.")
    if sec["edge_flag"].fillna(False).astype(bool).any():
        warn.append("Floodwater reaches the corridor boundary in: " + ", ".join(sec.loc[sec["edge_flag"].fillna(False).astype(bool), "segment_id"]) + ". Extent may be underestimated; widen the buffer to check.")
    if (sec.geometry_quality == "coarse_vertices").any():
        warn.append("Sections with a coarse river centerline: " + ", ".join(sec.loc[sec.geometry_quality == "coarse_vertices", "segment_id"]) + ".")
    for flag, text in (("recession_mostly_near_threshold",
                        "Most of the water recession in these sections lies near the classification threshold (for example turbid or shallow water on the event date). Treat it as uncertain, not as confirmed recession: "),
                       ("new_inundation_mostly_near_threshold",
                        "Most of the new inundation in these sections lies near the classification threshold. Use the 'confident' column, not the total: "),
                       ("single_event_date", "Only one usable event date, so best-observed and maximum-observed coincide in: ")):
        hit = [s for s, f in zip(sec["segment_id"], sec["flags"]) if isinstance(f, str) and flag in f]
        if hit:
            warn.append(text + ", ".join(hit))
    warn += [m for m in msgs if m]
    if not checks.get("all_ok", True):
        warn.append("A conservation check failed. See the Checks sheet.")
    if cfg.sensor == "s1":
        images_html = (f'<li>Imagery: Sentinel-1 radiometrically terrain-corrected backscatter (collection sentinel-1-rtc, VV) from the Microsoft '
                       f'Planetary Computer on a {cfg.s2.res_m:g} m grid (EPSG:32638). A {cfg.s1.speckle_px} x {cfg.s1.speckle_px} median filter reduces speckle. Radar passes through clouds.</li>\n'
                       f'<li>Water: backscatter below {cfg.s1.threshold_db:g} dB. Every flood image is compared with baseline images of the same relative orbit; '
                       f'a pixel changes class only if the backscatter also changed by at least {cfg.s1.drop_db:g} dB. Water in the stored optical reference that radar does not see in the baseline counts as water in both periods.</li>')
        limits = [RADAR_LIMIT] + [x for x in LIMITATIONS if not x.startswith(("Water is detected with fixed spectral", "20 m SWIR", "Cloud, shadow and cirrus", "The August baseline"))]
    else:
        limits = LIMITATIONS
        images_html = f"""<li>Imagery: Sentinel-2 L2A from the Microsoft Planetary Computer, bands B02, B03, B04, B08, B11, B12 and SCL, read for the corridor window only and aligned to a {cfg.s2.res_m:g} m grid (EPSG:32638). 20 m SWIR bands are resampled and gain no real detail.</li>
<li>Masking: SCL no-data, saturated, cloud shadow, cloud (medium or high probability) and thin cirrus are excluded{' and grown by ' + str(cfg.cloud.dilate_px) + ' pixels' if cfg.cloud.improved else ''}. Excluded pixels are "unobserved", never dry land.</li>
<li>Water: {_water_text(cfg.water)} Baseline water = water on at least {cfg.water.baseline_freq_min:.0%} of the valid baseline dates (up to {cfg.max_dates_baseline or 'all'} best dates). Pixels with too few valid dates are unobserved. Pixels at the reflectance floor in both green and NIR (very dark, clear deep water) are treated as water candidates and counted as near-threshold; this is a judgement, not a validated rule.</li>"""
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Euphrates inundation change report</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#222;line-height:1.45}}
h1{{font-size:1.5rem}}h2{{font-size:1.15rem;margin-top:1.6em;border-bottom:1px solid #ddd}}table{{border-collapse:collapse;font-size:.8rem;width:100%}}
td,th{{border:1px solid #ddd;padding:3px 6px;text-align:right}}th{{background:#f3f3f3}}td:first-child,td:nth-last-child(1),td:nth-last-child(2),td:nth-last-child(3){{text-align:left}}
.k{{display:flex;gap:12px;flex-wrap:wrap}}.k div{{background:#f6f6f6;border-radius:8px;padding:8px 14px}}.k b{{font-size:1.3rem;display:block}}
.warn{{background:#fff4e0;border-left:4px solid #e69100;padding:6px 12px;margin:6px 0}}.q-poor td,.q-insufficient td,.q-no_data td{{background:#fff0f0}}
.q-fair td{{background:#fffbe6}}img{{max-width:100%}}code{{background:#f3f3f3;padding:0 3px}}</style></head><body>
<h1>Euphrates inundation change: Haditha to Ramadi</h1>
<p>Baseline <b>{cfg.baseline[0]} to {cfg.baseline[1]}</b>. Flood event <b>{cfg.event[0]} to {cfg.event[1]}</b>.
Sections analysed: {len(sec)} ({sec.segment_id.iloc[0]} to {sec.segment_id.iloc[-1]}). Corridor buffer {cfg.buffer_m:.0f} m each side.
Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by Euphrates Inundation Monitor engine {__version__}. Measures surface-water extent only.</p>
<div class="k"><div><b>{c['newly_inundated_area_km2']:.2f} km2</b>newly inundated (best-observed)<br>{c['newly_inundated_area_dunam']:,.0f} dunam</div>
<div><b>{c['newly_inundated_confident_area_km2']:.2f} km2</b>of which not near the threshold (more certain)</div>
<div><b>{c['newly_inundated_area_km2_filled']:.2f} km2</b>newly inundated, best date with cloud gaps filled from other dates ({c['valid_coverage_pct_filled']:.1f}% covered)</div>
<div><b>{c['newly_inundated_area_km2_max']:.2f} km2</b>newly inundated (maximum observed, composite)</div>
<div><b>{c['recession_area_km2']:.2f} km2</b>water recession</div>
<div><b>{c['valid_coverage_pct']:.1f}%</b>valid comparison coverage ({html.escape(str(c['observation_quality']))})</div></div>
{''.join(f'<div class="warn">{html.escape(w)}</div>' for w in warn)}
<h2>Results by section</h2><img alt="map and chart" src="data:image/png;base64,{png_b64}">
<table><tr>{th}</tr>{trs}</table>
<p>Areas in km2 unless stated; 1 dunam = 2,500 m2. Blank or NaN means the section could not be analysed.</p>
<h2>Method</h2><ul>
<li>River route: {html.escape(Path(cfg.route_path).name)}, cut into {cfg.section_km:g} km sections along the river. Section polygons do not overlap, so each flooded pixel is counted once.</li>
{images_html}
<li>Event extent: <b>best-observed</b> = the single date with the most valid coverage of each section. <b>Maximum observed</b> = water on any valid event date, a composite across dates, not one instant and not necessarily the flood peak.</li>
<li>Left out of the analysis: ground more than {cfg.masks.max_height_above_river_m:g} m above the river surface, ground steeper than {cfg.masks.max_slope_deg:g} degrees (Copernicus 30 m DEM) and built-up land (ESA WorldCover). {c.get('excluded_pct', 0):.1f}% of the corridor was left out. Water patches under {cfg.clean.min_water_px} pixels, and new-inundation patches that are tiny, thin, or not connected to the river and more than {cfg.clean.connect_m:g} m from its water, are removed.</li>
<li>Baseline source: {'a stored reference (dry-season water mask built once)' if any(isinstance(v, dict) and v.get('baseline', {}).get('source') == 'stored reference' for v in prov.values()) else 'images downloaded for this run'}. Flood images: the cleanest dates in the flood window are chosen from the scene classification, then only those are downloaded.</li>
<li>New inundation = non-water in the baseline and water in the event, both validly observed. Recession = the reverse. A date needs at least {cfg.min_valid_cover_pct:g}% valid coverage of a section to be used.</li></ul>
<h2>Quality checks</h2><ul>{''.join(f"<li>{'PASS' if v.get('ok') else 'FAIL'}: {html.escape(k)}</li>" for k, v in checks.items() if isinstance(v, dict) and 'ok' in v)}</ul>
<h2>Limitations</h2><ul>{''.join(f'<li>{html.escape(x)}</li>' for x in limits)}</ul>
<h2>Provenance</h2><p>Scene ids and dates per section and period are in <code>metadata.json</code> and <code>tables/observations.csv</code>.
Settings used: <code>config.json</code> in the run folder; re-run it unchanged to repeat the analysis.</p>
</body></html>"""
    path.write_text(doc, encoding="utf-8")


# ---------------------------------------------------------------- driver

def _sha(path: Path) -> str:
    h = hashlib.sha256()
    h.update(Path(path).read_bytes())
    return h.hexdigest()[:16]


def _versions() -> dict:
    out = {"python": sys.version.split()[0], "platform": platform.platform(), "engine": __version__,
           "gdal": gdal.__version__}
    for m in ("numpy", "geopandas", "shapely", "pandas", "scipy", "openpyxl"):
        try:
            out[m] = __import__(m).__version__
        except Exception:
            out[m] = "n/a"
    return out


def write_all(cfg, run_dir: Path, route, sel, polys, corridor, tab, obs, arr, rgb, ggrid, vec, checks, prov, msgs,
              seconds, crs, extras=None) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    files["config"] = str(cfg.save(run_dir / "config.json"))
    files.update(_write_rasters(arr, rgb, ggrid, run_dir / "rasters"))
    layers = _write_vectors(run_dir / "vectors" / "flood_change.gpkg", route, sel, polys, corridor, tab, vec, crs)
    files["flood_change.gpkg"] = str(run_dir / "vectors" / "flood_change.gpkg")
    _write_tables(run_dir / "tables", tab, obs, checks, cfg, files)
    files["tables"] = str(run_dir / "tables")
    files["styles"] = write_styles(run_dir / "styles")
    png = _fig_png(tab, vec, polys, crs)
    (run_dir / "report").mkdir(exist_ok=True)
    _write_html(run_dir / "report" / "flood_report.html", cfg, tab, obs, checks, msgs, prov, png, files, polys)
    files["report"] = str(run_dir / "report" / "flood_report.html")
    if extras:
        from . import report_ar
        sa = _merge(vec.get("study_area", []), crs)
        aoi_geom = compat.union_all(sa.geometry) if not sa.empty else None
        try:
            missed = [polys.geometry[s] for s in tab.loc[(tab.segment_id != "CORRIDOR") & (tab.status != "ok"), "segment_id"]]
            files.update(report_ar.write_report(cfg, run_dir, tab, extras, prov, msgs, arr, rgb, ggrid, aoi_geom, route, seconds, missed))
        except Exception as e:  # the Arabic summary must never cost the analysis
            msgs.append(f"The Arabic summary report could not be written: {e}")
    meta = {"generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "runtime_seconds": seconds,
            "versions": _versions(), "config": cfg.to_dict(),
            "inputs": {"route_file": cfg.route_path, "route_sha256_16": _sha(Path(cfg.route_path)),
                       "stac": s2.STAC_URL, "collection": s2.COLLECTION},
            "provenance_by_section": prov, "checks": checks, "messages": msgs,
            "vector_layers": layers, "raster_class_codes": W.CLASS_NAMES,
            "definitions": {"new_inundation": "non-water in baseline and water in event, both validly observed",
                            "best_observed": "single date with highest valid coverage per section",
                            "max_observed": "water on any valid event date (composite, not an instant, not necessarily peak)"},
            "limitations": LIMITATIONS, "glossary": GLOSSARY, "files": files}
    (run_dir / "metadata.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    files["metadata"] = str(run_dir / "metadata.json")
    return files
