# Data and third-party notices

The code is MIT licensed (see LICENSE). The data it uses and ships keep their own licences:

| Data | Source | Licence / credit |
|---|---|---|
| Sentinel-1 RTC radar images | Copernicus Sentinel data (ESA), read from the Microsoft Planetary Computer | Free and open (Copernicus). Contains modified Copernicus Sentinel data. |
| Cairo font (`engine/web/brand/Cairo-*.ttf`) | https://github.com/Gue3bara/Cairo | SIL Open Font License 1.1, see `engine/web/brand/OFL_Cairo.txt` |
| Sentinel-2 L2A images | Copernicus Sentinel data (ESA), read from the Microsoft Planetary Computer | Free and open (Copernicus). Contains modified Copernicus Sentinel data. |
| `data/euphrates_osm.gpkg` and `data/euphrates_iraq_route.gpkg` (Euphrates line, and a route and 10 km sections derived from it) | OpenStreetMap | (c) OpenStreetMap contributors, Open Database Licence (ODbL) 1.0. Anything derived from these files stays under ODbL. https://www.openstreetmap.org/copyright |
| `data/admin_boundaries.gpkg` (governorates, districts and sub-districts near the river, simplified) | UN OCHA, Humanitarian Data Exchange, "Iraq - Subnational Administrative Boundaries" (COD-AB, valid 2019-06-03) | Creative Commons Attribution for Intergovernmental Organisations (CC BY-IGO). https://data.humdata.org/dataset/cod-ab-irq. An open reference, not the official limits. |
| `data/landmarks.json` (Syrian border point, Haditha dam, Ramadi, Fallujah and Hindiya barrages) | OpenStreetMap contributors, read 2026-12-27 | ODbL 1.0. Positions are approximate. |
| Heights (used to leave out high ground) | Copernicus DEM GLO-30 | Copernicus, free and open |
| Land cover (used to leave out built-up land) | ESA WorldCover | CC BY 4.0, (c) ESA WorldCover project |
| Leaflet 1.9.4 (`engine/web/leaflet.js`, `leaflet.css`, the map inside the dashboard) | https://leafletjs.com | BSD 2-Clause, (c) Vladimir Agafonkin, CloudMade |
| Esri World Imagery (only when the user switches it on in the dashboard; not shipped) | Esri | Esri terms of use; credit: Esri, Maxar, Earthstar Geographics |
| Stored August reference (`RiverFlood_Reference_*.zip`, if you download it) | Computed from Sentinel-2 images by this tool | Contains modified Copernicus Sentinel data |

The results are estimates from satellite images and are not field-verified.
