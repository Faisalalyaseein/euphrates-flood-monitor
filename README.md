# Euphrates Flood Monitor

A QGIS plugin that measures **newly flooded surface-water area** along the Euphrates from free Sentinel-2 images.
You pick a stretch of the river (two points on it, or a rectangle drawn over it) and a flood date range (up to 31 days).
The plugin finds the clearest images in that range, compares them with the dry-season (August) water of the river, and gives you:

- an **Arabic two-page PDF report** (map, area in km² and dunam, comparison between dates, accuracy indicators) and an editable report layout,
- tables (Excel, CSV), maps (GeoTIFF, GeoPackage) and a ready QGIS project.

It measures **water extent only** (not depth or flow). The numbers are an estimate from satellite images and are **not field-verified**.

أداة (إضافة) QGIS تحسب **المساحة المغمورة حديثاً** على نهر الفرات بصور القمر الصناعي Sentinel-2 المجانية، وتعطيك تقريراً عربياً من صفحتين (PDF) وجداول وخرائط. الشرح بالعربي في آخر هذا الملف.

## Install (2 minutes, once)

**Everything is inside one plugin zip** (the analysis engine, the river line, the stored August water of the whole Iraqi river). There is nothing else to download or run.

1. Download **`euphrates_flood_monitor-1.1.0.zip`** from the **[Releases](../../releases/latest)** page. Do not unzip it.
2. In QGIS: *Plugins > Manage and Install Plugins > **Install from ZIP***, choose the file, press **Install Plugin**.
3. The tool is now in the **Plugins > Euphrates Flood Monitor** menu (and in the Processing Toolbox under *Flood monitoring*).

*Or, to get updates automatically:* *Plugins > Manage and Install Plugins > Settings > Add...* and enter
`https://raw.githubusercontent.com/Faisalalyaseein/euphrates-flood-monitor/main/plugins.xml`, then find **Euphrates Flood Monitor** in the *All* tab.

**You need:** QGIS 3.34 or newer (tested on 3.44 for Windows, the standard installer) and internet access while running (no account or key).
The plugin uses the Python packages that come with QGIS (numpy, scipy, pandas, geopandas, shapely, matplotlib, openpyxl). If your QGIS lacks any,
*Plugins > Euphrates Flood Monitor > Check requirements* tells you which and how to add them.

## Use (every time)

1. *Plugins > Euphrates Flood Monitor > **Start a new flood project***: the Euphrates line, a satellite basemap and bookmarks of the main towns, in the right coordinate system (UTM 38N).
   (In an existing project use *Add the Euphrates river to the map*. The tool works without the river layer; it only helps you click.)
2. *Plugins > Euphrates Flood Monitor > **Flood change analysis***.
3. Choose how to select the area:
   - **two points**: click the upstream and the downstream point near the river (they move onto the river line by themselves), or
   - **a rectangle** drawn over the river: the place where the river enters it is the start, the place where it leaves is the end.
4. Set the flood start and end dates (at most 31 days) and press **Run**. The Arabic PDF report opens when it finishes.

A stretch of any length is allowed. A stretch longer than 40 km is analysed in parts of 40 km and merged into one report; the tool shows the length and the expected time and asks before it starts.
Field names are in English with an Arabic line under each, and there is an Arabic hint on each field. The first run downloads the images for your stretch (kept for next time).

## Guide and sample (Arabic)

- [`docs/release/User_Guide_AR_v5.docx`](docs/release/User_Guide_AR_v5.docx): the user guide (install, the steps, reading the results, accuracy, problems and fixes).
- [`docs/release/Diagram_Inputs_Processing_Outputs_AR.pdf`](docs/release/Diagram_Inputs_Processing_Outputs_AR.pdf): one page showing the inputs, the processing and the outputs.
- [`docs/release/Sample_Report_AR.pdf`](docs/release/Sample_Report_AR.pdf): a real two-page report the tool produced (a 30 km stretch near Haditha, 10 to 20 October 2026).

## How it works

Inputs (area, dates) → find and read the clearest Sentinel-2 images, mask clouds → classify water, remove false water (high ground, built-up land, patches not connected to the river and more than 100 m from its water) →
compare with the stored August water → areas per date, accuracy indicators → report, tables, maps, project.

## Data and credits

- Satellite images: Copernicus Sentinel-2 (ESA), served by the Microsoft Planetary Computer.
- River line: © OpenStreetMap contributors, [ODbL](https://opendatacommons.org/licenses/odbl/). Heights: Copernicus DEM. Land cover: ESA WorldCover.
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

**ماذا تفعل؟** تقارن صور فترة الفيضان (حتى 31 يوماً) بمياه النهر الطبيعية في آب (مرجع مخزّن)، وتحسب المساحة المغمورة حديثاً بالكيلومتر المربع والدونم.
تختار المنطقة بنقطتين على النهر أو بمستطيل فوقه. أي طول مسموح (المقطع الطويل يُحلَّل على أجزاء ويُدمج). تحصل على تقرير PDF عربي من صفحتين وجداول وخرائط ومشروع QGIS.

**التثبيت (دقيقتان، مرة واحدة):** كل شي داخل ملف واحد، لا تحتاج تنزيل شي ثاني.
1. من صفحة **Releases** نزّل `euphrates_flood_monitor-1.1.0.zip` (لا تفكّه).
2. من QGIS: Plugins ثم Manage and Install Plugins ثم **Install from ZIP**، اختر الملف ثم Install Plugin.
3. تجد الأداة بقائمة Plugins ثم Euphrates Flood Monitor.

**الاستخدام:** من القائمة اختر «ابدأ مشروعاً جديداً» (النهر وخريطة الأقمار والمدن جاهزة)، ثم «تحليل الغمر»، واختر النقطتين أو ارسم مستطيلاً فوق النهر، وحدّد تاريخ الفيضان ثم Run.
إذا طلعت رسالة بنواقص (مكتبات بايثون) فاستخدم «فحص المتطلبات» من نفس القائمة.

**تنبيه:** النتائج تقدير من صور القمر الصناعي ولم يُتحقق منها ميدانياً. الأداة تقيس مساحة المياه السطحية فقط، لا العمق ولا التصريف.
