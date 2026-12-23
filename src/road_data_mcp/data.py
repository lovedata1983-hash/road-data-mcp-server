"""Readers for the public sources behind the tools: HPMS, FARS, LODES and the Census geocoder."""
from __future__ import annotations

import io
import math
import os
import pathlib
import time
import zipfile

import duckdb
import pandas as pd
import requests
import shapely
from shapely.geometry import shape

HPMS_URL = 'https://geo.dot.gov/server/rest/services/Hosted/HPMS_FULL_{state}_{year}/FeatureServer/0/query'
FARS_URL = 'https://static.nhtsa.gov/nhtsa/downloads/FARS/{year}/National/FARS{year}NationalCSV.zip'
LODES_URL = 'https://lehd.ces.census.gov/data/lodes/LODES8/{st}'
GEOCODER_URL = 'https://geocoding.geo.census.gov/geocoder/locations/onelineaddress'
HEADERS = {'User-Agent': 'road-data-mcp/0.1'}
ROAD_CLASS = {1: 'interstate', 2: 'freeway', 3: 'principal arterial', 4: 'minor arterial', 5: 'major collector', 6: 'minor collector', 7: 'local'}
FACILITY = {1: 'one-way', 2: 'two-way', 4: 'ramp'}
STATE_FIPS = {
  'AL': 1, 'AK': 2, 'AZ': 4, 'AR': 5, 'CA': 6, 'CO': 8, 'CT': 9, 'DE': 10, 'DC': 11, 'FL': 12, 'GA': 13, 'HI': 15, 'ID': 16,
  'IL': 17, 'IN': 18, 'IA': 19, 'KS': 20, 'KY': 21, 'LA': 22, 'ME': 23, 'MD': 24, 'MA': 25, 'MI': 26, 'MN': 27, 'MS': 28, 'MO': 29,
  'MT': 30, 'NE': 31, 'NV': 32, 'NH': 33, 'NJ': 34, 'NM': 35, 'NY': 36, 'NC': 37, 'ND': 38, 'OH': 39, 'OK': 40, 'OR': 41, 'PA': 42,
  'RI': 44, 'SC': 45, 'SD': 46, 'TN': 47, 'TX': 48, 'UT': 49, 'VT': 50, 'VA': 51, 'WA': 53, 'WV': 54, 'WI': 55, 'WY': 56,
}
MILE_M, EARTH_MILES = 1609.344, 3958.7613
PAGE = 2000


class DataError(Exception):
  """A problem the agent can explain to the user."""


def cache_dir() -> pathlib.Path:
  path = pathlib.Path(os.environ.get('ROAD_DATA_CACHE') or pathlib.Path.home() / '.cache' / 'road-data-mcp')
  path.mkdir(parents=True, exist_ok=True)
  return path


def miles_between(lat: float, lon: float, lats, lons):
  """Straight-line miles from one point to a pandas column or array of points."""
  rad = math.pi / 180
  x = (lons - lon) * rad * math.cos(lat * rad)
  y = (lats - lat) * rad
  return EARTH_MILES * (x ** 2 + y ** 2) ** 0.5


def _get(url: str, params: dict | None = None, timeout: int = 60, tries: int = 3) -> requests.Response:
  for attempt in range(tries):
    try:
      r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
      if r.status_code == 404:
        raise DataError(f'the source has no file at {url}')
      r.raise_for_status()
      if 'json' in r.headers.get('content-type', '') and 'error' in r.json():
        raise requests.HTTPError(r.json()['error'])  # ArcGIS reports errors with status 200
      return r
    except requests.RequestException as e:
      if attempt == tries - 1:
        raise DataError(f'{url.split("/")[2]} did not answer: {type(e).__name__}') from e
      time.sleep(2 * (attempt + 1))
  raise RuntimeError('not reached')


def _download(url: str, path: pathlib.Path) -> pathlib.Path:
  if not path.exists():
    partial = path.with_name(path.name + '.part')
    partial.write_bytes(_get(url, timeout=900).content)
    partial.replace(path)
  return path


