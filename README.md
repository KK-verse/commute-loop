# CommuteLoop | Noida pilot

FastAPI serves the web app, role-based accounts and recurring requests. The pilot has 13 residential pickup zones and 9 corporate destinations. No frontend build, map keys or billing credentials are required.

This development checkpoint includes real Noida road routing, recurring requests, driver-led group optimization, admin review and rider confirmation. See the [test report](TEST_REPORT.md) for measured results. It has not been validated on a hosted routing service.

## Run locally

Use separate browser tabs for each account. Open the login page independently in each tab. Duplicating a tab can initially copy its session. Tokens stay in session storage. Signing out revokes that session on the server. Without a configured JWT_SECRET, local development generates a random key at startup and restarting requires a new login. Set one strong, consistent environment secret for multiple workers.

Prepare the Noida clip, matching profile and OSRM tools using the [routing guide](routing/README.md). From the repository root in PowerShell, run `./routing/start-osrm.ps1 -DataDirectory ../routing-data -Build` once with a fresh data folder. Omit `-Build` for later starts. Keep the router terminal open and start FastAPI in another terminal.

From the repository root in a Python 3.11 or 3.12 virtual environment, run

```sh
python -m pip install -r backend/requirements.txt
python -m uvicorn app.main:app --app-dir backend --port 8000
```

For real driving previews, start the [separate local OSRM process](routing/README.md) on port 5005. The site can accept a valid booking during a routing outage. It displays an error and a retry option if no route is available.

