# Recurring ride matching

## Try it on localhost

The [running preview](http://localhost:8000/login) uses synthetic accounts, visible test codes and a private OSRM graph. Open it on the computer running the services. For a fresh installation, start [OSRM](../routing/README.md), then the [web app](../README.md#run-locally). Set `DEMO_MODE=true`, `OTP_TEST_MODE=true`, `MATCHING_DEMO=true` and `ADMIN_PHONE=9000000000` before starting the local demonstration. Keep these test accounts and visible codes out of a public installation.

1. Sign in as Nikhil with `9000000401`. Open the [driver dashboard](http://localhost:8000/driver). It defaults to the next available day. Compare Morning and Evening. Each search takes place on a dated recurring trip.
2. Try the alternative groups menu. **Choose riders** lets you select a different combination and **Check route** recalculates it. Try Aarav and Meera for incompatible times or Aarav and Rohan for excessive detour. Return to **All groups**. Rejecting a group hides that combination for this driver, date and direction. Choose a different day to repeat the original scenario.
3. Choose **Accept recommended group** for a weekday morning. The driver has accepted, and the seats are now reserved. For admin review, sign out or use another browser profile. Sign in as `9000000000`, open [Match Management](http://localhost:8000/admin/matches) and approve the **Nikhil** OSRM group. The separately seeded auto ride has illustrative numbers.
4. Each selected rider signs in and accepts under [Find a Match](http://localhost:8000/app/match). For the unchanged morning example use `9000000301`, `9000000303`, then `9000000302`. Return to the driver dashboard, select the same shift and refresh. Confirmation needs every rider. The evening leg requires a separate search and acceptance.
5. To try another group use a different weekday, or **Withdraw ride** on the current shift. Driver withdrawal, admin rejection, rider decline or a single-trip skip release the group. A skipped trip itself stays skipped. Other dates remain intact.

### Demonstration records

Synthetic commuters recur Monday through Friday. Nikhil has an approved three-passenger taxi with weekday availability from 07:00 to 11:00 and 17:00 to 21:00 IST. The driver can serve the four listed residential areas. Real accounts and demonstration accounts are kept in separate candidate pools.

| Phone | Name | Home | Office | Arrive / leave | Extra ride limit |
| --- | --- | --- | --- | --- | --- |
| 9000000301 | Aarav | Sector 143 | Windsor Grand | 09:00 / 18:00 | 15 min |
| 9000000302 | Diya | Sector 137 | HCLTech Corporate Campus | 09:00 / 18:00 | 15 min |
| 9000000303 | Ishaan | Sector 137, adjusted pin | Windsor Grand | 09:00 / 18:00 | 15 min |
| 9000000304 | Kavya | Sector 93B | Windsor Grand | 09:03 / 18:03 | 15 min |
| 9000000305 | Meera | Sector 137 | Windsor Grand | 10:20 / 19:20 | 15 min |
| 9000000306 | Rohan | Sector 44 | Advant Navis Business Park | 09:00 / 18:00 | 4 min |

## What the system computes

The [driver endpoints](../backend/app/routers/pools.py) read the same requests, plans, dates and adjusted pickup pins that booking writes. The [matching logic](../backend/app/pooling.py) accepts plain Python data and a road adapter. [Private OSRM](../backend/app/pool_roads.py) supplies directed travel times, road distances and GeoJSON. The [admin teaching scenarios](../backend/app/technology_demo.py) stay isolated. The teaching costs and simulated fare calculations never enter a shared-drive recommendation.

### Filtering and sequence search

- A search covers one date, direction and approved active vehicle. Travel must be on both the driver's available weekday and the rider's active plan and request, with a matching dated trip. Skipped, already allocated, inactive and out-of-area trips are ineligible. The driver's service areas must include the home or office. Vehicle preference must match or be “any”. Recorded licence and insurance expiries are checked.
- The existing generator creates dated trips through today plus 14 days. Run `python -m app.worker --once` from the backend directory daily to extend that horizon. Searches read existing trips. A stored recurring preference does not imply automatic approval on every date.
- From up to 100 eligible database rows in target time, name and user ID order, keep up to eight distinct commuters by default. Compute a full solo drive for each selected commuter in that shift's direction. Use the [OSRM Table service](https://project-osrm.org/docs/v5.24.0/api/#table-service) for directed leg times and distances between their stops and optional driver endpoints. Points that cannot be routed within the configured road snap limit are excluded.
- Enumerate groups of two to the smaller of available seats and the configured group cap. Enumerate pickup and drop-off sequences with pickup first for each passenger. No empty leg is allowed between passenger stops. Groups are capped by actual passenger seats even if some passengers could leave early. The optional Noida driver start and finish add real legs and count toward availability, driving time, road distance and the savings check.
- Use a 30-second dwell at each passenger stop including co-located stops. For each permissible time interval subtract the cumulative time to that stop. Intersect all resulting shift-start intervals, accounting for the full journey including dwell. Use the latest feasible start for mornings and the earliest for evenings. Morning arrival is between the deadline minus the wait allowance and the deadline. Evening boarding is between requested departure and departure plus the allowance. An explicit earliest morning departure is also respected. No additional mid-route holding is modeled.
- Passenger time runs from pickup to arrival at drop-off, including pickup and intervening dwell. Subtract the solo time and distance, flooring increases at zero. Reject a route exceeding the smaller of rider and system time limits, the extra-distance limit or a recorded maximum ride duration. Require at least 5% less vehicle distance than the sum of individual drives by default.
- Rank feasible orders by driving seconds, then metres and deterministic stop order. Recheck up to four leading orders per group using full [OSRM Route responses](https://project-osrm.org/docs/v5.24.0/api/#route-service), including actual leg durations, distances and road access. Choose the lowest-cost revalidated order. The driving graph uses the OSRM car profile, with no live traffic. Stops permit a change of direction when routable. No synthetic line or ETA is substituted during failures.
- Rank feasible groups first by passengers served, then score, driving time, distance and trip IDs. Up to ten alternatives are returned. A two-person group may have a higher score than the recommended three-person group. **Choose riders** allows a driver to prioritize that pair. Search bounds and shortlist checks preclude a guarantee of global optimality or fleet-wide allocation.

### Scoring after all feasibility checks

Each component is clamped to [0,1]. The displayed score is 100 × (0.30 T + 0.30 R + 0.20 D + 0.10 P + 0.10 W).

| Factor | Calculation |
| --- | --- |
| T · timing | 1 minus the spread between earliest and latest requested office times divided by the maximum spread. A larger spread fails before scoring. |
| R · route overlap | Project each solo line locally in Noida, divide segments into pieces no longer than 20 m or half the tolerance, and length-weight their midpoints. A match needs a midpoint on the other trace within 35 m and a heading difference of at most 45°. Average the covered fractions in both directions for each pair, then average across pairs. |
| D · detour | 1 minus the mean fraction of the rider's effective additional time budget consumed. A zero allowance requires zero extra time and then contributes full credit. |
| P · pickup proximity | Average across pairs of 1 minus the shorter available directed road distance between their pickups divided by 8 km, floored at zero. |
| W · waiting | 1 minus mean early office arrival in the morning or late pickup after requested departure in the evening divided by the wait allowance. |

Overlap is a spatial approximation. Closely parallel roads can count as overlapping. The final shared itinerary still has to be drivable and meet every hard constraint. Estimates use the selected road graph. Pickup pins and snapped road endpoints can differ. Actual entrances, road closures and live travel times need field verification.

## API and consistency

All endpoints below require an authenticated driver. Server-side roles also govern review and rider response. A search body has an ISO `day`, `direction` of `morning` or `evening`, optional `start` and `end` catalogue labels, and optional distinct `trips` IDs for manual selection.

| POST endpoint | Result |
| --- | --- |
| `/api/driver/groups/search` | Current reservation or candidates and ranked groups, including reason, metrics, route and fingerprint. |
| `/api/driver/groups/dismiss` | Hide the selected trip combination for that driver and shift. |
| `/api/driver/groups/accept` | Resubmit the shift, anchors, trip IDs and returned fingerprint. The server recalculates and rejects changes before reserving seats. |
| `/api/driver/groups/{id}/withdraw` | Release an owned group. |
| `/api/admin/matches/{id}/decision` | Existing admin review with an eligibility and hold check. |
| `/api/commuter/proposals/{id}/respond` | Existing rider response and all-party confirmation. |

The server disregards client-supplied costs. OSRM calls finish before the write lock. Then the server reloads the driver, vehicle, riders and trip eligibility. [Reservation helpers](../backend/app/reservations.py) serialize short updates with SQLite BEGIN IMMEDIATE or a PostgreSQL transaction advisory lock. The `ride_holds` primary key is person, date and direction. It covers the driver and each commuter. An overlapping window in the opposite direction also blocks assignment. One shift allows one reserved group per person. Trip state, participants, driver's acceptance, holds, GeoJSON route and numbered stops commit together. Rejection releases the entire itinerary so its old score cannot survive a rider change. Upcoming reservations must be released before editing availability or commute details.

The application creates `ride_holds` and `dismissed_groups` on startup. The remaining data uses the existing tables. The route column holds serialized GeoJSON for OSRM groups. Solo geometries and the search cache live only during a search. A reserved route, metrics and passenger stops persist in the database. Limit database and dashboard access accordingly. Approved drivers can see candidate names and locations. Group participants can see the shared route and stops. Keep the demonstration restricted to synthetic data.

## Configuration and hosting

See [.env.example](../.env.example). Restart the application after changing settings.

| Setting | Default | Purpose |
| --- | --- | --- |
| MATCHING_DEMO | false | Seed the six synthetic commuters and driver when DEMO_MODE is also enabled. Existing records are preserved. |
| MATCH_WEIGHTS | 0.30,0.30,0.20,0.10,0.10 | Five nonnegative T, R, D, P, W weights totaling one |
| MATCH_WAIT_MIN / MATCH_SPREAD_MIN | 12 / 25 | Per-person time window and maximum office timing spread |
| MATCH_DETOUR_MIN / MATCH_DETOUR_M | 15 / 4000 | Upper limits on extra ride minutes and metres |
| MATCH_PROXIMITY_M / MATCH_OVERLAP_M | 8000 / 35 | Proximity scoring scale and directed geometry tolerance |
| MATCH_STOP_S / MATCH_MIN_SAVING | 30 / 0.05 | Dwell seconds and minimum fraction of separate driving distance saved |
| MATCH_POOL / MATCH_GROUP_SIZE | 8 / 3 | Search at most ten candidates and at most four riders per group, within vehicle capacity |
| ROUTING_PROVIDER / ROUTING_URL | osrm / http://127.0.0.1:5005 | Private OSRM route and table service |
| MAX_ROAD_SNAP_M / ROUTING_TIMEOUT_S | 150 / 6 | Pin-to-road tolerance and per-call timeout. A search stops issuing queries after 25 seconds. |
| MATCH_PRIVATE_OSRM_HOST | empty | Exact hostname of an operator-controlled HTTPS router when hosted separately. Leave empty for loopback. |

For future Render hosting provision the OSRM graph separately. Set an HTTPS base URL and the matching private hostname for a separate service, or use loopback if sharing the network namespace. The host flag is an operator trust decision for a private service handling coordinates. Never set it for a public router. The individual preview's external-host prompt does not authorize public sharing of group data. Use restricted network access, avoid request-path logging and redact locations in telemetry. GraphHopper is only an optional individual preview adapter. No paid map key is required. No hosted deployment was performed.

The pilot uses a per-process rate limit, bounded synchronous search and a single transaction lock. At higher traffic, measure query latency, partition workloads, introduce a shared limiter and test the database lock strategy under production load. The engine optimizes a single driver and dated shift at a time. It does not guarantee fixed membership across days, model live traffic, run fleet dispatch or calculate new shared fares.

## Verification

Run `python -m pytest tests -q` from the backend directory. To include private OSRM integration cases, set `RUN_OSRM_TESTS=1` and start the matching graph on 127.0.0.1:5005. The integration cases use their own SQLite database. For the [browser exercise](../frontend/tests/groups.cjs), run the site on a separate disposable database with the sample accounts and graph. Install Playwright as in the [main test instructions](../README.md#tests), set `BASE_URL=http://127.0.0.1:8000` and `MATCHING_DEMO=true` in the test shell, then run `node frontend/tests/groups.cjs`. The test makes real changes to its demo records. Use a fresh instance for each run.
