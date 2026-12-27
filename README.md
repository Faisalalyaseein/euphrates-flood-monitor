# Euphrates Inundation Monitor

A QGIS plugin that measures **newly inundated surface-water area** along the Euphrates from free Sentinel-2 (optical) or Sentinel-1 (radar) images.
You pick a stretch of the river (two points on it, or a rectangle drawn over it) and a flood date range (up to 31 days).
The plugin compares them with the stored dry-season (August) water of the river, or with a date you choose, and gives you:

- an **Arabic PDF report** (map, area in km² and dunam, comparison between dates, priority places) and an editable report layout,
- an offline **dashboard** in three tabs (statistics, the places, a map with a side list, rectangle measuring, KMZ and printing), a one-page **brief for the manager** and a **KML** of the places for field teams,
- **A3 / A4 maps**, including a strip map for long stretches,
- tables (Excel, CSV), maps (GeoTIFF, GeoPackage) and a ready QGIS project.

It measures **water extent only** (not depth or flow). The numbers are an estimate from satellite images and are **not field-verified**.

أداة (إضافة) QGIS تحسب **المساحة المغمورة حديثاً** على نهر الفرات بصور Sentinel-2 البصرية أو رادار Sentinel-1 المجانية، وتعطيك تقريراً عربياً (PDF) وداشبورد وخرائط وجداول. الشرح بالعربي في آخر هذا الملف.

## Install (2 minutes, once)

**Everything is inside one plugin zip** (the analysis engine, the river line, the stored August water of the whole Iraqi river). There is nothing else to download or run.

1. Download **`euphrates_flood_monitor-5.9.0.zip`** from the **[Releases](../../releases/latest)** page. Do not unzip it.
2. In QGIS: *Plugins > Manage and Install Plugins > **Install from ZIP***, choose the file, press **Install Plugin**.
3. The tool is now in the **Plugins > Euphrates Inundation Monitor** menu (and in the Processing Toolbox under *Inundation monitoring*).

*Or, to get updates automatically:* *Plugins > Manage and Install Plugins > Settings > Add...* and enter
`https://raw.githubusercontent.com/Faisalalyaseein/euphrates-flood-monitor/main/plugins.xml`, then find **Euphrates Inundation Monitor** in the *All* tab.

**You need:** QGIS 3.34 or newer (tested on 3.44 for Windows, the standard installer) and internet access while running (no account or key).
The plugin uses the Python packages that come with QGIS (numpy, scipy, pandas, geopandas, shapely, matplotlib, openpyxl). If your QGIS lacks any,
*Plugins > Euphrates Inundation Monitor > Check requirements* tells you which and how to add them.

## Use (every time)

1. Press the tool's icon in the toolbar (or *Plugins > Euphrates Inundation Monitor*): a panel opens on the side. The button at its top switches between Arabic and English: the screens, the PDF report and the dashboard. The manager brief, field file and printed maps are in Arabic.
2. **Area:** two points near the river (they move onto the river line by themselves), or a rectangle drawn over it.
3. **Inundation week** (at most 31 days) and the images: Sentinel-2 (optical, blocked by clouds) or Sentinel-1 (radar, sees through clouds).
4. Press **Run**. The result tab shows the area and opens the report, the review table, the dashboard, the maps and the brief. Other choices are under **More**.
5. While it runs the panel shows the stage, the section, how many images were downloaded or were already on the computer, and an activity log you can copy.
6. **Share a result:** *Export the result* packs it into one zip (with the images if you want); *Open a received result* shows it on another computer without repeating the analysis.

A stretch longer than 40 km is analysed in parts and merged into one report. The first run downloads the images (kept for next time; the panel shows the size of this cache and can empty it).

**Read the results with care**

- The numbers are estimates from satellite images and are **not field-verified**.
- **Radar** can read smooth ground (bare soil, sand, asphalt) as water, and may miss water under palms or reeds. Where a clear optical picture exists the tool shows how much of the radar result it also sees.
- Use **Review the result** to remove wrong patches or draw missing ones before you send a report.

## Guide and sample (Arabic)

The guide, the diagram and the sample report were written for version 1.1.0 and do not yet describe the panel, radar, review, priority, dashboard or maps.