Open [CommuteLoop](http://localhost:8000). Local defaults use SQLite, simulated accounts and visible test codes. Use test data only. For local PostGIS, copy `.env.example` to `.env` and run `docker compose up --build`.

## Demonstrate a request

1. Register as a commuter with a new test number. Enter the code shown in test mode. Open **Book a commute** from the dashboard.
2. Choose **Sector 46** on the map or by name. Alternatively, select **Use my current location** and grant permission. The browser requests a single position. Unavailable, imprecise and unsupported locations have a manual fallback.
3. Drag the selected pickup or use **Adjust pickup pin** to tap a nearby point. Pick **Windsor Grand** in Sector 126. Review the recommended drive and select **Return** for a separate route home. Set both office times in IST and select travel days.
4. Review and confirm. **My Commute** shows the saved pins and a fresh route preview. Check **Recurring Schedule** and **Upcoming Trips**. Account and vehicle preferences are under **Profile**.
5. In a separate browser profile, log in as the demo admin and open Requests. The Noida request appears there. Booking creates a request and recurring trips. Driver assignment remains separate.

The public [Noida map](http://localhost:8000/map), booking form and driver setup use [one catalogue](backend/app/noida.json) served by `/api/config`. [Coordinate sources](LOCATIONS.md) cover the locations and identify approximate points at BITS Tower and Elixir Business Park. Residential points are references within zones. Both the browser and FastAPI check the Noida city polygon and the selected residential area. Nine zones have mapped residential polygons. Sector 104, Sector 110, Sector 150 and Raipur Khadar use an adjustable 300 m pilot radius within the city. See [coverage and sources](routing/README.md#pickup-coverage). Corporate locations are fixed. The browser sends the selected points to FastAPI to preview a drive before confirmation. The booking is saved on confirmation. The map provider sees requests for the visible tiles.

Default tiles come directly from https://tile.openstreetmap.org with browser caching and visible attribution. Follow the [OSM tile policy](https://operations.osmfoundation.org/policies/tiles/). Keep browser referrers enabled and avoid bulk fetching or offline downloads. For higher traffic, configure an OSM-based HTTPS raster XYZ service with `TILE_URL` containing `{z}/{x}/{y}` and `TILE_CREDIT` containing its plain-text credit. Both settings are public. Restart the service after changes.

## Data upgrade

Take a database backup before upgrading. Startup applies an idempotent conversion for the original flagged demo accounts and simulated seed routes. It uses known sample phone numbers, ownership and demo flags for the account data. No tables or real users are dropped. Pre-pilot saved locations, requests, plans and trips remain in the database. Only records tied to server-validated Noida locations are included in pilot queries and trip generation. A returning commuter must select a new Noida commute. Older records are not reused for it. Legacy drivers need to choose pilot service areas and undergo review.

## Routing and matching

Leaflet 1.9.4 displays OpenStreetMap roads. Booking and My Commute use the authenticated `POST /api/maps/route` endpoint for driving directions, kilometres and estimated minutes. Search stays local. OSRM optimizes the car profile's travel cost including road preferences and turn penalties. Times exclude live traffic. The preview does not calculate fares. [Architecture, privacy and setup](routing/README.md).

The **Technology Demo** calculates fastest paths with Dijkstra on a small simulated graph, breaking equal travel times by distance. It tests insertion orders under capacity and time constraints. Its segment costs, fares and times are examples. The demo does not write operational records. The seeded proposal exercises the existing review and acceptance lifecycle. The [shared-ride engine](matching_engine/README.md) uses private OSRM to compare individual and shared drives on actual recurring trip dates.

## Signing in during development
OTP is in **TEST mode** (no SMS provider): the code is shown on screen, labelled TEST OTP. Set `OTP_TEST_MODE=false`
and wire an SMS provider in `routers/auth.py` for real use.
Demo mode seeds clearly labelled **simulated** Noida data:
- Admin: `9000000000` (ADMIN_PHONE)
- Commuters: `9000000101`, `9000000102`, `9000000103`; approved driver: `9000000201`; pending driver: `9000000202`
Try the seeded match flow.  admin approves the demo match (Match Management) -> commuters accept (Find a Match) -> driver accepts (Ride Requests) -> trips become CONFIRMED.


### Try the six-commuter matching demo

Set `MATCHING_DEMO=true` with local demo mode and test OTP enabled before starting the server. Sign in as driver `9000000401` and choose a date and shift on the dashboard. Compare alternatives or choose riders. Accepting reserves the seats and opens an admin proposal. Sign in as `9000000000` to review the OSRM proposal. The selected riders then respond on **Find a Match**. See the [account table, scoring method and test instructions](matching_engine/README.md).

Keep the private route service on loopback for local testing. The group search needs OSRM Route and Table services. For a separate operator-controlled HTTPS router, explicitly configure `MATCH_PRIVATE_OSRM_HOST` to match the hostname in `ROUTING_URL`. Leave this unset for public providers. Demo and regular accounts are separate.

## Render deployment

This branch is a development checkpoint. When RENDER=true, the application requires a JWT_SECRET of at least 32 characters, defaults demo and visible OTP modes off, and leaves the routing URL empty unless explicitly configured. Hosted loopback refers to the hosting environment. It cannot access the developer's computer. Configure a reachable private HTTPS OSRM service with Route and Table support, the same car profile, a maintained Noida graph, access controls and redacted logs. Set ROUTING_PROVIDER=osrm, ROUTING_URL to the base URL and MATCH_PRIVATE_OSRM_HOST to its exact hostname. Verify both individual and group routes before enabling hosted service. The individual preview requires user approval for the remote host. Production SMS and secure operational configuration remain prerequisites.

Plan a separate OSRM service before enabling hosted previews. The web build contains the pilot polygons and no OSRM graph. Loopback works only when the router shares the web service's network namespace. For a separate host configure an HTTPS `ROUTING_URL` and review operator privacy controls. Set `ROUTING_PROVIDER=disabled` to omit previews.

1. Push the complete updated repository, including the JSON catalogue, JS, CSS and Leaflet assets, to a branch connected to Render. Use a **Python web service** with repository root left blank. The backend-only Dockerfile omits the frontend. Follow the [Render FastAPI guide](https://render.com/docs/deploy-fastapi).
2. Set the build command to `pip install -r backend/requirements.txt` and the start command to `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT`. Set health check path to `/api/health`.
3. Set `JWT_SECRET` to a long random secret and configure `ADMIN_PHONE`. Use `DEMO_MODE=true` and `OTP_TEST_MODE=true` **only in an access-controlled demonstration with synthetic data**. Visible codes let anyone sign in as any account, including admin. Before public use, integrate an SMS provider, disable test OTP and use a separate clean database with demo mode off. Turning off demo seeding does not remove existing demo accounts.
4. For persistence, set `DATABASE_URL` to a PostgreSQL connection string. The application normalizes standard PostgreSQL URLs and needs permission to enable [PostGIS](https://render.com/docs/postgresql-extensions). The default local SQLite file on an ephemeral filesystem is suitable only for throwaway demos. Store any private driver documents on persistent storage via `DOCUMENT_STORAGE_DIR`.
5. The web app creates the initial trip horizon on confirmation. To extend it, run a scheduled job from the repository root with the same database and environment using `cd backend && python -m app.worker --once` daily. Alternatively run the looping worker with `cd backend && python -m app.worker`. Hosting and storage costs depend on the selected infrastructure.
6. Open the deployed **HTTPS** site directly. Check `/api/health`, `/map` and the sign-in flow above. Allow location access on the device and for the site. Avoid a restrictive geolocation Permissions Policy or a cross-origin frame. [Browser geolocation requirements](https://developer.mozilla.org/en-US/docs/Web/API/Geolocation/getCurrentPosition).

## Tests

Run backend tests from `backend/` with `python -m pytest tests -q`. For browser tests, start the local app with a disposable database, default demo accounts and test OTP enabled. In a second shell at the repository root run

```sh
npm install --no-save --package-lock=false playwright
npx playwright install chromium
node frontend/tests/map.cjs
node frontend/tests/booking.cjs
# Requires the local OSRM service
node frontend/tests/routing.cjs
```

These tests intercept external tile requests. They default to `http://127.0.0.1:8000` and accept a local `BASE_URL`. The booking test creates accounts and edits sample driver availability. The routing test changes the demo commuter's saved commute. Run both on a disposable database.

Run the isolated scenario suite with RUN_OSRM_TESTS=1 and the private graph online. Run `node frontend/tests/sync.cjs` and `node frontend/tests/groups.cjs` separately against fresh disposable databases with MATCHING_DEMO=true, DEMO_MODE=true, OTP_TEST_MODE=true and ADMIN_PHONE=9000000000. Set BASE_URL to the local test origin and MATCHING_DEMO=true in the Node shell. Each workflow changes test records.
