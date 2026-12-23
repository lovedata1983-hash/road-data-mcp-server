"""MCP server with US public road data as tools: traffic counts, fatal crashes and commuting flows."""
from __future__ import annotations

import argparse
import re
from typing import Annotated, Any, Literal

import pandas as pd
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from . import data

INSTRUCTIONS = """US public road data. All tools need a latitude and longitude in decimal degrees: use find_address for a street address.
AADT is an annual average per day, not live traffic and not a count for a given hour. HPMS leaves out most local streets.
FARS holds fatal crashes only. LODES holds home-to-work pairs of jobs, not trips, and has no time of day.
Always tell the user the year and the source, and pass on the limits that each result lists."""

mcp = MCPServer('road-data', instructions=INSTRUCTIONS, version='0.1.0', log_level='WARNING')

Lat = Annotated[float, Field(ge=17, le=72, description='Latitude in decimal degrees, for example 34.0537')]
Lon = Annotated[float, Field(ge=-180, le=-64, description='Longitude in decimal degrees, negative in the US, for example -118.2428')]
State = Annotated[str, Field(pattern=f"(?i)^({'|'.join(data.STATE_FIPS)})$", description='Two-letter state code, for example CA')]

COMPASS = {'NORTH': 'N', 'SOUTH': 'S', 'EAST': 'E', 'WEST': 'W', 'NORTHEAST': 'NE', 'NORTHWEST': 'NW', 'SOUTHEAST': 'SE', 'SOUTHWEST': 'SW'}
HPMS_SOURCE = 'FHWA Highway Performance Monitoring System (HPMS) {year}, as reported by the state'
FARS_SOURCE = 'NHTSA Fatality Analysis Reporting System (FARS) {years}'
LODES_SOURCE = 'US Census Bureau, LEHD Origin-Destination Employment Statistics (LODES 8) {year}, primary jobs'


def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
  """Rows as plain JSON values, with missing values as null."""
  return [{k: None if pd.isna(v) else v for k, v in row.items()} for row in df.astype(object).to_dict('records')]


def _years(first: int, last: int) -> list[int]:
  if first > last:
    raise ToolError('first_year must not be after last_year')
  return list(range(first, last + 1))


def _read(fn, *args):
  try:
    return fn(*args)
  except data.DataError as e:
    raise ToolError(str(e)) from e


@mcp.tool()
def find_address(address: Annotated[str, Field(min_length=5, description='US street address with city and state')]) -> dict[str, Any]:
  """Turn a US street address into coordinates with the Census Bureau geocoder. Place names without a street address do not work."""
  matches = _read(data.geocode, address)
  if not matches:
    raise ToolError('The Census geocoder found no match. It needs a house number, street, city and state.')
  for m in matches:
    m['direction_differs'] = directions(address) != directions(m['address'])
  out = {'matches': matches, 'source': 'US Census Bureau geocoder'}
  if any(m['direction_differs'] for m in matches):
    out['warning'] = 'A match has another street direction (N, S, E or W) than the address asked for. It can be blocks or miles away: tell the user or use other coordinates.'
  return out


def directions(address: str) -> set[str]:
  """Compass words in the street part of an address. The geocoder may swap N for S without saying so."""
  words = re.findall('[A-Z]+', address.upper().split(',')[0])
  return {COMPASS.get(w, w) for w in words if w in COMPASS or w in COMPASS.values()}


@mcp.tool()
def traffic_counts_near(latitude: Lat, longitude: Lon, state: State, radius_miles: Annotated[float, Field(gt=0, le=2)] = 0.25,
                        year: Annotated[int, Field(ge=2020, le=2025)] = 2024, limit: Annotated[int, Field(ge=1, le=50)] = 10) -> dict[str, Any]:
  """AADT (average vehicles per day over the year) on the roads near a point, busiest first. One row per route and volume."""
  df = _read(data.hpms_near, latitude, longitude, radius_miles, state.upper(), year)
  keys = ['route_id', 'route_name', 'road_class', 'direction', 'through_lanes', 'speed_limit_mph', 'aadt']
  roads = df.groupby(keys, dropna=False, as_index=False)['distance_miles'].min().sort_values(['aadt', 'distance_miles'], ascending=[False, True])
  return {
    'roads': _records(roads.head(limit).round({'distance_miles': 3})), 'roads_found': len(roads), 'source': HPMS_SOURCE.format(year=year),
    'limits': ['AADT on a two-way road covers both directions together.', 'Most local streets are not in HPMS: a road missing here is not a road without traffic.',
               'Only roads in the state asked for: near a state line, ask for the other state too.',
               'Many values are estimated from short counts or carried over from earlier years.', 'AADT says nothing about the hour or the day of the week.'],
  }


