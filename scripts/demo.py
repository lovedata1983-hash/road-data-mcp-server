"""Start the server over stdio, call every tool once and save the answers in results/demo.json."""
import asyncio
import json
import os
import pathlib
import sys
import time

from mcp import Client, StdioServerParameters, stdio_client

ADDRESS = '100 W 1st St, Los Angeles, CA 90012'
OUT = pathlib.Path(__file__).resolve().parents[1] / 'results' / 'demo.json'


async def main():
  server = StdioServerParameters(command=sys.executable, args=['-m', 'road_data_mcp.server'], env=dict(os.environ))
  async with Client(stdio_client(server)) as client:
    print([t.name for t in (await client.list_tools()).tools])
    runs = []

    async def call(name, **args):
      start = time.perf_counter()
      result = await client.call_tool(name, args)
      body = json.loads(result.content[0].text) if not result.is_error else result.content[0].text
      runs.append({'tool': name, 'arguments': args, 'result': body})
      print(f'{name}: {time.perf_counter() - start:.1f} s', 'ERROR' if result.is_error else '', json.dumps(body)[:700], '\n')
      return body

    place = (await call('find_address', address=ADDRESS))['matches'][0]
    at = {'latitude': place['latitude'], 'longitude': place['longitude']}
    await call('traffic_counts_near', **at, state='CA')
    await call('fatal_crashes_near', **at)
    await call('fatal_crash_rate_near', **at, state='CA')
    await call('commuting_flows_near', **at, state='CA')
    await call('commuting_flows_near', **at, state='CA', direction='from')
    await call('data_sources')
  OUT.write_text(json.dumps(runs, indent=2) + '\n', encoding='utf-8')


asyncio.run(main())