def geocode(address: str) -> list[dict]:
  matches = _get(GEOCODER_URL, {'address': address, 'benchmark': 'Public_AR_Current', 'format': 'json'}).json()['result']['addressMatches']
  return [{'address': m['matchedAddress'], 'latitude': round(m['coordinates']['y'], 6), 'longitude': round(m['coordinates']['x'], 6),
           'state': m['addressComponents']['state']} for m in matches]


def hpms_near(lat: float, lon: float, radius_miles: float, state: str, year: int) -> pd.DataFrame:
  """HPMS sections with AADT that touch a circle. length_miles is the length inside the circle."""
  url = HPMS_URL.format(state=state, year=year)
  params = {'geometry': f'{lon},{lat}', 'geometryType': 'esriGeometryPoint', 'inSR': 4326, 'spatialRel': 'esriSpatialRelIntersects', 'distance': radius_miles * MILE_M,
            'units': 'esriSRUnit_Meter', 'where': 'aadt>0', 'outFields': 'objectid,route_id,routename,f_system,facility_type,through_lanes,speed_limit,aadt', 'outSR': 4326,
            'orderByFields': 'objectid', 'resultRecordCount': PAGE, 'f': 'geojson'}
  features: list[dict] = []
  while True:
    try:
      body = _get(url, params | {'resultOffset': len(features)}).json()
    except DataError as e:
      raise DataError(f'No HPMS answer for {state} in {year} ({e}). Not every state has every year: try 2024.') from e
    if 'features' not in body:
      raise DataError(f'FHWA has no readable HPMS data for {state} in {year}. Not every state has every year: try 2024.')
    features += body['features']
    if len(body['features']) < PAGE:
      break
  # flat local miles around the point: errors are far below 1% at these distances
  kx, ky = EARTH_MILES * math.pi / 180 * math.cos(math.radians(lat)), EARTH_MILES * math.pi / 180
  circle = shapely.Point(0, 0).buffer(radius_miles, quad_segs=32)
  rows = []
  for f in features:
    if not f.get('geometry'):
      continue
    local = shapely.transform(shape(f['geometry']), lambda c: (c - [lon, lat]) * [kx, ky])
    p = f['properties']
    rows.append({'route_id': p['route_id'], 'route_name': p['routename'], 'road_class': 'ramp' if p['facility_type'] == 4 else ROAD_CLASS.get(p['f_system'], 'unknown'),
                 'direction': FACILITY.get(p['facility_type'], 'unknown'), 'through_lanes': p['through_lanes'], 'speed_limit_mph': p['speed_limit'], 'aadt': p['aadt'],
                 'distance_miles': local.distance(shapely.Point(0, 0)), 'length_miles': local.intersection(circle).length})
  cols = ['route_id', 'route_name', 'road_class', 'direction', 'through_lanes', 'speed_limit_mph', 'aadt', 'distance_miles', 'length_miles']
  return pd.DataFrame(rows, columns=cols)


def fars_year(year: int) -> pd.DataFrame:
  """All US fatal crashes of one year. Downloads about 33 MB the first time and keeps a small Parquet copy."""
  path = cache_dir() / f'fars_{year}.parquet'
  if not path.exists():
    with zipfile.ZipFile(io.BytesIO(_get(FARS_URL.format(year=year), timeout=600).content)) as z:
      name = next(n for n in z.namelist() if n.lower().split('/')[-1] == 'accident.csv')
      df = pd.read_csv(io.BytesIO(z.read(name)), encoding='utf-8-sig', encoding_errors='replace', low_memory=False)
    df.columns = [c.upper() for c in df.columns]
    df = df[['ST_CASE', 'STATE', 'YEAR', 'MONTH', 'DAY_WEEK', 'HOUR', 'FATALS', 'TWAY_ID', 'LATITUDE', 'LONGITUD']].rename(columns=str.lower).rename(columns={'longitud': 'longitude'})
    df['tway_id'] = df['tway_id'].astype(str)
    partial = path.with_suffix('.part')
    df.to_parquet(partial)
    partial.replace(path)
  return pd.read_parquet(path)


