"""Genuine Sentinel-2 L2A satellite retrieval and polygon band-math index calculation.

Queries Element84 EarthSearch STAC COGs, masks clouds/shadows/nodata using Scene Classification
Layer (SCL), applies STAC scale/offset factors to BOA reflectance, clips strictly to each
registered GeoJSON polygon in local WGS84 UTM coordinates, and computes mean NDVI and MNDWI.
Never fabricates synthetic observations when real clear-sky imagery is unavailable.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from tempfile import NamedTemporaryFile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pyproj
import rasterio
import requests
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.transform import Affine
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window, from_bounds
from shapely.geometry import Polygon, box, shape
from shapely.ops import transform as shapely_transform

# Configure GDAL curl behavior cleanly for COG windowed HTTP range reads
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.tiff,.TIF,.TIFF")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "2")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "1")
os.environ.setdefault("GDAL_HTTP_TIMEOUT", "20")
os.environ.setdefault("GDAL_HTTP_CONNECTTIMEOUT", "10")

EARTHSEARCH_STAC_URL = "https://earth-search.aws.element84.com/v1/search"
CACHE_PATH = Path(__file__).resolve().parent.parent / "cache" / "real_satellite_observations.json"

# Sentinel-2 SCL classes considered clear surface observations
# 2=Dark/Shadowed veg, 4=Vegetation, 5=Not-vegetated, 6=Water, 7=Unclassified low-prob
S2_CLEAR_SCL_CLASSES = (2, 4, 5, 6, 7)

# Verified non-mangrove tidal mudflat / sparse shoal reference patches in Pichavaram estuary
# Screened on multi-year Sentinel-2 L2A scenes (NDVI ~ -0.05..0.28) to avoid vegetated terrestrial bias.
PICHAVARAM_CONTROL_PATCHES: tuple[tuple[str, float, float], ...] = (
    ("CTRL-MUD-01", 79.7910, 11.4135),
    ("CTRL-MUD-02", 79.7728, 11.4255),
    ("CTRL-MUD-03", 79.7860, 11.4210),
    ("CTRL-MUD-04", 79.7845, 11.4235),
    ("CTRL-MUD-05", 79.7745, 11.4455),
)


def geometry_hash(geometry_geojson: str | dict[str, Any]) -> str:
    """Stable hash of canonical GeoJSON polygon so cached obs invalidate if geometry changes."""
    obj = json.loads(geometry_geojson) if isinstance(geometry_geojson, str) else geometry_geojson
    canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _utm_epsg_for_lonlat(lon: float, lat: float) -> int:
    zone = max(1, min(60, int(math.floor((lon + 180.0) / 6.0)) + 1))
    return (32600 + zone) if lat >= 0.0 else (32700 + zone)


def _project_geom_to_utm(geom_wgs84: Any, epsg: int) -> Any:
    transformer = pyproj.Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    return shapely_transform(transformer.transform, geom_wgs84)


def _build_utm_grid_for_geometries(
    geoms_wgs84: list[Any],
    resolution_m: float = 10.0,
) -> tuple[int, rasterio.CRS, Affine, int, int, tuple[float, float, float, float]]:
    """Build a snapped metric UTM grid enclosing all supplied WGS84 geometries."""
    xs = [g.centroid.x for g in geoms_wgs84]
    ys = [g.centroid.y for g in geoms_wgs84]
    epsg = _utm_epsg_for_lonlat(float(np.mean(xs)), float(np.mean(ys)))
    utm_geoms = [_project_geom_to_utm(g, epsg) for g in geoms_wgs84]

    minx = min(g.bounds[0] for g in utm_geoms)
    miny = min(g.bounds[1] for g in utm_geoms)
    maxx = max(g.bounds[2] for g in utm_geoms)
    maxy = max(g.bounds[3] for g in utm_geoms)

    snap_minx = math.floor(minx / resolution_m) * resolution_m - 20.0
    snap_miny = math.floor(miny / resolution_m) * resolution_m - 20.0
    snap_maxx = math.ceil(maxx / resolution_m) * resolution_m + 20.0
    snap_maxy = math.ceil(maxy / resolution_m) * resolution_m + 20.0

    width = max(1, int(round((snap_maxx - snap_minx) / resolution_m)))
    height = max(1, int(round((snap_maxy - snap_miny) / resolution_m)))
    if width > 1200 or height > 1200:
        raise ValueError(f"AOI extent ({width}x{height} px) exceeds 1200x1200 processing bound.")

    transform = Affine.translation(snap_minx, snap_maxy) @ Affine.scale(resolution_m, -resolution_m)
    crs = rasterio.CRS.from_epsg(epsg)
    return epsg, crs, transform, width, height, (snap_minx, snap_miny, snap_maxx, snap_maxy)


def _read_window_to_grid(
    href: str,
    dst_crs: rasterio.CRS,
    dst_transform: Affine,
    width: int,
    height: int,
    bounds_utm: tuple[float, float, float, float],
    resampling: Resampling,
    fill_value: float = np.nan,
) -> np.ndarray:
    """Read a remote Sentinel-2 COG window with retry and reproject onto target grid."""
    dst = np.full((height, width), fill_value, dtype=np.float32)
    last_err: Exception | None = None
    for attempt in range(1, 4):
        try:
            with rasterio.open(href) as src:
                src_bounds = transform_bounds(dst_crs, src.crs, *bounds_utm, densify_pts=16)
                win = from_bounds(*src_bounds, transform=src.transform)
                col_off = max(0, int(math.floor(win.col_off)) - 2)
                row_off = max(0, int(math.floor(win.row_off)) - 2)
                col_end = min(src.width, int(math.ceil(win.col_off + win.width)) + 2)
                row_end = min(src.height, int(math.ceil(win.row_off + win.height)) + 2)
                if col_end <= col_off or row_end <= row_off:
                    return dst
                clipped_win = Window(col_off, row_off, col_end - col_off, row_end - row_off)
                src_arr = src.read(1, window=clipped_win)
                src_transform = src.window_transform(clipped_win)
                reproject(
                    source=src_arr,
                    destination=dst,
                    src_transform=src_transform,
                    src_crs=src.crs,
                    src_nodata=src.nodata,
                    dst_transform=dst_transform,
                    dst_crs=dst_crs,
                    dst_nodata=fill_value,
                    resampling=resampling,
                )
                return dst
        except rasterio.errors.RasterioIOError as exc:
            last_err = exc
            if attempt < 3:
                time.sleep(1.5 * attempt)
    if last_err is not None:
        raise last_err
    return dst


def _search_stac_seasonal_scenes(
    bbox_geom: dict[str, Any],
    start_year: int = 2019,
    end_year: int | None = None,
    max_cloud_cover_pct: float = 35.0,
) -> tuple[list[dict[str, Any]], bool]:
    """Query EarthSearch for up to 2 clear distinct-date scenes per year (dry & post-monsoon)."""
    if end_year is None:
        end_year = date.today().year

    today_str = date.today().isoformat()
    selected: list[dict[str, Any]] = []
    seen_dates: set[str] = set()
    failed = False
    windows = [
        (f"{year}-{start}", min(f"{year}-{end}", today_str))
        for year in range(start_year, end_year + 1)
        for start, end in (("01-01", "05-31"), ("06-01", "12-31"))
        if f"{year}-{start}" <= today_str
    ]

    def search(window: tuple[str, str]) -> list[dict[str, Any]] | None:
        try:
            return _search_stac_window(
                json.dumps(bbox_geom, sort_keys=True), *window,
                max_cloud_cover_pct, int(time.time() // 3600),
            )
        except requests.RequestException:
            return None
        except (ValueError, KeyError, TypeError):
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        for features in pool.map(search, windows):
            if features is None:
                failed = True
                continue
            for item in features:
                assets = item.get("assets", {})
                if not all(b in assets for b in ("red", "green", "nir", "swir16", "scl")):
                    continue
                day = str(item.get("properties", {}).get("datetime", ""))[:10]
                if not day or day in seen_dates:
                    continue
                seen_dates.add(day)
                selected.append(item)
                break

    selected.sort(key=lambda it: str(it.get("properties", {}).get("datetime", "")))
    return selected, failed


@lru_cache(maxsize=256)
def _search_stac_window(
    bounds: str, start: str, end: str, cloud_limit: float, hour_bucket: int,
) -> list[dict[str, Any]]:
    response = requests.post(
        EARTHSEARCH_STAC_URL,
        json={
            "collections": ["sentinel-2-l2a"],
            "intersects": json.loads(bounds),
            "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
            "query": {"eo:cloud_cover": {"lt": cloud_limit}},
            "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}],
            "limit": 5,
        },
        timeout=(5, 15),
    )
    response.raise_for_status()
    features = response.json()["features"]
    if not isinstance(features, list):
        raise ValueError("EarthSearch returned an invalid feature list")
    return features


def _extract_scene_indices_on_grid(
    item: dict[str, Any],
    dst_crs: rasterio.CRS,
    dst_transform: Affine,
    width: int,
    height: int,
    bounds_utm: tuple[float, float, float, float],
) -> dict[str, Any] | None:
    """Download S2 SCL + B03/B04/B08/B11 for one STAC scene and compute NDVI & MNDWI grids."""
    assets = item.get("assets", {})
    scl_raw = _read_window_to_grid(
        assets["scl"]["href"],
        dst_crs,
        dst_transform,
        width,
        height,
        bounds_utm,
        Resampling.nearest,
        fill_value=0.0,
    )
    scl = np.rint(np.nan_to_num(scl_raw, nan=0.0)).astype(np.uint8)
    clear_scl = np.isin(scl, S2_CLEAR_SCL_CLASSES)
    if not np.any(clear_scl):
        return None

    props = item.get("properties", {})
    boa_offset_already_applied = bool(props.get("earthsearch:boa_offset_applied"))

    band_arrays: dict[str, np.ndarray] = {}
    for band in ("green", "red", "nir", "swir16"):
        asset = assets[band]
        rb = (asset.get("raster:bands") or [{}])[0]
        scale = float(rb.get("scale", 0.0001))
        # EarthSearch STAC metadata leaves offset=-0.1 even when earthsearch:boa_offset_applied is True
        raw_offset = rb.get("offset")
        offset = 0.0 if boa_offset_already_applied else float(raw_offset if raw_offset is not None else 0.0)
        dn = _read_window_to_grid(
            asset["href"],
            dst_crs,
            dst_transform,
            width,
            height,
            bounds_utm,
            Resampling.bilinear,
            fill_value=np.nan,
        )
        invalid = ~np.isfinite(dn) | (dn <= 0.5)
        refl = np.clip(dn * scale + offset, 0.0, 1.5).astype(np.float32)
        refl[invalid] = np.nan
        band_arrays[band] = refl

    nir = band_arrays["nir"]
    red = band_arrays["red"]
    green = band_arrays["green"]
    swir = band_arrays["swir16"]

    finite_all = (
        clear_scl
        & np.isfinite(nir)
        & np.isfinite(red)
        & np.isfinite(green)
        & np.isfinite(swir)
    )

    ndvi = np.full((height, width), np.nan, dtype=np.float32)
    mndwi = np.full((height, width), np.nan, dtype=np.float32)

    ndvi_den = nir + red
    ndvi_ok = finite_all & (np.abs(ndvi_den) > 1e-6)
    ndvi[ndvi_ok] = np.clip((nir[ndvi_ok] - red[ndvi_ok]) / ndvi_den[ndvi_ok], -1.0, 1.0)

    mndwi_den = green + swir
    mndwi_ok = finite_all & (np.abs(mndwi_den) > 1e-6)
    mndwi[mndwi_ok] = np.clip((green[mndwi_ok] - swir[mndwi_ok]) / mndwi_den[mndwi_ok], -1.0, 1.0)

    valid_mask = finite_all & np.isfinite(ndvi) & np.isfinite(mndwi)
    props = item.get("properties", {})
    return {
        "scene_id": str(item.get("id")),
        "acquisition_date": str(props.get("datetime", "")),
        "date_ym": str(props.get("datetime", ""))[:7],
        "scene_cloud_cover_pct": round(float(props.get("eo:cloud_cover", 0.0)), 2),
        "ndvi": ndvi,
        "mndwi": mndwi,
        "scl": scl,
        "valid_mask": valid_mask,
    }


def _clip_stats_for_mask(scene_data: dict[str, Any], mask: np.ndarray) -> dict[str, Any]:
    total_px = int(np.sum(mask))
    if total_px == 0:
        return {"aoi_pixels": 0, "clear_pixels": 0, "valid_pixel_ratio": 0.0, "ndvi": None, "mndwi": None}
    valid = mask & scene_data["valid_mask"]
    clear_px = int(np.sum(valid))
    ratio = round(clear_px / total_px, 4)
    if clear_px == 0:
        return {
            "aoi_pixels": total_px,
            "clear_pixels": 0,
            "valid_pixel_ratio": 0.0,
            "ndvi": None,
            "mndwi": None,
        }
    return {
        "aoi_pixels": total_px,
        "clear_pixels": clear_px,
        "valid_pixel_ratio": ratio,
        "ndvi": round(float(np.mean(scene_data["ndvi"][valid])), 4),
        "mndwi": round(float(np.mean(scene_data["mndwi"][valid])), 4),
    }


def _load_cache() -> dict[str, Any]:
    try:
        stat = CACHE_PATH.stat()
        return _read_cache(CACHE_PATH, stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=2)
def _read_cache(path: Path, modified_ns: int, size: int) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _save_cache(cache: dict[str, Any]) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=CACHE_PATH.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        path = Path(tmp.name)
        try:
            json.dump(cache, tmp, indent=2)
            tmp.close()
            path.replace(CACHE_PATH)
        finally:
            tmp.close()
            path.unlink(missing_ok=True)


def _control_polygons_near(center_lon: float, center_lat: float) -> list[tuple[str, Polygon]]:
    """Return Pichavaram mudflat control polygons if plot is in corridor, else 4 surrounding non-overlapping ring patches."""
    if 79.70 <= center_lon <= 79.86 and 11.35 <= center_lat <= 11.50:
        return [
            (cid, box(lon - 0.0012, lat - 0.0012, lon + 0.0012, lat + 0.0012))
            for cid, lon, lat in PICHAVARAM_CONTROL_PATCHES
        ]
    # For arbitrary coordinates outside Pichavaram, sample nearby offset coastal control patches
    offsets = [(0.008, 0.0), (-0.008, 0.0), (0.0, 0.008), (0.0, -0.008)]
    return [
        (f"CTRL-LOCAL-{i+1:02d}", box(center_lon + dx - 0.001, center_lat + dy - 0.001, center_lon + dx + 0.001, center_lat + dy + 0.001))
        for i, (dx, dy) in enumerate(offsets)
    ]


def fetch_and_cache_batch_observations(claims: list[dict[str, Any]], *, refresh: bool = False) -> dict[str, Any]:
    """Fetch real Sentinel-2 observations for all claims sharing an area or individually."""
    cache = _load_cache()

    parsed_claims: list[tuple[str, str, Any, dict[str, Any]]] = []
    for cl in claims:
        code = str(cl["claim_code"])
        geom_obj = json.loads(cl["geometry_geojson"]) if isinstance(cl["geometry_geojson"], str) else cl["geometry_geojson"]
        ghash = geometry_hash(geom_obj)
        existing = cache.get(code)
        if not refresh and existing and existing.get("geometry_hash") == ghash and existing.get("observations"):
            continue
        parsed_claims.append((code, ghash, shape(geom_obj), cl))

    if not parsed_claims:
        return cache

    # Group Pichavaram claims vs external claims so Pichavaram scenes are downloaded only once!
    pichavaram_group = [item for item in parsed_claims if 79.70 <= item[2].centroid.x <= 79.86 and 11.35 <= item[2].centroid.y <= 11.50]
    other_group = [item for item in parsed_claims if item not in pichavaram_group]

    groups: list[list[tuple[str, str, Any, dict[str, Any]]]] = []
    if pichavaram_group:
        groups.append(pichavaram_group)
    for item in other_group:
        groups.append([item])

    for group in groups:
        all_geoms = [item[2] for item in group]
        ref_centroid = all_geoms[0].centroid
        ctrl_polys = _control_polygons_near(ref_centroid.x, ref_centroid.y)
        grid_geoms = all_geoms + [cp[1] for cp in ctrl_polys]

        minx = min(g.bounds[0] for g in grid_geoms)
        miny = min(g.bounds[1] for g in grid_geoms)
        maxx = max(g.bounds[2] for g in grid_geoms)
        maxy = max(g.bounds[3] for g in grid_geoms)
        aoi_bbox = box(minx, miny, maxx, maxy).__geo_interface__

        try:
            epsg, crs, transform, width, height, bounds_utm = _build_utm_grid_for_geometries(grid_geoms)
        except Exception as exc:
            for code, ghash, _, cl in group:
                cache[code] = {
                    "claim_code": code,
                    "geometry_hash": ghash,
                    "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                    "source": "sentinel-2-l2a (EarthSearch)",
                    "fetch_status": "invalid_plot",
                    "error": str(exc),
                    "observations": [],
                    "control_observations": {},
                }
            _save_cache(cache)
            continue

        claim_masks: dict[str, np.ndarray] = {}
        for code, _, geom, _ in group:
            utm_g = _project_geom_to_utm(geom, epsg)
            m = geometry_mask([utm_g], out_shape=(height, width), transform=transform, invert=True, all_touched=False)
            if not np.any(m):
                m = geometry_mask([utm_g], out_shape=(height, width), transform=transform, invert=True, all_touched=True)
            claim_masks[code] = m

        ctrl_masks: dict[str, np.ndarray] = {}
        for cid, cgeom in ctrl_polys:
            utm_cg = _project_geom_to_utm(cgeom, epsg)
            ctrl_masks[cid] = geometry_mask([utm_cg], out_shape=(height, width), transform=transform, invert=True, all_touched=False)

        items, failed = _search_stac_seasonal_scenes(aoi_bbox, start_year=2019, max_cloud_cover_pct=35.0)
        per_claim_obs: dict[str, list[dict[str, Any]]] = {code: [] for code, _, _, _ in group}
        per_claim_ctrl: dict[str, dict[str, list[dict[str, Any]]]] = {
            code: {cid: [] for cid, _ in ctrl_polys} for code, _, _, _ in group
        }

        previous_entries = {code: cache.get(code, {}) for code, _, _, _ in group}
        known_scene_ids = [
            {point["scene_id"] for point in previous_entries[code].get("observations", [])}
            if previous_entries[code].get("geometry_hash") == ghash else set()
            for code, ghash, _, _ in group
        ]
        shared_scene_ids = set.intersection(*known_scene_ids)
        pending_items = [item for item in items if item.get("id") not in shared_scene_ids]

        def checkpoint(status: str | None) -> None:
            now_iso = datetime.now(timezone.utc).isoformat()
            for code, ghash, _, _ in group:
                previous = previous_entries[code]
                if previous.get("geometry_hash") == ghash:
                    observations = _merge_observations(previous.get("observations", []), per_claim_obs[code])
                    controls = {
                        cid: _merge_observations(previous.get("control_observations", {}).get(cid, []), points)
                        for cid, points in per_claim_ctrl[code].items()
                    }
                else:
                    observations, controls = per_claim_obs[code], per_claim_ctrl[code]
                cache[code] = {
                    "fetch_status": status if status else ("ready" if observations else "no_imagery"),
                    "claim_code": code,
                    "geometry_hash": ghash,
                    "retrieved_at_utc": now_iso,
                    "source": "sentinel-2-l2a (EarthSearch COGs)",
                    "utm_epsg": epsg,
                    "aoi_pixels": int(np.sum(claim_masks[code])),
                    "observations": observations,
                    "control_observations": controls,
                }
            _save_cache(cache)

        def read_scene(item: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
            try:
                return _extract_scene_indices_on_grid(item, crs, transform, width, height, bounds_utm), False
            except Exception:
                return None, True

        with ThreadPoolExecutor(max_workers=3) as pool:
            for start in range(0, len(pending_items), 3):
                futures = [pool.submit(read_scene, item) for item in pending_items[start:start + 3]]
                for future in as_completed(futures):
                    scene_data, read_failed = future.result()
                    failed |= read_failed
                    if scene_data is None:
                        continue
                    ctrl_stats_by_id = {cid: _clip_stats_for_mask(scene_data, cm) for cid, cm in ctrl_masks.items()}

                    for code, _, _, _ in group:
                        st = _clip_stats_for_mask(scene_data, claim_masks[code])
                        if st["clear_pixels"] == 0 or st["ndvi"] is None or st["mndwi"] is None:
                            continue
                        per_claim_obs[code].append(
                            {
                                "date": scene_data["date_ym"],
                                "acquisition_date": scene_data["acquisition_date"],
                                "scene_id": scene_data["scene_id"],
                                "stac_collection": "sentinel-2-l2a",
                                "scene_cloud_cover_pct": scene_data["scene_cloud_cover_pct"],
                                "aoi_pixels": st["aoi_pixels"],
                                "clear_pixels": st["clear_pixels"],
                                "valid_pixel_ratio": st["valid_pixel_ratio"],
                                "ndvi": st["ndvi"],
                                "mndwi": st["mndwi"],
                            }
                        )
                        for cid, cst in ctrl_stats_by_id.items():
                            if cst["clear_pixels"] > 0 and cst["ndvi"] is not None:
                                per_claim_ctrl[code][cid].append(
                                    {
                                        "date": scene_data["date_ym"],
                                        "acquisition_date": scene_data["acquisition_date"],
                                        "control_id": cid,
                                        "ndvi": cst["ndvi"],
                                        "mndwi": cst["mndwi"],
                                        "valid_pixel_ratio": cst["valid_pixel_ratio"],
                                    }
                                )
                    checkpoint("retrying")

        checkpoint("retrying" if failed else None)

    return cache


def _merge_observations(old: list[dict], new: list[dict]) -> list[dict]:
    def season(point: dict) -> tuple[str, bool]:
        day = point["acquisition_date"]
        return day[:4], day[5:7] >= "06"

    by_season = {season(point): point for point in old + new}
    return [by_season[key] for key in sorted(by_season)]


def get_real_observations_for_claim(
    claim: dict[str, Any],
    fetch_if_missing: bool = False,
) -> dict[str, Any] | None:
    """Return cached real Sentinel-2 observations matching claim geometry, or fetch live if requested."""
    code = str(claim["claim_code"])
    ghash = geometry_hash(claim["geometry_geojson"])
    cache = _load_cache()
    entry = cache.get(code)
    if entry and entry.get("geometry_hash") == ghash:
        return entry
    if fetch_if_missing:
        updated = fetch_and_cache_batch_observations([claim])
        return updated.get(code)
    return None


if __name__ == "__main__":
    from backend.database import get_connection

    with get_connection() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM claims ORDER BY id").fetchall()]
    print(f"Fetching real Sentinel-2 L2A time series for {len(rows)} claims...", flush=True)
    result = fetch_and_cache_batch_observations(rows)
    for code, entry in sorted(result.items()):
        obs = entry.get("observations", [])
        latest = obs[-1] if obs else None
        print(
            f"  {code}: {len(obs)} clear S2 epochs | aoi_px={entry.get('aoi_pixels')} | "
            f"latest={latest['acquisition_date'][:10] + ' NDVI=' + str(latest['ndvi']) if latest else 'NONE'}",
            flush=True,
        )