- [`docs/release/User_Guide_AR_v5.docx`](docs/release/User_Guide_AR_v5.docx): the user guide (install, the steps, reading the results, accuracy, problems and fixes).
- [`docs/release/Diagram_Inputs_Processing_Outputs_AR.pdf`](docs/release/Diagram_Inputs_Processing_Outputs_AR.pdf): one page showing the inputs, the processing and the outputs.
- [`docs/release/Sample_Report_AR.pdf`](docs/release/Sample_Report_AR.pdf): a real two-page report the tool produced (a 30 km stretch near Haditha, 10 to 20 October 2026).

## How it works

Inputs (area, dates) → find and read the Sentinel-2 or Sentinel-1 images, mask clouds → classify water, remove false water (high ground, built-up land, patches not connected to the river and more than 100 m from its water) →
compare with the stored August water or a chosen date → areas per date, priority places → review → report, dashboard, maps, tables, project.

## Data and credits

- Satellite images: Copernicus Sentinel-2 and Sentinel-1 (ESA), served by the Microsoft Planetary Computer.
- River line: © OpenStreetMap contributors, [ODbL](https://opendatacommons.org/licenses/odbl/). Heights: Copernicus DEM. Land cover: ESA WorldCover.
- District boundaries: UN OCHA [COD-AB Iraq](https://data.humdata.org/dataset/cod-ab-irq) (CC BY-IGO), simplified; approximate, not official limits.
- See [NOTICE.md](NOTICE.md).

## Licence

MIT, see [LICENSE](LICENSE). The data above keep their own licences.

## For developers

```
scripts\run_qgis_python.ps1 -m pytest -q tests     # tests, with the Python that comes with QGIS (needs pytest: pip install pytest)
python scripts\build_plugin_zip.py                  # builds the plugin zip and plugins.xml into ..\_send
python scripts\build_reference.py                   # builds the stored August reference (hours; resumes after an interruption)
```

The analysis engine (`engine/`) runs as its own process with the Python of QGIS; the QGIS plugin (`qgis_plugin/`) only collects the settings, starts it, and shows the results.
The engine talks to the Planetary Computer with the Python standard library only (`engine/stac.py`), so the plugin needs no extra packages.

---

## بالعربي

**ماذا تفعل؟** تحسب المساحة المغمورة حديثاً على نهر الفرات (بالكيلومتر المربع والدونم) خلال أسبوع أو فترة تختارها (حتى 31 يوماً)، مقارنة بمياه آب المخزّنة أو بتاريخ تختاره.
صور بصرية (Sentinel-2) أو رادار (Sentinel-1) للأيام الغائمة. تحصل على تقرير عربي PDF، وداشبورد، وموقف للمدير بصفحة واحدة، وملف KML للفرق الميدانية، وخرائط A3 وA4.

**التثبيت (دقيقتان، مرة واحدة):** كل شي داخل ملف واحد.
1. من صفحة **Releases** نزّل `euphrates_flood_monitor-5.9.0.zip` (لا تفكّه).
2. من QGIS: Plugins ثم Manage and Install Plugins ثم **Install from ZIP**، اختر الملف ثم Install Plugin.
3. أعد تشغيل QGIS إذا كانت نسخة قديمة مثبّتة.

**الاستخدام:** افتح لوحة الأداة (زر English / العربية بأعلاها يغيّر لغة الشاشات والتقرير والداشبورد؛ موقف المدير والخرائط المطبوعة عربية)، اختر نقطتين على النهر أو مستطيلاً فوقه، حدّد أسبوع الغمر ونوع الصور، ثم «شغّل التحليل».
راجع النتيجة واحذف البقع الخاطئة قبل إرسال أي تقرير.

**أثناء التشغيل** تعرض اللوحة المرحلة والقطاع وكم صورة نزلت من الإنترنت وكم كانت مخزّنة، ومعها سجل عمليات تقدر تنسخه.
**مشاركة النتيجة:** «صدّر النتيجة» يجمعها بملف مضغوط واحد (مع الصور إذا أردت)، و«افتح نتيجة مستلمة» يعرضها على حاسوب آخر بدون إعادة التحليل.

**تنبيه:** النتائج تقدير من صور القمر الصناعي ولم يُتحقق منها ميدانياً. الرادار قد يقرأ الأرض الملساء ماءً. الأداة تقيس مساحة المياه السطحية فقط، لا العمق ولا التصريف.
الدليل المرفق كُتب للإصدار 1.1.0 ولا يشرح الإضافات الجديدة.
