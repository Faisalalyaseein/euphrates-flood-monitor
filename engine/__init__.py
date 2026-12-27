"""Euphrates Inundation Monitor core engine. No QGIS or Streamlit imports allowed in this package."""
from osgeo import gdal  # noqa: F401  load QGIS's GDAL/PROJ DLLs before pyproj/geopandas

__version__ = "5.4.0"
