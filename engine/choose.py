"""Which satellite to use, and why. Sentinel-2 (optical) is preferred; radar is used when it would otherwise miss the flood.

A search only: no image is downloaded. Cloud is the figure published for the whole image tile, so it is a guide for the river.
"""
from __future__ import annotations

from datetime import date, timedelta

CLEAR_PCT = 20.0         # an optical date with at most this much cloud
COVER_PCT = 80.0         # ... that covers at least this much of the stretch
SHOW_PCT = 10.0          # dates that cover less than this are not listed


def decide(optical: list, radar: list) -> tuple[str, str]:
    """(sensor, reason code). optical: [{date, cloud_pct, cover_pct}], radar: [{date}] with ISO dates."""
    clear = sorted(r["date"] for r in optical if r["cloud_pct"] <= CLEAR_PCT and r["cover_pct"] >= COVER_PCT)
    passes = sorted(r["date"] for r in radar)
    if clear and (not passes or date.fromisoformat(clear[-1]) >= date.fromisoformat(passes[-1]) - timedelta(days=1)):
        return "s2", "clear"
    if passes:
        return "s1", "older" if clear else "cloudy"
    return "s2", "no_radar"


def sentence(note: dict, english_: bool = False) -> str:
    """Why this satellite, with the dates, in one or two sentences."""
    if not note:
        return ""
    used, code = note.get("chosen"), note.get("code")
    optical = [r for r in note.get("optical") or [] if r["cover_pct"] >= SHOW_PCT]   # a sliver at the edge says nothing
    listed = ", ".join(f"{r['date']} ({r['cloud_pct']:.0f}%)" for r in sorted(optical, key=lambda r: r["date"]))
    clear = sorted(r["date"] for r in optical if r["cloud_pct"] <= CLEAR_PCT and r["cover_pct"] >= COVER_PCT)
    asked = note.get("requested", "auto") != "auto"
    if english_:
        seen = f"Sentinel-2 in this period (date and cloud): {listed}." if optical else "No Sentinel-2 image in this period."
        if asked:
            why = ("Radar" if used == "s1" else "Sentinel-2 (optical)") + " was chosen by the user."
            if used == "s1" and code == "clear" and clear:
                why += f" A clear Sentinel-2 image ({clear[-1]}) exists and is preferable."
            elif used == "s1" and code == "older":
                why += f" The latest clear Sentinel-2 image ({clear[-1]}) is older than the radar passes and may miss the water."
        elif used == "s2":
            why = "Sentinel-2 (optical) was used: it has a clear image late enough." if code == "clear" else "Sentinel-2 (optical) was used."
        elif code == "older":
            why = f"Radar was used: the latest clear Sentinel-2 image ({clear[-1]}) is older than the radar passes and may miss the water."
        else:
            why = "Radar was used: no Sentinel-2 image of this period was clear enough."
        return f"{why} {seen}"
    ltr = lambda t: f"\u202a{t}\u202c"                        # dates keep their order inside an Arabic sentence
    latest = ltr(clear[-1]) if clear else ""
    seen = f"صور Sentinel-2 في هذه الفترة (التاريخ ونسبة الغيوم): {ltr(listed)}." if optical else "لا توجد صورة Sentinel-2 في هذه الفترة."
    if asked:
        why = "اختار المستخدم " + ("رادار Sentinel-1." if used == "s1" else "Sentinel-2 البصري.")
        if used == "s1" and code == "clear" and clear:
            why += f" توجد صورة Sentinel-2 صافية بتاريخ {latest} وهي الأفضل."
        elif used == "s1" and code == "older":
            why += f" أحدث صورة Sentinel-2 صافية بتاريخ {latest}، وهي أقدم من صور الرادار وقد لا تكون رأت الماء."
    elif used == "s2":
        why = "استُعمل Sentinel-2 البصري لأن له صورة صافية غير قديمة." if code == "clear" else "استُعمل Sentinel-2 البصري."
    elif code == "older":
        why = f"استُعمل الرادار لأن أحدث صورة Sentinel-2 صافية بتاريخ {latest}، وهي أقدم من صور الرادار وقد لا تكون رأت الماء."
    else:
        why = "استُعمل الرادار لأن صور Sentinel-2 في هذه الفترة غائمة."
    return f"{why} {seen}"


def build(line, buffer_m: float, crs: str, event: tuple, requested: str, cfg_s2) -> dict:
    """The note saved with a run: the images that exist for the period, what was chosen and why. Network: a catalogue search."""
    from dataclasses import replace
    from . import s1, s2
    region = line.buffer(buffer_m)
    start, end = (date.fromisoformat(x) for x in event)
    scenes, _ = s2.search_scenes(region, crs, start, end, replace(cfg_s2, max_scene_cloud_pct=100.0))
    optical = []
    if scenes:
        for _, r in s2.scenes_table(scenes, region, crs).iterrows():
            optical.append({"date": r["date"].isoformat(), "cloud_pct": float(r["tile_cloud_mean_pct"]), "cover_pct": float(r["footprint_cover_pct"])})
    found = s1.search(region, crs, start, end)
    radar = [{"date": r["date"].isoformat()} for r in s1.dates_table(found, region, crs)] if found else []
    chosen, code = decide(optical, radar)
    if requested != "auto":                                       # the user's choice stands; the code still says what the dates show
        chosen = requested
    return {"requested": requested, "chosen": chosen, "code": code, "optical": optical, "radar": radar}
