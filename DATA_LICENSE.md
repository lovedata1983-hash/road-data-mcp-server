# Data licenses

The code in this repository is under the Apache License 2.0 (see `LICENSE`). The server reads US federal government data, which is not under copyright in the United States:

- **HPMS**: Highway Performance Monitoring System, Federal Highway Administration, read live from FHWA's public service. The volumes are prepared by the states.
- **FARS**: Fatality Analysis Reporting System, National Highway Traffic Safety Administration.
- **LODES 8**: LEHD Origin-Destination Employment Statistics, US Census Bureau.
- **Census geocoder**: US Census Bureau. The address you ask for is sent to this service.

`results/demo.json` holds the answers of one run on this data. Downloaded files stay in the cache folder on your computer and are not part of this repository.
