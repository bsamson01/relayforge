# RelayForge

A local integration reliability lab. Follow a synthetic webhook from signed ingress through a durable queue, automatic retries and dead-letter recovery, all inside a responsive control plane.

![RelayForge webhook workbench showing delivery filters, event stream, and selected dead-letter inspector](docs/dashboard.png)

[Mobile layout screenshot](docs/mobile.png). Both images come from real local synthetic events, not design mockups.

## Run it

Python 3.10+ is all you need. No npm installation, database server, accounts, API keys or paid services.

```sh
python3 relayforge.py
```

On Windows, use `py relayforge.py` instead. Open **http://127.0.0.1:8741**.

### Three-minute demo

1. **Healthy**: send a signed event; watch it arrive and become delivered.
2. Resend the last event: the same event ID is deduplicated, with no extra delivery attempt.
3. **Flaky**: send another event; its first attempt fails with 503, then the worker retries after one second.
4. **Offline**: inject an event. After three attempts (1s, then 2s backoff), the event goes to the dead-letter queue.
5. Select the failed event and inspect the timeline. Change back to Healthy and replay it. The original event ID remains; a new retry budget is allocated, and old attempts remain visible.

The dashboard shows actual state from SQLite, not mocked UI counters. Results survive process restarts. Events are deliberately fabricated and destination health is simulated; there are no outbound HTTP calls.

## Design

```text
signed JSON --> HMAC + timestamp + schema --> SQLite durable event queue
                        duplicate ID --> no second delivery
                                      worker --> fixed simulator
                                          |--> delivered
                                          |--> retry (1s / 2s)
                                          '--> dead letter --> explicit replay

                 dashboard <-- snapshot + append-only event timeline
```

- **Authenticated ingress:** HMAC-SHA256 over a timestamp and the raw body, constant-time comparison and a five-minute replay window.
- **Validation:** allowlisted event types and exact fields, bounded request bodies, and integer amount cents.
- **Idempotency:** duplicate IDs with identical canonical payloads never produce additional delivery; conflicting payloads return HTTP 409.
- **Durability:** SQLite transactions serialize event enrollment and claims. The worker and dashboard use independent connections. Every attempt, duplicate and replay adds timeline evidence.
- **Recovery:** bounded exponential backoff, dead-letter exhaustion and controlled replay.
- **Observability:** state counts, delivery rate, actual arrival-volume chart, attempt counts, duplicate/rejection metrics, server-side searchable, sortable and paginated full-history event log, state shortcuts, split-pane payload and delivery history inspector, and a compact simulator bench.
- **Isolation:** loopback-only listener, host/origin validation, JSON-only mutations, no arbitrary destinations, no network dependencies.

### API

| Method | Path | Result |
| --- | --- | --- |
| GET | /health | Basic health |
| GET | /api/state | Paginated log, global counters and latest 100 chart points |
| GET | /api/events/:id | Event + full timeline |
| POST | /api/webhooks | Signed event, new 202 / duplicate 200 |
| POST | /api/demo | Generate a synthetic signed event (or duplicate existing one) |
| POST | /api/mode | Set healthy, flaky or offline |
| POST | /api/events/:id/replay | Retry dead-letter event |

The event log queries the entire database rather than only the latest 100 entries. Use `q` (literal case-insensitive ID/type substring), `state`, `sort` (created, type, status, attempts), `direction` (asc/desc), `page` and `size` (1–100) on `/api/state`. The UI displays 25 results per page; summary and arrival chart remain independent of log filters.

For a controlled external-client example, start with a **local test secret**; without one the process generates an ephemeral secret for the built-in simulator.

```sh
RELAY_SECRET=local-demo-only python3 relayforge.py
# PowerShell: $env:RELAY_SECRET = "local-demo-only"; py relayforge.py
```

In a separate terminal:

```sh
python3 send_example.py
```

Set the same `RELAY_SECRET` variable in that terminal before running. The example uses localhost only; an unset secret causes a clear error.

Use `--db path.sqlite3` to choose a fresh sandbox and `--port 8741` to change the local port. Stop with Ctrl+C. Do not use real customer data.

## Verification

```sh
python3 -m unittest discover -s tests -v
python3 -m py_compile relayforge.py send_example.py
node --check static/app.js  # optional, if Node.js installed
```

The tests include HMAC rejection and expiration, schema validation, duplicate delivery suppression, ID conflicts, retry timing, dead-letter/replay flow, persistent state, full-history search, stable page ordering, parameter validation, and real local HTTP routes with host/origin checks.

## Boundaries

This is an intentionally small engineering demonstration, not a production webhook broker. It is single-node, uses one worker and a deterministic destination simulator. HTTP endpoints are local-only, and the simulator's administrative controls are intended for the local operator. Real delivery would require a separate transactional outbox/claim protocol, destination idempotency, request timeouts, encrypted credential storage, operator authentication, retention, and monitoring. No external third-party API, production credentials, or proprietary client data is included. The screenshot is from generated local demo events.

## Development note

This original portfolio prototype was built with AI-assisted development and verified using local tests and synthetic fixtures. It is not a production or client system.
