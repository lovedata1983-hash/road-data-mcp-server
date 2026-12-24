# Road data MCP server: US traffic counts, crashes and commuting flows as tools for AI agents

This MCP (Model Context Protocol) server gives an AI agent US public road data as tools: how many vehicles use a road, where fatal crashes happened, the crash rate per vehicle-mile and where workers come from. It needs no API key. Every answer names its source and year and lists what the data does not show.

| Tool | Question it answers | Source |
|:--|:--|:--|
| `find_address` | What are the coordinates of this street address? | US Census Bureau geocoder |
| `traffic_counts_near` | How many vehicles a day use the roads near this point? | HPMS (Federal Highway Administration), all states |
| `fatal_crashes_near` | Which fatal crashes happened near here and how many at night? | FARS (National Highway Traffic Safety Administration) |
| `fatal_crash_rate_near` | How many fatal crashes per 100 million vehicle-miles, with a 95% interval? | FARS and HPMS |
| `commuting_flows_near` | Where do the people who work here live? Where do residents work? | LODES (US Census Bureau) |
| `data_sources` | What does each source cover and what should I use instead? | |

## Who is this for?

Developers who build AI agents that answer questions about roads, traffic and crashes in the US. Use it to:

- Let an agent look up traffic volumes near an address
- Ask for fatal crashes and crash rates with their source and year
- Find where the workers of an area come from

## How do I connect it to Claude, Cursor or another agent?

You need [uv](https://docs.astral.sh/uv/). In Claude Code:

```bash
claude mcp add road-data -- uvx --from git+https://github.com/lovedata1983-hash/road-data-mcp-server road-data-mcp
```

In Claude Desktop (`claude_desktop_config.json`) or Cursor (`.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "road-data": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/lovedata1983-hash/road-data-mcp-server", "road-data-mcp"]
    }
  }
}
```

Two sources are files, so download them once. Traffic counts come live from the source.

```bash
uvx --from git+https://github.com/lovedata1983-hash/road-data-mcp-server road-data-mcp fetch-crashes 2020 2024
uvx --from git+https://github.com/lovedata1983-hash/road-data-mcp-server road-data-mcp fetch-flows CA
```

Crash years are about 33 MB each to download and 1.3 MB on disk. The flows of California are about 100 MB to download and 145 MB on disk. Files go to `~/.cache/road-data-mcp`, or to the folder in `ROAD_DATA_CACHE`.

## What does an agent get back?

These answers come from a real run through an MCP client, for 100 W 1st St in Los Angeles. The full output is in `results/demo.json`.

| Call | Answer |
|:--|:--|
| `traffic_counts_near`, 0.25 miles | Busiest road: W 3rd St, one-way, 34,398 vehicles a day (2024) |
| `fatal_crashes_near`, 1 mile | 43 fatal crashes from 2020 to 2024, 63% of them between 10 pm and 5 am |
| `fatal_crash_rate_near`, 2 miles | 1.18 per 100 million vehicle-miles, 95% interval 0.98 to 1.40, from 125 crashes |
| `commuting_flows_near`, 1 mile | 260,575 workers. Half live within 13.4 miles. 79% of all workers live in Los Angeles County |

Calls usually take under 5 seconds once the files are there.

## Why not let the model look it up?

Three traps we built around:

- **Geocoding can change the address.** The Census geocoder answers "200 N Spring St, Los Angeles" with 200 **S** Spring St and no warning. `find_address` compares the street directions and tells the agent.
- **Counts are not risk.** A busy road has more crashes because it has more traffic. `fatal_crash_rate_near` divides by vehicle-miles and clips each road at the edge of the circle.
- **Small numbers look precise.** Under 20 crashes the tool says that the number is too small to compare with another place.

## Which questions can it not answer?

| Question | Why not | Where to look |
|:--|:--|:--|
| How busy is this road now? How long is the drive? | No live data | [TomTom MCP Server](https://github.com/tomtom-international/tomtom-maps-mcp), with a TomTom API key |
| How fast is traffic here at 8 am? | AADT has no hours or speeds | Free Traffic Stats and Traffic Volumes samples on Databricks Marketplace, with notebooks in [tomtom-data-examples](https://github.com/tomtom-international/tomtom-data-examples) |
| How many vehicles on my side street? | HPMS leaves out most local streets | City count programs or commercial traffic volumes |
| How many injury crashes? | FARS has fatal crashes only | State crash records |
| Who visits this store? | LODES has home and work places, not trips | Trip data such as origin-destination analysis |

The server does not rate, rank or price a place. It returns records and rates from the past. Other limits:

- A crash rate covers a circle. Crashes on local streets count while most of the traffic there is missing from HPMS, so the rate can be too high in residential areas.
- `traffic_counts_near` and `fatal_crash_rate_near` read one state at a time. Near a state line they cover only the part of the circle in the state you name.
- NHTSA can still revise the crash file of the latest year.
- HPMS years differ per state. All 50 states and the District of Columbia answered for 2024 on December 15, 2026.
- Alaska and Michigan have no commuting flows for 2022 to 2024.

## Run it from source

```bash
git clone https://github.com/lovedata1983-hash/road-data-mcp-server.git && cd road-data-mcp-server
pip install -e ".[dev]"
pytest
road-data-mcp fetch-crashes && road-data-mcp fetch-flows CA
python scripts/demo.py
```

It uses the official MCP Python SDK 2.x over stdio. The code is under the Apache License 2.0. The data is US government data (see [DATA_LICENSE.md](DATA_LICENSE.md)).

## Documentation and related resources

- [Model Context Protocol documentation](https://modelcontextprotocol.io/docs/getting-started/intro)
- [HPMS, federal road volumes and how they are collected](https://www.fhwa.dot.gov/policyinformation/hpms.cfm)
- [FARS, the federal record of fatal crashes](https://www.nhtsa.gov/research-data/fatality-analysis-reporting-system-fars)
- [LODES, commuting flows from the US Census Bureau](https://lehd.ces.census.gov/data/)
- [TomTom Maps MCP server documentation](https://docs.tomtom.com/tomtom-maps-mcp/documentation/overview?utm_source=github&utm_medium=referral&utm_content=road-data-mcp-server)
- [maps-mcp-agent-templates: starter agents with maps tools](https://github.com/lovedata1983-hash/maps-mcp-agent-templates)
- [traffic-data-schemas: keys, joins and known traps of 13 road and traffic tables](https://github.com/lovedata1983-hash/traffic-data-schemas)
- [traffic-text-to-sql-benchmark: 32 questions with checked SQL on road and traffic tables](https://github.com/lovedata1983-hash/traffic-text-to-sql-benchmark)