@mcp.tool()
def fatal_crashes_near(latitude: Lat, longitude: Lon, radius_miles: Annotated[float, Field(gt=0, le=10)] = 1, first_year: Annotated[int, Field(ge=2016, le=2024)] = 2020,
                       last_year: Annotated[int, Field(ge=2016, le=2024)] = 2024) -> dict[str, Any]:
  """Fatal crashes near a point: totals per year, the share at night and up to 25 of the latest crashes. The first call for a year downloads about 33 MB."""
  years = _years(first_year, last_year)
  df = _read(data.crashes_near, latitude, longitude, radius_miles, years)
  known = df[df['hour'].between(0, 23)]
  latest = df.sort_values(['year', 'month'], ascending=False).head(25)[['year', 'month', 'hour', 'fatals', 'tway_id', 'distance_miles']].rename(columns={'fatals': 'deaths', 'tway_id': 'road'})
  latest['hour'] = latest['hour'].where(latest['hour'].between(0, 23))
  return {
    'crashes': len(df), 'deaths': int(df['fatals'].sum()), 'crashes_by_year': {str(y): int((df['year'] == y).sum()) for y in years},
    'share_between_10pm_and_5am': round(float(known['hour'].isin([22, 23, 0, 1, 2, 3, 4]).mean()), 3) if len(known) else None,
    'latest_crashes': _records(latest.round({'distance_miles': 2})), 'source': FARS_SOURCE.format(years=f'{first_year} to {last_year}'),
    'limits': ['Fatal crashes only: injury and damage-only crashes are not in FARS. NHTSA can still revise the latest year.',
               'A count without traffic volume does not show how dangerous a road is: use fatal_crash_rate_near.'],
  }


@mcp.tool()
def fatal_crash_rate_near(latitude: Lat, longitude: Lon, state: State, radius_miles: Annotated[float, Field(gt=0, le=3)] = 2, first_year: Annotated[int, Field(ge=2016, le=2024)] = 2020,
                          last_year: Annotated[int, Field(ge=2016, le=2024)] = 2024) -> dict[str, Any]:
  """Fatal crashes per 100 million vehicle-miles in a circle, with a 95% interval. Traffic is HPMS 2024 volume times road length."""
  years = _years(first_year, last_year)
  roads = _read(data.hpms_near, latitude, longitude, radius_miles, state.upper(), 2024)
  vmt = float((roads['aadt'] * roads['length_miles']).sum())
  if vmt <= 0:
    raise ToolError('HPMS has no road with a traffic count in this circle, so there is no rate. Try a larger radius or check the state code.')
  crashes = _read(data.crashes_near, latitude, longitude, radius_miles, years)
  # traffic comes from one state, so the crashes must too
  n = int((crashes['state'] == data.STATE_FIPS[state.upper()]).sum())
  exposure = vmt * 365.25 * len(years) / 1e8
  low, high = poisson_interval(n)
  limits = ['The rate covers the circle, not one road. Crashes on local streets count, while most local traffic is missing from HPMS, so the rate is too high where local streets carry much traffic.',
            'Traffic is the 2024 level for every year.', 'This describes the past. It is not a forecast or a premium.']
  if n < len(crashes):
    limits.insert(0, f'The circle crosses a state line. This rate covers only the part in {state.upper()}: {len(crashes) - n} fatal crashes in another state are left out.')
  if n < 20:
    limits.insert(0, f'Only {n} fatal crashes: too few to compare this circle with another one. Use more years or a larger radius.')
  source = f'{FARS_SOURCE.format(years=f"{first_year} to {last_year}")}; {HPMS_SOURCE.format(year=2024)}'
  return {'fatal_crashes': n, 'years': len(years), 'vehicle_miles_per_day': round(vmt), 'rate_per_100_million_vehicle_miles': round(n / exposure, 2),
          'interval_95': [round(low / exposure, 2), round(high / exposure, 2)], 'source': source, 'limits': limits}


def poisson_interval(n: int) -> tuple[float, float]:
  """95% interval for a Poisson count (Byar's approximation to the exact interval)."""
  z = 1.959964
  low = n * (1 - 1 / (9 * n) - z / (3 * n ** 0.5)) ** 3 if n else 0.0
  return low, (n + 1) * (1 - 1 / (9 * (n + 1)) + z / (3 * (n + 1) ** 0.5)) ** 3


