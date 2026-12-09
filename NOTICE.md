# Data and third-party notices

The code is MIT licensed (see LICENSE). The data it uses and ships keep their own licences:

| Data | Source | Licence / credit |
|---|---|---|
| Sentinel-2 L2A images | Copernicus Sentinel data (ESA), read from the Microsoft Planetary Computer | Free and open (Copernicus). Contains modified Copernicus Sentinel data. |
| `data/euphrates_osm.gpkg` and `data/euphrates_iraq_route.gpkg` (Euphrates line, and a route and 10 km sections derived from it) | OpenStreetMap | (c) OpenStreetMap contributors, Open Database Licence (ODbL) 1.0. Anything derived from these files stays under ODbL. https://www.openstreetmap.org/copyright |
| Heights (used to leave out high ground) | Copernicus DEM GLO-30 | Copernicus, free and open |
| Land cover (used to leave out built-up land) | ESA WorldCover | CC BY 4.0, (c) ESA WorldCover project |
| Stored August reference (`RiverFlood_Reference_*.zip`, if you download it) | Computed from Sentinel-2 images by this tool | Contains modified Copernicus Sentinel data |

The results are estimates from satellite images and are not field-verified.
