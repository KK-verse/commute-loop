# Road routing for the Noida pilot

FastAPI serves Leaflet and the pilot catalogue. A separate, private OSRM process computes drives using an OpenStreetMap road extract. The tile server supplies the background map. Routing works without Google credentials, billing, a public routing server or a database migration.

## How a preview works

1. Booking and My Commute share [route-preview.js](../frontend/js/route-preview.js). Choosing two supported endpoints triggers a preview after 350 ms. Changing a point clears the previous line and numbers, aborts pending work and invalidates late responses. The current view keeps up to two results in memory for the selected pair.
2. The browser calls `POST /api/maps/route` with a commuter token. Submit `origin` (pickup) and `destination` (office) as objects with `latitude` and `longitude`, plus `pickup_zone` and `direction` (`outbound` or `return`). Keep the pickup first for both directions. FastAPI validates the pair, then reverses it for the drive home. A return request can produce a different path, distance and duration.
3. [The provider adapter](../backend/app/routing.py) requests a full GeoJSON LineString in longitude, latitude order using the [OSRM Route service](https://project-osrm.org/docs/v5.24.0/api/#route-service). It checks numeric values, geometry and distance from each pin to the corresponding road endpoint. The result includes `geometry`, `distance_meters`, `duration_seconds`, `road_offsets_m`, `source`, `direction`, `objective` and `traffic_aware`.
4. Leaflet fits both pins and the entire blue path. The displayed kilometres and rounded minutes come from the router. The line starts and ends on the road. For offsets of 30 m or more, the summary reports both gaps in driving order. These gaps are excluded from driving distance and time. A campus entrance may differ from a building reference point.
5. If a preview fails, the user can retry, move the pin or select another destination. Unsupported locations are rejected. An unavailable router does not prevent saving a geographically valid commute. The preview creates no database records. Confirmation uses the existing recurring booking workflow.

### What “Recommended drive” means

We used OSRM Multi-Level Dijkstra (MLD) with the standard [car profile](https://github.com/Project-OSRM/osrm-backend/blob/v26.11.0/profiles/car.lua). Its `routability` cost uses modeled travel time with road preferences and turn penalties. The result can differ from both the minimum-distance and the minimum-time path. The graph reflects mapped road access, connectivity, one-way and supported turn restrictions at extraction time. Live traffic, temporary closures and guaranteed gate access are outside this model. The separate admin Technology Demo uses a small simulated graph and never supplies commuter previews.

## Pickup coverage

[OpenStreetMap contributors](https://www.openstreetmap.org/copyright) supply the road and polygon data under [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The source for the December 2026 build was the [Uttar Pradesh extract from OpenStreetMap France](https://download.openstreetmap.fr/extracts/asia/india/). [areas.geojson](../backend/app/areas.geojson) records source identifiers. The Noida [administrative boundary](https://www.openstreetmap.org/relation/18814682) contains the 22 reference points. The client and server both check the city boundary, the selected pickup area and the fixed office list.

| Area | Service rule |
| --- | --- |
| Sectors 44, 45, 46, 93A, 93B, 100, 107, 137 and 143 | Inside the mapped residential polygon containing the listed pickup. [Source IDs and verification](areas.py) |
| Sectors 104, 110 and 150, plus Raipur Khadar in Sector 126 | Inside the city and within 300 m of that zone's reference point by default |
| Corporate locations | One of the nine [catalogue entries](../LOCATIONS.md). BITS Tower and Elixir Business Park still have approximate coordinates. |

These are pilot service areas. A residential land-use polygon may cover only part of a sector. We found no confirmed, reusable official sector boundary download in [OneMap Noida](https://onemapup.nic.in/noida/) or the [ArcGIS sector layer](https://www.arcgis.com/home/item.html?id=47c0654348a2475882b86786a3ffb286). Confirm coverage and entrance pins with local operators before expanding. If GPS is unavailable, denied or too imprecise, use the manual picker and adjust the pin. Existing saved pins remain in the database. An out-of-area pin needs correction before reconfirmation.

## Configuration and privacy

Set these values in the application environment or root `.env` and restart FastAPI. See [configuration](../.env.example).

| Variable | Default | Meaning |
| --- | --- | --- |
| `ROUTING_PROVIDER` | `osrm` | Also accepts `graphhopper` for a self-hosted car profile or `disabled` to turn off routing. Unknown providers disable previews. |
| `ROUTING_URL` | `http://127.0.0.1:5005` | Base URL only. HTTP is allowed on loopback. Use HTTPS for other hosts. Exclude credentials, query strings and fragments. |
| `ROUTING_TIMEOUT_S` | `6` | Total provider timeout in seconds, greater than zero and at most 15. |
| `MAX_ROAD_SNAP_M` | `150` | Maximum pin-to-road gap at each end, 1–300 metres. |
| `PILOT_FALLBACK_RADIUS_M` | `300` | Pickup radius only for the four fallback areas, 1–500 metres. |

The default backend sends selected points to OSRM on the same computer. A remote configuration displays the hostname and requires user approval for that view before sharing coordinates. FastAPI checks `approved_host` against the configured hostname. No client-selected URL, redirects or environment proxies are used. Keep OSRM private. Its request path contains coordinates, so disable request logging and redact paths and bodies from tracing, proxy logs and debugging tools. Map tiles reveal the visible area to the tile provider. Follow the [tile usage policy](https://operations.osmfoundation.org/policies/tiles/) and keep visible attribution.

Successful previews have `Cache-Control: private, no-store`. A rolling per-user limit allows 40 requests per minute in each FastAPI process. Use a shared limiter for multiple workers. For Render, provision a reachable private router and graph separately, or configure an approved HTTPS routing host. The web build alone cannot start OSRM. Local validation covered OSRM. GraphHopper was tested with mocked responses only.

## Running OSRM locally

Use a workspace outside the repository for graph files. The release ZIP contains the exact clipped `routing-data/noida.osm.pbf` for this build alongside `commute-loop/`. A Git checkout can regenerate the clip as described below. All paths here assume PowerShell in a sibling `routing-data` directory and an active Python 3.11+ environment.

1. Download the matching [OSRM v26.11.0 release and source](https://github.com/Project-OSRM/osrm-backend/releases/tag/v26.11.0). On Windows x64 the tested asset was `node_osrm-v26.11.0-8-win32-x64-Release.tar.gz`. Its SHA-256 was `a94d8b02b4df0fb3436fc3891de862a132bf5b8f90d5697ddbad63ce82559921`. Extract it and the matching source archive in this directory. Keep the full profiles directory including its Lua dependencies.
2. Run the following preprocessing commands once per extract or profile change. Check that each succeeds. OSRM creates a family of `noida.osrm.*` files.

```powershell
./binding_napi_v8/osrm-extract.exe noida.osm.pbf -t 3 -p osrm-backend-26.11.0/profiles/car.lua
./binding_napi_v8/osrm-partition.exe noida.osrm -t 3
./binding_napi_v8/osrm-customize.exe noida.osrm -t 3
```

3. Start the router in its own terminal. This is the only OSRM command needed after a restart with the same graph.

```powershell
./binding_napi_v8/osrm-routed.exe --algorithm mld --ip 127.0.0.1 --port 5005 --threads 2 --verbosity WARNING noida.osrm
```

4. In another terminal, follow the [web application instructions](../README.md#run-locally). Sign in as the demo commuter `9000000101`, enter the visible test code and open **Book a commute**. Try Sector 107 and Windsor Grand, then select **Return**. For local demonstrations use synthetic data only.

### Refreshing data and verifying routes

The following Python packages are for preparing and auditing the graph. They are separate from the web runtime. For a new clip, download the [Uttar Pradesh PBF](https://download.openstreetmap.fr/extracts/asia/india/uttar_pradesh-latest.osm.pbf) and check the source checksum. Use a fresh output directory for each release. The clip keeps complete ways with a node in the buffered extent (77.27–77.56 E, 28.36–28.625 N) plus related restrictions and referenced objects. Routes outside the extract can be incomplete.

```powershell
python -m pip install osmium==4.4.0 shapely==2.2.0 httpx
python ../commute-loop/routing/extract.py uttar_pradesh-latest.osm.pbf noida.osm.pbf
python ../commute-loop/routing/areas.py noida.osm.pbf
```

The last command checks names, tags, geometry validity and coverage of catalogue points before rewriting `backend/app/areas.geojson`. Review any changes and recheck IDs if it fails. Rebuild and restart OSRM with the new graph, restart FastAPI, then run the [app tests](../README.md#tests) and the following audit against the matching road data.

```powershell
python ../commute-loop/routing/verify.py noida.osm.pbf
```

The audit samples each of eight paths at vertices and intervals of at most ten metres and checks proximity to OSM highway geometry. It detects graph or coordinate discrepancies. It cannot independently certify legal access, real-world accuracy or current road conditions.
