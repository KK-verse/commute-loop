# CommuteLoop development checkpoint

Tested locally on 18 December 2026. The test stack used FastAPI, disposable SQLite databases, Chromium, Leaflet and a private OSRM car graph built from [OpenStreetMap](https://www.openstreetmap.org/copyright) data for Noida. Demo names, vehicles and accounts are synthetic. Driving estimates exclude live traffic. Hosting and production readiness remain unverified.

## Matching scenarios — PASS

[Scenario tests](backend/tests/test_pool_api.py) created a fresh database per case, edited three commuter accounts through the booking API and configured an approved three-seat taxi through the driver API. Other demo accounts preferred a different vehicle. Each account had its own bearer token. All scenarios used Monday–Friday schedules, a future working day, a 07:00–12:00 driver window and a 17:00–22:00 return window. Evening departures were nine hours after office arrival. These three comparisons measure the morning shift. Independent homebound routing was exercised separately.

The expected result was the best feasible group, with hard constraints applied before scoring. Default limits were 15 minutes and 4 km extra travel per rider, 12 minutes of early arrival or evening waiting, 25 minutes of office-time spread, 30 seconds per stop and at least 5% combined distance saving. Each case evaluated AB, AC, BC and ABC. Search used pickup-before-drop-off permutations, a directed road matrix and full OSRM rechecks for up to four leading orders per combination. See the [algorithm guide](matching_engine/README.md).

### Inputs and solo results

| Case | Rider | Sector | Office | Arrive / depart IST | Road km | Solo min |
|---|---|---|---|---|---:|---:|
| 1 | A | 93A | Windsor Grand | 09:00 / 18:00 | 6.457 | 10.56 |
| 1 | B | 104 | Windsor Grand | 09:00 / 18:00 | 4.322 | 7.03 |
| 1 | C | 107 | Windsor Grand | 09:10 / 18:10 | 5.262 | 8.65 |
| 2 | A | 137 | Windsor IT Park | 09:00 / 18:00 | 10.888 | 14.22 |
| 2 | B | 104 | Windsor Grand | 09:05 / 18:05 | 4.322 | 7.03 |
| 2 | C | 107 | HCLTech Corporate Campus | 09:10 / 18:10 | 6.259 | 10.50 |
| 3 | A | 107 | Windsor Grand | 09:00 / 18:00 | 5.262 | 8.65 |
| 3 | B | 104 | HCLTech Corporate Campus | 09:05 / 18:05 | 5.319 | 8.88 |
| 3 | C | 143 | Advant Navis Business Park | 11:00 / 20:00 | 4.127 | 8.37 |

### Compatibility

The score is 100 × (0.30 T + 0.30 R + 0.20 D + 0.10 P + 0.10 W). T measures time spread, R same-direction solo geometry overlap, D remaining detour budget, P road pickup proximity and W remaining wait allowance. R uses a 35 m tolerance and a 45° heading threshold. Values below are rounded. Infeasible groups have no score.

| Case | Group | T | R | D | P | W | Score / 100 |
|---|---|---:|---:|---:|---:|---:|---:|
| 1 | BC recommended | .60000 | .85451 | .91039 | .87335 | .60333 | 76.61 |
| 1 | AB | 1.00000 | .53353 | .72350 | .33533 | .97792 | 73.61 |
| 2 | BC recommended | .80000 | .28671 | .85756 | .87335 | .95472 | 68.03 |
| 2 | AB | .80000 | .00000 | .62361 | .00244 | .65632 | 43.06 |
| 3 | AB recommended | .80000 | .27753 | .85756 | .87335 | .95472 | 67.76 |

| Case | AB overlap | AC overlap | BC overlap | Exclusion |
|---|---:|---:|---:|---|
| 1 | 53.35% | 47.62% | 85.45% | AC and ABC failed detour checks. A was feasible with B but scored lower. |
| 2 | 0.00% | 19.66% | 28.67% | AC and ABC failed detour checks. AB passed constraints but had no measured same-direction overlap. |
| 3 | 27.75% | 0.00% | 0.00% | AC, BC and ABC failed the time spread test. C was 115–120 minutes later. |

The current rule treats route overlap as a weighted preference. The zero-overlap alternative in case 2 is a useful example for future policy review. No weights or limits were changed to force a result.

### Actual optimized routes

All three recommended routes used two of three available passenger seats (66.7%). Each passed the time, wait, detour, capacity and savings checks. No driver approach or continuation was specified. The displayed clocks round to minutes. Road metrics were compared to fresh OSRM requests using the chosen waypoint sequence. The tests also recomputed the weighted sum and checked the accepted group prevented further commute edits.

| Case | Stops in chronological order | Road km | Drive min | With stops min | Additional distance / time per passenger |
|---|---|---:|---:|---:|---|
| 1 | Pick C 08:50, pick B 08:52, drop B 09:00, drop C 09:00 | 5.335 | 9.34 | 11.34 | C +0.073 km / 2.19 min, B +0 km / 0.50 min |
| 2 | Pick C 08:55, pick B 08:57, drop B 09:05, drop C 09:09 | 7.426 | 12.77 | 14.77 | C +1.167 km / 3.77 min, B +0 km / 0.50 min |
| 3 | Pick A 08:50, pick B 08:52, drop A 09:00, drop B 09:04 | 7.426 | 12.77 | 14.77 | A +0.073 km / 1.69 min, B +1.094 km / 2.59 min |

Cases 1 and 2 picked up C first despite the accounts being booked in A, B, C order. The six-commuter demonstration separately returned three-person groups, alternative pairs and distinct morning and evening routes.

## Synchronization and session findings

- **PASS after fix** — All tabs originally read the same localStorage token and user. Signing in or clearing state in one tab changed the credentials supplied by another. Tokens and account information now use sessionStorage. Legacy shared credentials are removed. Delayed responses with a different token cannot clear the current account. The server checks JWT expiry, session ownership, stored expiry, revocation and role. Use a fresh tab per account. A duplicated tab can inherit a copy of a session, and signing out revokes that same session everywhere.
- **PASS after fix** — The driver and commuter pages used one-time reads. The admin request page forced a full refresh every 15 seconds. Booking committed synchronously. The worker extends future trip dates and is outside the recommendation request path. There was no need to wait for it. The first change-check implementation still showed substantial delay across independent browser contexts.
- **PASS after fix** — A successful relevant write wakes waiting signed-in dashboards. A database fingerprint detects changed records across processes. The wait releases its database connection, times out after 20 seconds and pauses in hidden tabs. Focus and same-origin messages cause a recheck. No coordinates, tokens or account details cross the message channel. A changed recommendation cancels the obsolete fetch. Generation checks protect route and page renders. Active forms are preserved. Manual selections require a fresh server check. Dashboard API reads bypass browser caching.

### Observed latency in milliseconds

Single local Chromium runs in independent browser contexts using a test HTTPS server. These are observations, with no percentile or production latency claim. [Reproduction script](frontend/tests/sync.cjs) edits Aarav's pickup, office and arrival to Sector 137, HCLTech and 09:01. Visible route measurements include the debounce. The save measurement spans browser request to response including commit. Dashboard and review measurements start at the successful write response and end at the observed DOM change.

| Operation | Initial revision timer | Final notification run | Status |
|---|---:|---:|---|
| Pickup change to displayed route | 720 | 567 | PASS |
| Office change to displayed route | 684 | 595 | PASS |
| Edited booking save | 59 | 37 | PASS |
| Recommendation search request to displayed result | 517 | 369 | PASS |
| Save to driver update | 11,412 | 404 | PASS |
| Save to admin request update | 13,237 | 114 | PASS |
| Driver acceptance to commuter review notice | 14,700 | 207 | PASS |

The three isolated scenario API searches took 395, 323 and 306 ms respectively in the recorded scenario run. Other workers may take up to the fallback interval plus network and calculation time. The fingerprint query uses aggregate table reads and signals are process-local. Load testing and shared event infrastructure remain future work.

## Regression and edge cases

The final backend command was `python -m pytest tests -q --tb=short` from `backend` with `RUN_OSRM_TESTS=1`. **49 passed** with one Starlette TestClient deprecation warning. Browser scripts used Playwright Chromium, a temporary database and intercepted tile requests. The role workflows ran in independent contexts. A separate regression deliberately shared a browser context to reproduce the original tab problem. Run the synchronization and group scripts against fresh instances as described in the [README](README.md).

| Test input | Expected and observed result | Status |
|---|---|---|
| Registration, wrong OTP, expired server session, logout, multiple roles and tab reload | Invalid access rejected. A separate commuter login survived admin logout. Driver denied admin API access. | PASS |
| Public map at 1280, 375 and 320 px | Noida locations, search, categories, fit, zoom, reset and custom tile configuration exercised by map.cjs | PASS |
| Booking at 1380, 390 and 320 px | Registration, selection, manual adjustments, save, reload and edit worked. Simulated geolocation failures offered fallback. Invalid zone inputs rejected. | PASS |
| Four solo journeys both ways at 1380 and 390 px | OSRM figures and lines displayed. Changing a selection cleared stale geometry. Retry and cached directions passed. | PASS |
| Working days, trip generation, skip, incompatible driver hours or day | Dates stayed unique, skips persisted and unavailable riders or drivers were excluded. | PASS |
| Pending driver, approved vehicle, availability edit, oversized or duplicate group | Pending driver blocked. Approved driver and capacity controls worked. Duplicate or oversized submissions rejected. | PASS |
| Six candidates, three seats, different offices, optional driver stops | Feasible alternatives, numbered map, driver legs and a separate return calculation verified. | PASS |
| Manual combination, rejected option, no compatible pair, stale fingerprint, offline router | Recalculation required. Rejected option hidden, impossible selections blocked, router failure reported with retry. | PASS |
| Duplicate acceptance and two competing drivers | Each race yielded one successful assignment and one conflict. One set of holds remained. | PASS |
| Already reserved commute edited through booking API | HTTP 409 protected each reserved scenario. | PASS |
| Admin request records and simulated teaching scenarios | Updated requests visible, admin actions role-gated and simulated scenarios remained isolated. | PASS |
| Admin approval, commuter approvals, status and route | Admin reviewed the proposed OSRM group. Three riders accepted. Driver and commuter confirmed views displayed the result. | PASS |
| Driver withdrawal, admin rejection, rider decline and skip | Reservations released. Skipped trip remained skipped. | PASS |
| Group browser workflow at 320, 390 and 1360 px | Stop selection, map labels, alternatives, manual checks, outage recovery and approvals passed across tested widths. | PASS |
| RENDER=true with a throwaway secret and no router URL | Configuration disabled routing, visible OTP and demo defaults. | PASS |
| Physical GPS, live traffic, non-Chromium devices, production SMS, PostgreSQL under load, live Render router | No production deployment or field tests performed. | NOT TESTED |

## Checkpoint boundaries

The private OSRM graph is required for road calculations. A hosted web service needs its own reachable private OSRM endpoint. The developer's loopback service cannot serve Render. Local setup, data provenance and deployment settings are documented in [routing](routing/README.md) and [matching](matching_engine/README.md). The Windows startup helper was syntax-checked. The running graph was built using the underlying CLI commands. Fresh-machine installation of the helper was not tested.

Only source, test fixtures, public pilot geography, vendored Leaflet assets, setup scripts and documentation belong in the checkpoint. The staged file inventory and common credential patterns were reviewed. Development-only Docker Compose defaults must be replaced for hosting. A pattern scan cannot establish production security. No private database, local environment file, TLS key, graph binary or generated demonstration archive is included.
