# HTTP API

## Operational endpoints

| Endpoint | Purpose | Response |
| --- | --- | --- |
| `GET /health` | Liveness and dependency summary | status, database status, ML artifact status, version, timestamp |
| `GET /readiness` | Readiness check for deployment orchestration | same payload; HTTP 503 when database is unavailable |

Both endpoints intentionally avoid user data, database errors, and stack traces.

The existing application is primarily HTML/Jinja routes. Versioned JSON APIs for inventory, procurement, forecasting, and reporting will be introduced alongside current routes to preserve compatibility.