def crashes_near(lat: float, lon: float, radius_miles: float, years: list[int]) -> pd.DataFrame:
  # unknown positions carry codes such as 77.7777 and 99.9999, which no US circle contains
  df = pd.concat([fars_year(y) for y in years], ignore_index=True)
  df['distance_miles'] = miles_between(lat, lon, df['latitude'], df['longitude'])
  return df[df['distance_miles'] <= radius_miles].sort_values(['year', 'month'])


def fetch_lodes(state: str, year: int) -> pathlib.Path:
  """Download one state's flows (primary jobs) and keep them as one Parquet file with coordinates."""
  st = state.lower()
  out = cache_dir() / f'lodes_{st}_{year}.parquet'
  if not out.exists():
    base = LODES_URL.format(st=st)
    files = {n: _download(f'{base}/{u}', cache_dir() / u.split('/')[-1]) for n, u in
             {'main': f'od/{st}_od_main_JT01_{year}.csv.gz', 'aux': f'od/{st}_od_aux_JT01_{year}.csv.gz', 'xwalk': f'{st}_xwalk.csv.gz'}.items()}
    read = "SELECT w_geocode, h_geocode, CAST(S000 AS INTEGER) AS workers FROM read_csv('{}', all_varchar=true)"
    partial = out.with_suffix('.part')
    duckdb.sql(f"""COPY (
      WITH b AS (SELECT tabblk2020 AS block, ctyname, CAST(blklatdd AS DOUBLE) AS lat, CAST(blklondd AS DOUBLE) AS lon FROM read_csv('{files['xwalk'].as_posix()}', all_varchar=true)),
      od AS ({read.format(files['main'].as_posix())} UNION ALL {read.format(files['aux'].as_posix())})
      SELECT w.lat AS w_lat, w.lon AS w_lon, w.ctyname AS w_county, h.lat AS h_lat, h.lon AS h_lon, coalesce(h.ctyname, 'another state') AS h_county, od.workers
      FROM od JOIN b w ON w.block = od.w_geocode LEFT JOIN b h ON h.block = od.h_geocode
    ) TO '{partial.as_posix()}' (FORMAT parquet, COMPRESSION zstd)""")
    partial.replace(out)
    for f in files.values():
      f.unlink()
  return out


def flows_near(lat: float, lon: float, radius_miles: float, state: str, year: int, direction: str) -> pd.DataFrame:
  """Flows whose work end ('to') or home end ('from') lies in the circle."""
  if (state == 'AK' and year >= 2017) or (state == 'MI' and year >= 2022):
    raise DataError(f'The Census Bureau published no commuting flows for {state} in {year}.')
  path = cache_dir() / f'lodes_{state.lower()}_{year}.parquet'
  if not path.exists():
    raise DataError(f'The commuting flows for {state} {year} are not on this computer yet. Ask the user to run this once in a terminal: road-data-mcp fetch-flows {state} {year}. '
                    'A large state is about 100 MB.')
  here, other = ('w', 'h') if direction == 'to' else ('h', 'w')
  dy = radius_miles / (EARTH_MILES * math.pi / 180)
  dx = dy / math.cos(math.radians(lat))
  df = duckdb.sql(f"""SELECT {here}_lat AS lat, {here}_lon AS lon, {other}_lat AS o_lat, {other}_lon AS o_lon, {other}_county AS county, workers FROM '{path.as_posix()}'
    WHERE {here}_lat BETWEEN {lat - dy} AND {lat + dy} AND {here}_lon BETWEEN {lon - dx} AND {lon + dx}""").df()
  df = df[miles_between(lat, lon, df['lat'], df['lon']) <= radius_miles].copy()
  x = (df['o_lon'] - df['lon']) * math.pi / 180 * math.cos(math.radians(lat))
  y = (df['o_lat'] - df['lat']) * math.pi / 180
  df['miles'] = EARTH_MILES * (x ** 2 + y ** 2) ** 0.5
  return df
