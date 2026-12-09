# Euphrates Flood Monitor

A QGIS tool that measures **newly flooded surface-water area** along the Euphrates from free Sentinel-2 images.
You pick a stretch of the river (two points on it, or a rectangle drawn over it) and a flood date range (up to 31 days).
The tool finds the clearest images in that range, compares them with the dry-season (August) water of the river, and gives you:

- an **Arabic two-page PDF report** (map, area in km² and dunam, comparison between dates, accuracy indicators) and an editable report layout,
- tables (Excel, CSV), maps (GeoTIFF, GeoPackage) and a ready QGIS project.

It measures **water extent only** (not depth or flow). The numbers are an estimate from satellite images and are **not field-verified**.

أداة QGIS تحسب **المساحة المغمورة حديثاً** على نهر الفرات بصور القمر الصناعي Sentinel-2 المجانية، وتعطيك تقريراً عربياً من صفحتين (PDF) وجداول وخرائط. الشرح بالعربي في آخر هذا الملف.

## Download and install (5 minutes, once)

1. Open the **[Releases](../../releases/latest)** page and download `RiverFlood_Tool_<date>.zip`.
   Optional: also download `RiverFlood_Reference_<date>.zip` (the stored August water of the whole river, so runs do not download August images).
2. Unzip it somewhere fixed, for example `C:\FloodTool`. Not inside OneDrive or Google Drive, and do not move it afterwards (if you do, run step 4 again).
   If you downloaded the reference zip, unzip it into the same place.
3. Close QGIS.
4. Double-click **`Install_Tool.bat`**. It should end with `engine imports OK` in green.
5. Start QGIS: *Plugins > Manage and Install Plugins > Installed* and tick **Euphrates Flood Monitor**
   (if it is not listed: *Settings* tab > tick *Show also experimental plugins*).

**You need:** Windows 10/11, QGIS 3.44 installed in `C:\Program Files\QGIS 3.xx` (the normal installer; 3.44 is the version it was tested on),
internet access while running (no account or key), and about 2 GB of free disk space.

> Using "Code > Download ZIP" instead of the release zip gives you the source only. `Install_Tool.bat` then tries to install the few Python packages it needs
> (`requirements.txt`) with the Python that comes with QGIS. The release zip already contains them, so prefer it.

## Use (every time)

1. Double-click **`Start_Euphrates_Flood.qgz`**: the Euphrates line, a satellite basemap and bookmarks of the main towns, in the right coordinate system (UTM 38N).
   (In any other project: menu *Plugins > Euphrates Flood Monitor > Add the Euphrates river to the map*.)
2. Menu *Plugins > Euphrates Flood Monitor > Flood change analysis*.
3. Choose how to select the area:
   - **two points**: click the upstream and the downstream point near the river (they move onto the river line by themselves), or
   - **a rectangle** drawn over the river: the place where the river enters it is the start, the place where it leaves is the end.
4. Set the flood start and end dates (at most 31 days) and press **Run**.

A stretch of any length is allowed. A stretch longer than 40 km is analysed in parts of 40 km and merged into one report; the tool shows the length and the expected time and asks before it starts.
Field names are in English with an Arabic line under each, and there is an Arabic hint on each field.

## Guide and sample (Arabic)

- [`docs/release/User_Guide_AR_v4.docx`](docs/release/User_Guide_AR_v4.docx): the user guide for non-specialists (install, the steps, reading the results, accuracy, problems and fixes).
- [`docs/release/Diagram_Inputs_Processing_Outputs_AR.pdf`](docs/release/Diagram_Inputs_Processing_Outputs_AR.pdf): one page showing the inputs, the processing and the outputs.
- [`docs/release/Sample_Report_AR.pdf`](docs/release/Sample_Report_AR.pdf): a real two-page report the tool produced (a 30 km stretch near Haditha, 10 to 20 October 2026), so you can see the result before installing.
- `Start_Euphrates_Flood.qgz`: the ready start project (river, basemap, town bookmarks).

## How it works

Inputs (area, dates) → find and read the clearest Sentinel-2 images, mask clouds → classify water, remove false water (high ground, built-up land, patches not connected to the river and more than 100 m from its water) →
compare with the stored August water → areas per date, accuracy indicators → report, tables, maps, project.
A one-page diagram is in the project documentation (Arabic).

## Data and credits

- Satellite images: Copernicus Sentinel-2 (ESA), served by the Microsoft Planetary Computer.
- River line: © OpenStreetMap contributors, [ODbL](https://opendatacommons.org/licenses/odbl/). Heights: Copernicus DEM. Land cover: ESA WorldCover.
- See [NOTICE.md](NOTICE.md).

## Licence

MIT, see [LICENSE](LICENSE). The data above keep their own licences.

## For developers

```
scripts\run_qgis_python.ps1 -m pytest -q tests     # runs the tests with the Python that comes with QGIS
scripts\build_reference.py                          # builds the stored August reference (hours; resumes after an interruption)
scripts\make_start_project.py                       # rebuilds Start_Euphrates_Flood.qgz
scripts\make_package.py                             # builds the release zips
```

The analysis engine (`engine/`) runs as its own process; the QGIS plugin (`qgis_plugin/`) only collects the settings, starts it, and shows the results.

---

## بالعربي

**ماذا تفعل؟** تقارن صور فترة الفيضان (حتى 31 يوماً) بمياه النهر الطبيعية في آب (مرجع مخزّن)، وتحسب المساحة المغمورة حديثاً بالكيلومتر المربع والدونم.
تختار المنطقة بنقطتين على النهر أو بمستطيل فوقه. أي طول مسموح (المقطع الطويل يُحلَّل على أجزاء ويُدمج). تحصل على تقرير PDF عربي من صفحتين وجداول وخرائط ومشروع QGIS.

**التثبيت (مرة واحدة):**
1. من صفحة **Releases** نزّل `RiverFlood_Tool_<التاريخ>.zip` (واختيارياً `RiverFlood_Reference_<التاريخ>.zip`).
2. فكّ الضغط في مكان ثابت مثل `C:\FloodTool`، خارج OneDrive، ولا تنقل المجلد بعد ذلك. فكّ ملف المرجع في نفس المكان.
3. أغلق QGIS ثم انقر نقرتين على `Install_Tool.bat` (ينتهي بعبارة `engine imports OK`).
4. شغّل QGIS: Plugins ثم Manage and Install Plugins ثم Installed وفعّل **Euphrates Flood Monitor**.

**الاستخدام:** افتح `Start_Euphrates_Flood.qgz` ثم من قائمة Plugins اختر Euphrates Flood Monitor ثم «تحليل الغمر»، اختر النقطتين أو ارسم مستطيلاً فوق النهر، وحدّد تاريخ الفيضان ثم Run.

**تنبيه:** النتائج تقدير من صور القمر الصناعي ولم يُتحقق منها ميدانياً. الأداة تقيس مساحة المياه السطحية فقط، لا العمق ولا التصريف.
