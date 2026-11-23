# Sentinel Latest-Scene Monitoring

Modul terpisah untuk mengambil **satu scene individual terbaru** Sentinel-1
dan/atau Sentinel-2 yang beririsan dengan ROI monitoring. Modul ini tidak
mengubah pipeline corridor maupun konfigurasi periode historis.

## Struktur

```text
src/satellite/
  __init__.py
  sentinel_ingestion_service.py

py/satellite/
  __init__.py
  ingest_sentinel.py

data/satellite_monitoring/
  config/roi/sentinel_monitoring_roi.geojson
  sentinel1/YYYYMMDD/
  sentinel2/YYYYMMDD/
  metadata/
```

## Eksekusi

Dari root repository:

```bash
python -m py.satellite.ingest_sentinel
```

Default mengambil Sentinel-1 dan Sentinel-2. Untuk satu sensor:

```bash
python -m py.satellite.ingest_sentinel --sensors S2
python -m py.satellite.ingest_sentinel --sensors S1
```

ROI, output, CRS, dan resolusi dapat diganti jika diperlukan:

```bash
python -m py.satellite.ingest_sentinel \
  --roi data/satellite_monitoring/config/roi/sentinel_monitoring_roi.geojson \
  --sensors S1 S2 \
  --crs EPSG:32647 \
  --scale 10
```

## Dataset dan preprocessing

- Sentinel-2: `COPERNICUS/S2_SR_HARMONIZED`
  - Scene terbaru berdasarkan `system:time_start`.
  - SCL mask: kelas 1, 3, 8, 9, 10, 11.
  - Band B2, B3, B4, B8, B11, B12 dikalikan 0.0001.
  - NDVI, NDMI, MNDWI ditambahkan.
  - Cloud percentage dicatat, tetapi tidak dipakai untuk mengabaikan scene terbaru.
- Sentinel-1: `COPERNICUS/S1_GRD`
  - IW mode, dual polarization VV/VH.
  - Scene terbaru berdasarkan `system:time_start`.
  - VV dan VH diekspor dalam dB; tidak diperlakukan sebagai indeks optik.

## Catatan interpretasi

"Terbaru" berarti scene dengan waktu akuisisi paling baru yang tersedia pada
koleksi GEE dan footprint-nya beririsan dengan ROI. Ini **bukan jaminan** bahwa
scene mencakup seluruh ROI atau bebas awan.

`geometric_roi_coverage_percent` adalah proporsi luas ROI yang tertutup footprint
scene, bukan proporsi piksel valid. Sentinel-2 dapat memiliki awan pada scene
terbaru; metadata cloud percentage dan SCL mask harus diperiksa sebelum analisis.

Jika cakupan kurang dari 100%, raster tetap diekspor pada batas ROI dengan area
di luar footprint/area termaskir sebagai NoData. Modul tidak mundur ke scene
lebih lama secara otomatis.

## Autentikasi dan dependensi

Menggunakan `GEEEngine` yang sudah ada di `src/core/engine.py`, sehingga
konfigurasi `PROJECT_ID` dan autentikasi mengikuti repository. Pastikan
`earthengine-api`, `geemap`, `shapely`, `requests`, dan dependensi project
terpasang pada environment `geo-forensic-env`.

## Batas unduhan

`geemap.ee_export_image` menggunakan mekanisme unduhan GEE. Untuk ROI besar
atau raster multiband, batas ukuran unduhan GEE dapat tercapai. Jika itu terjadi,
langkah berikutnya adalah mengganti backend export menjadi `ee.batch.Export.image`
ke Google Drive/Cloud Storage atau melakukan export per tile; jangan menganggap
file parsial sebagai hasil sukses.