@mcp.tool()
def commuting_flows_near(latitude: Lat, longitude: Lon, state: State, direction: Annotated[Literal['to', 'from'], Field(
                           description="'to': where the people who work here live. 'from': where the people who live here work.")] = 'to',
                         radius_miles: Annotated[float, Field(gt=0, le=10)] = 1, year: Annotated[int, Field(ge=2010, le=2024)] = 2024) -> dict[str, Any]:
  """Home-to-work flows of the jobs (or residents) in a circle: workers, distance bands and the top counties at the other end."""
  df = _read(data.flows_near, latitude, longitude, radius_miles, state.upper(), year, direction)
  total = int(df['workers'].sum())
  if not total:
    raise ToolError('LODES has no workers in this circle. Check the coordinates and the state, or use a larger radius.')
  known = df[df['miles'].notna()].sort_values('miles')
  bands, edges = {}, [0, 5, 10, 25, 50, float('inf')]
  for a, b in zip(edges, edges[1:], strict=False):
    in_band = (known['miles'] > a) & (known['miles'] <= b) if a else known['miles'] <= b
    bands[f'{a} to {b} miles' if b < float('inf') else f'over {a} miles'] = round(float(known.loc[in_band, 'workers'].sum() / known['workers'].sum()), 3) if len(known) else None
  counties = df.groupby('county')['workers'].sum().sort_values(ascending=False).head(8)
  median = known.loc[known['workers'].cumsum() >= known['workers'].sum() / 2, 'miles'].iloc[0] if len(known) else None
  limits = ['Each worker counts once, at the primary job held at the start of the second quarter. These are home and work places, not trips.',
            'No time of day, no shopping, school or through traffic. Jobs outside unemployment insurance, such as most self-employment, are missing; federal jobs are included.',
            'LODES is a partially synthetic dataset: trust sums over many blocks, not single blocks.',
            'Flows over 50 miles may not be daily commutes: the job can be registered at another office than the one the worker goes to.']
  if direction == 'from':
    limits.append('People who live here and work in another state are missing.')
  return {'workers': total, 'median_miles_straight_line': round(float(median), 1) if median is not None else None, 'share_by_distance': bands,
          'top_counties': {k: int(v) for k, v in counties.items()}, 'source': LODES_SOURCE.format(year=year), 'limits': limits}


@mcp.tool()
def data_sources() -> dict[str, Any]:
  """What each public source covers, what it lacks and where to look when the question needs more than it holds."""
  return {
    'public': [
      {'name': 'HPMS', 'owner': 'Federal Highway Administration', 'holds': 'Average daily traffic, lanes and speed limits per road section, one file per state and year',
       'lacks': 'Most local streets, hours, measured speeds'},
      {'name': 'FARS', 'owner': 'National Highway Traffic Safety Administration', 'holds': 'Every fatal crash on US public roads with place, date and hour',
       'lacks': 'Injury and damage-only crashes'},
      {'name': 'LODES', 'owner': 'US Census Bureau', 'holds': 'Workers per pair of home and work census blocks, one file per state and year',
       'lacks': 'Trips, time of day, reasons other than work. Alaska and Michigan have no flows for 2022 to 2024'},
    ],
    'live_or_hourly': [
      {'name': 'TomTom MCP Server', 'holds': 'Live traffic, incidents, routing and place search. Needs a TomTom API key', 'url': 'https://github.com/tomtom-international/tomtom-maps-mcp'},
      {'name': 'TomTom Traffic Stats and Traffic Volumes samples on Databricks Marketplace',
       'holds': 'Hourly speeds and modeled vehicle volumes per road segment for sample areas such as Los Angeles, free', 'url': 'https://github.com/tomtom-international/tomtom-data-examples'},
      {'name': 'State and city count programs', 'holds': 'Hourly counts at fixed stations, different per state', 'url': None},
    ],
  }


def main() -> None:
  parser = argparse.ArgumentParser(prog='road-data-mcp', description='US public road data as MCP tools. Without a command it starts the server over stdio.')
  commands = parser.add_subparsers(dest='command')
  flows = commands.add_parser('fetch-flows', help='download the commuting flows of one state')
  flows.add_argument('state', type=lambda s: s.upper() if re.fullmatch('[A-Za-z]{2}', s) else parser.error('use a two-letter state code'))
  flows.add_argument('year', type=int, nargs='?', default=2024)
  crashes = commands.add_parser('fetch-crashes', help='download the fatal crashes of a range of years')
  crashes.add_argument('first_year', type=int, nargs='?', default=2020)
  crashes.add_argument('last_year', type=int, nargs='?', default=2024)
  args = parser.parse_args()
  if args.command is None:
    mcp.run()
    return
  try:
    if args.command == 'fetch-flows':
      print(data.fetch_lodes(args.state, args.year))
    else:
      for year in range(args.first_year, args.last_year + 1):
        print(year, len(data.fars_year(year)), 'fatal crashes')
  except data.DataError as e:
    raise SystemExit(f'road-data-mcp: {e}') from e


if __name__ == '__main__':
  main()
