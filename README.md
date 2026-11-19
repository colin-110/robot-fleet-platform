# FleetOps

[![CI](https://github.com/colin-110/robot-fleet-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/colin-110/robot-fleet-platform/actions/workflows/ci.yml)

Real-time monitoring and control for a fleet of robots. Robots stream
telemetry over MQTT, and operators watch the fleet live on a map, get alarms
and send commands. It is built to run a whole fleet on the smallest possible
server.

**[Live demo](https://robot-fleet-platform.vercel.app)**: sign-in is filled in
with the demo account (`demo` / `fleetops-demo`), and 20 simulated robots run
at 4 times real speed.

![Fleet dashboard](docs/images/dashboard-overview.png)

<details>
<summary>More screenshots: dark theme, analytics, phone</summary>

![Dashboard, dark theme](docs/images/dashboard-dark.png)
![Fleet analytics](docs/images/analytics.png)
<img src="docs/images/mobile.png" alt="Dashboard on a phone" width="300">

</details>

## Highlights

- **No data loss.** Robots keep every reading on disk until the server
  confirms it is stored. Chaos tests that kill robots, the API or the broker
  with `kill -9` mid-stream stored every reading exactly once.
- **Sends less.** Robot and server run the same predictor, and a robot sends
  only when reality strays past a tolerance: 55% fewer messages in the
  simulator, with every value's error bound shown.
- **Stores less.** History is kept as line segments within a guaranteed error
  instead of every reading: about half the disk after compression.
- **Spots trouble.** Battery runtime from a Kalman filter, offline detection by
  phi accrual, anomalies against fleet peers, and alarms that do not flap.
- **Small footprint.** 1,000 robots on one API process at 35% of a CPU core and
  134 MB of memory.
- **Secure by default.** Sign-in with roles, TLS for robots and browsers,
  per-robot keys, and CI that fails on leaked secrets or vulnerable packages.
- **Tested.** 942 tests, including end-to-end browser tests on desktop and
  phone screens, run on every push.

## Tech stack

| Part | Built with |
| :--- | :--- |
| Robot agent | Python, MQTT (paho), CBOR messages, SQLite outbox |
| Broker | Mosquitto 2.0 with go-auth for per-robot access, built from source |
| API | Python 3.13, FastAPI, SQLAlchemy (async), Alembic, Prometheus metrics |
| Database | TimescaleDB 2.31 on PostgreSQL 16 |
| Dashboard | React 19, Vite, Recharts, Leaflet |
| Testing | pytest, Vitest, Playwright, axe |
| Infrastructure | Docker Compose, GitHub Actions, AWS Lightsail (CloudFormation), Vercel, Let's Encrypt |

## Architecture

~~~text
Robot agent ──MQTT over TLS (QoS 1, CBOR, device keys, last will)──► Mosquitto ──► FastAPI ──► TimescaleDB
 on-disk outbox                                                         │  ack after    │     keyframes, line segments,
  ▲  ▲                                                                  │  commit       │     rollups, robot_state,
  │  └──── commands, settings, "stored up to N" ◄───────────────────────┘               │     commands, events, alarms
  └─ deletes only what the server confirmed                                             ▼
                                                                HTTPS + WebSocket ──► Dashboard (React)
~~~

The broker is the queue: the API acknowledges a message only after it is
committed, and the robot deletes a reading only after the API confirms it.
Every reading goes through one write path that inserts it, registers the robot
and updates its current state in a single transaction. There is no Redis and
no worker process.

More in [the architecture doc](docs/architecture.md), [operations](docs/operations.md)
and the design decisions:
[ADR 0001](docs/adr/0001-mqtt-and-timescale.md) (MQTT and TimescaleDB),
[ADR 0002](docs/adr/0002-efficiency-and-error-budgeted-telemetry.md) (efficiency and error budgets),
[ADR 0003](docs/adr/0003-line-segment-storage.md) (line segment storage).

## Engineering decisions

**Reliability**

- **Acknowledged after commit.** Messages are acknowledged only once stored,
  and the agent's outbox resends anything unconfirmed after a crash
  ([measured, with the remaining gaps](docs/architecture.md#measured-durability)).
- **Idempotent writes.** A reading is identified by `(robot_id, timestamp)`,
  the table's primary key, so a redelivered message is never stored twice.
- **Commands that reach offline robots.** Commands go into the robot's
  persistent session and run once; concurrent status updates cannot both win
  a transition.
- **Presence from the last will.** A robot whose connection drops shows as
  offline within a second, not after a minute of silence.
- **Fast clocks corrected.** A robot whose clock runs ahead has its readings
  moved back by the measured offset, keeping their spacing.

**Efficiency**

- **Compact messages.** A reading is 20 to 35 bytes of CBOR in a batch, against
  about 450 as JSON ([`agent/`](agent/README.md)).
- **Dual prediction and a message budget.** An operator sets one number for
  the fleet, and the server picks every robot's tolerance to meet it: tighter
  where an alarm, an anomaly or a watching operator makes accuracy matter.
- **Each field as line segments.** An hourly job stores every numeric field as
  straight lines within a tolerance at every instant, checked before anything
  relies on it. Raw readings are dropped only for hours that verified, after
  the data around alarms is copied to a year-long archive. This is the
  swinging-door idea industrial historians use, under the same error budget as
  the robots' predictions.
- **Exact rollups.** Minutes and hours are time-weighted, not averages of
  unevenly spaced rows.
- **Current state on write.** One row per robot, updated only by newer
  readings, so fleet status never scans history.
- **TimescaleDB.** One-day chunks, compressed after a day, and old raw data
  dropped as whole chunks instead of row by row.

**Monitoring**

- **Streaming intelligence.** Battery runtime from a Kalman filter, with its
  range; offline suspicion by phi accrual over each robot's own rhythm;
  anomalies as robust z-scores against fleet peers. Constant memory per robot,
  no history queries.
- **Alarms without storms.** Separate raise and clear thresholds, hold times,
  one open alarm per robot and kind, and signed webhooks with retries.
- **A dashboard that moves between messages.** The map runs the same
  predictor, so robots glide although they report rarely, each with its error
  bound drawn. A slow browser drops its oldest updates instead of stalling
  everyone else's.

**Security** (see [SECURITY.md](SECURITY.md))

- **Per-robot device keys.** Random, stored only as hashes, and the robots'
  broker credentials: a robot can only use its own topics.
- **Sign-in and roles** for both data and commands, with sign-in rate limits;
  the browser never holds the master API key.
- **Locked down by default.** TLS everywhere, ports on localhost only, no
  placeholder secrets accepted, patched non-root images, and every CI action
  pinned to a commit.

## Testing

942 tests, all run by CI on every push:

| Suite | Tests | Runs against |
| :--- | :--- | :--- |
| Backend | 741, 87% line coverage | A real TimescaleDB and Mosquitto broker |
| Robot agent | 70 | A real broker, including processes killed with `kill -9` |
| Dashboard | 122 | Components in jsdom (Vitest) |
| End-to-end | 9, each on a desktop and a phone screen | The whole stack, in Chromium (Playwright) |

Results of the latest run:

| Check | Result |
| :--- | :--- |
| All suites | 942 of 942 passing |
| Load test, 1,000 robots for 5 minutes | API at 35% of one CPU core on average and 134 MB of memory; readings stored within 2.5 s (p95); 0 rejected; repeated sends stored once |
| Accessibility (axe, WCAG 2 AA) | No serious issues on any screen, in either theme |
| Smoke test of the live site | 10 of 10 checks |
| Security scans | No leaked secrets (gitleaks), no known vulnerable packages (pip-audit, npm audit), no fixable high or critical issues in the 5 images (Trivy) |

What they cover:

- **Ingestion:** idempotency, fleet state, the MQTT consumer, presence, command
  push and broker auth against a real broker
- **The agent:** outbox durability, resends after a broker loses messages, a
  robot process killed with `kill -9`
- **Commands:** concurrency, idempotency and timeouts
- **Security:** device keys, rotation and revocation, sign-in and its limits,
  protected reads, refusing placeholder secrets
- **Storage:** line segments' error bound on hundreds of random paths, late
  data, verification, retention that keeps alarm data
- **Migrations:** every one applied to a real TimescaleDB, undone and redone,
  checked against the models, keeping readings through the move to a
  hypertable
- **Monitoring:** alarms, anomalies, the message budget, metrics, WebSocket
  reconnects
- **End to end, in a real browser:** signing in and staying signed in after a
  reload, a wrong password, live updates, search, sending a command, every
  page, and an accessibility scan

<details>
<summary>Running the tests</summary>

Backend, against a throwaway TimescaleDB and broker (port 5433, since the
local stack uses 5432). The suite empties the database it runs on, and refuses
one whose name lacks `test`:

~~~bash
docker run -d --rm --name fleet-test-db -p 127.0.0.1:5433:5432 \
  -e POSTGRES_PASSWORD=test -e POSTGRES_DB=fleet_test_db timescale/timescaledb:2.31.0-pg16
docker run -d --rm --name fleet-test-mqtt -p 127.0.0.1:1883:1883 \
  eclipse-mosquitto:2.0.22 mosquitto -c /mosquitto-no-auth.conf
cd backend
pip install --require-hashes -r requirements.lock && pip install -r requirements-dev.txt
DATABASE_URL=postgresql://postgres:test@localhost:5433/fleet_test_db \
  TELEMETRY_API_KEY=any-test-key MQTT_TEST_HOST=localhost PYTHONPATH=. \
  pytest tests/ --cov=app
~~~

Agent:

~~~bash
cd agent
pip install -e '.[test]'
MQTT_TEST_HOST=localhost pytest
~~~

Dashboard:

~~~bash
cd frontend/robot-fleet-dashboard
npm ci
npm run test:coverage
~~~

End-to-end, against the local stack (see [Run locally](#run-locally)), or any
deployment with `E2E_BASE_URL` (add `E2E_READ_ONLY=1` to skip sending a
command):

~~~bash
cd frontend/robot-fleet-dashboard
npx playwright install chromium
npm run test:e2e
~~~

Load test (local stack) and smoke test (a deployment):

~~~bash
python3 loadtest/run.py --robots 1000 --minutes 5
sh deploy/smoke.sh 52-3-21-149.sslip.io
~~~

</details>

## Run locally

Prerequisites: Docker and Docker Compose.

~~~bash
git clone https://github.com/colin-110/robot-fleet-platform.git
cd robot-fleet-platform
python3 backend/make_env.py    # backend/.env with random secrets; prints the admin password
docker compose up --build -d
~~~

This starts the API, the dashboard, TimescaleDB, the Mosquitto broker and a
simulator with 40 robots.

The dashboard is at https://localhost, with the demo account filled in on the
login screen. The `admin` password is the one the script printed (also in
`backend/.env`). The browser and the robots use certificates from a local
certificate authority made on first start, so the browser warns until you
trust it:

~~~bash
docker compose cp mqtt:/mosquitto/certs/ca.crt ./fleetops-ca.crt   # then import it into your browser or OS
~~~

The API is also at http://localhost:8000, for tools such as the load test.
Every port listens on this machine only; set `BIND_ADDRESS=0.0.0.0` to expose
them on your network, and `TLS_EXTRA_SANS` (for example `IP:192.168.1.8`) so
the certificate also covers the address robots use.

## Deployment

The dashboard is on Vercel, rebuilt on every push. The API, broker, database
and simulator run on a $7-a-month AWS Lightsail server defined in
CloudFormation, from images CI publishes after its tests pass. Deploying opens
SSH to your own address only for the duration, and ends with the smoke test.
See [deploy/](deploy/README.md).

## Repository structure

| Path | Contents |
| :--- | :--- |
| `backend/` | The API: routes, services, storage, alarms, migrations and its tests |
| `agent/` | The robot-side package (`fleetops-agent`) |
| `simulator/` | Simulated robots, each sending through its own agent |
| `frontend/robot-fleet-dashboard/` | The React dashboard, with its end-to-end tests in `e2e/` |
| `mosquitto/`, `timescaledb/`, `tls/` | The broker and database images, and the local certificate authority |
| `loadtest/` | Runs any number of robots and reports where the stack strains |
| `deploy/` | Hosting on AWS Lightsail, and the smoke test |
| `docs/` | Architecture, operations and design decisions |

## Limitations

A portfolio-scale system with synthetic robot data: one server, no high
availability or backups, and a public demo account. See
[SECURITY.md](SECURITY.md#known-limitations) for the full list.

## License

MIT
