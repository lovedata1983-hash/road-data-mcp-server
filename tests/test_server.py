import asyncio
import json

import pandas as pd
import pytest
from mcp import Client

from road_data_mcp import data, server

LA = {'latitude': 34.05, 'longitude': -118.25}


def call(name, **args):
  async def run():
    async with Client(server.mcp) as client:
      return await client.call_tool(name, args)
  return asyncio.run(run())


def body(result):
  assert not result.is_error, result.content[0].text
  return json.loads(result.content[0].text)


@pytest.fixture
def roads(monkeypatch):
  feature = {'geometry': {'type': 'LineString', 'coordinates': [[-118.30, 34.05], [-118.20, 34.05]]},
             'properties': {'route_id': 'R1', 'routename': None, 'f_system': 3, 'facility_type': 2, 'through_lanes': 4, 'speed_limit': None, 'aadt': 10000}}

  class Answer:
    def json(self):
      return {'features': [feature]}
  monkeypatch.setattr(data, '_get', lambda *a, **k: Answer())


@pytest.fixture
def crashes(monkeypatch):
  df = pd.DataFrame({'state': [6, 6, 6], 'year': [2024, 2024, 2024], 'month': [1, 2, 3], 'hour': [23, 12, 99], 'fatals': [1, 2, 1], 'tway_id': ['A ST', 'B ST', 'C ST'],
                     'latitude': [34.051, 34.052, 77.7777], 'longitude': [-118.25, -118.251, 777.7777]})
  monkeypatch.setattr(data, 'fars_year', lambda year: df[df['year'] == year].copy())


def test_only_the_length_inside_the_circle_counts(roads):
  df = data.hpms_near(34.05, -118.25, 1, 'CA', 2024)
  assert df['length_miles'].tolist() == pytest.approx([2], rel=0.001)
  assert df['distance_miles'].tolist() == pytest.approx([0], abs=1e-6)


def test_traffic_counts_give_null_for_missing_values(roads):
  road = body(call('traffic_counts_near', **LA, state='ca'))['roads'][0]
  assert road['aadt'] == 10000 and road['route_name'] is None and road['speed_limit_mph'] is None


def test_unknown_positions_and_hours(crashes):
  out = body(call('fatal_crashes_near', **LA, first_year=2024))
  assert (out['crashes'], out['deaths'], out['share_between_10pm_and_5am']) == (2, 3, 0.5)


def test_rate_and_small_number_warning(roads, crashes):
  out = body(call('fatal_crash_rate_near', **LA, state='CA', radius_miles=1, first_year=2024))
  assert out['rate_per_100_million_vehicle_miles'] == pytest.approx(2 / (20000 * 365.25 / 1e8), rel=0.01)
  assert out['interval_95'][0] < out['rate_per_100_million_vehicle_miles'] < out['interval_95'][1]
  assert 'too few' in out['limits'][0]


def test_rate_leaves_out_crashes_of_another_state(roads, crashes):
  out = body(call('fatal_crash_rate_near', **LA, state='NV', radius_miles=1, first_year=2024))
  assert out['fatal_crashes'] == 0 and any('state line' in x and '2 fatal crashes' in x for x in out['limits'])


def test_interval_matches_the_exact_one():
  for n, low, high in [(0, 0, 3.689), (1, 0.025, 5.572), (10, 4.795, 18.390), (100, 81.364, 121.627)]:
    assert server.poisson_interval(n) == pytest.approx((low, high), abs=0.1)


def test_flows(tmp_path, monkeypatch):
  monkeypatch.setenv('ROAD_DATA_CACHE', str(tmp_path))
  missing = call('commuting_flows_near', **LA, state='CA')
  assert missing.is_error and 'road-data-mcp fetch-flows CA 2024' in missing.content[0].text
  pd.DataFrame({'w_lat': [34.05, 34.05, 34.05, 36.0], 'w_lon': [-118.25, -118.25, -118.25, -118.25], 'w_county': ['LA'] * 4, 'h_lat': [34.05, 34.2, None, 34.05],
                'h_lon': [-118.25, -118.25, None, -118.25], 'h_county': ['LA', 'LA', 'another state', 'LA'], 'workers': [10, 30, 5, 7]}).to_parquet(tmp_path / 'lodes_ca_2024.parquet')
  to = body(call('commuting_flows_near', **LA, state='CA'))
  assert to['workers'] == 45 and to['top_counties'] == {'LA': 40, 'another state': 5}
  assert to['share_by_distance']['0 to 5 miles'] == 0.25 and to['share_by_distance']['10 to 25 miles'] == 0.75
  assert body(call('commuting_flows_near', **LA, state='CA', direction='from'))['workers'] == 17


def test_geocoder_direction_warning(monkeypatch):
  monkeypatch.setattr(data, 'geocode', lambda a: [{'address': '200 S SPRING ST, LOS ANGELES, CA, 90012', 'latitude': 34.05, 'longitude': -118.24, 'state': 'CA'}])
  assert 'warning' in body(call('find_address', address='200 N Spring St, Los Angeles, CA'))
  assert 'warning' not in body(call('find_address', address='200 South Spring St, Los Angeles, CA'))


def test_written_out_directions_are_equal():
  assert server.directions('1600 Pennsylvania Avenue Northwest, Washington') == server.directions('1600 PENNSYLVANIA AVE NW, WASHINGTON') == {'NW'}


def test_states_without_flows():
  out = call('commuting_flows_near', latitude=42.33, longitude=-83.05, state='mi')
  assert out.is_error and 'published no commuting flows' in out.content[0].text


def test_bad_input_is_refused():
  assert call('traffic_counts_near', latitude=118.25, longitude=34.05, state='CA').is_error
  assert call('traffic_counts_near', **LA, state='XX').is_error
  assert call('fatal_crashes_near', **LA, first_year=2024, last_year=2020).is_error
