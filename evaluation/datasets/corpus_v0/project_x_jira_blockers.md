# Project X — Jira SCRUM Sprint Blockers

- **Source:** Jira Project `SCRUM`
- **Snapshot Date:** `2026-11-20`

## SCRUM-5: Project X: Payment Gateway Webhook Timeout
- **Priority:** High
- **Status:** In Progress
- **Classification:** Active blocker (P0 launch blocker)
- **Details:** Staging payment webhook callbacks intermittently time out after 30 seconds when sandbox traffic spikes. Retry queue depth grows during burst settlement tests, blocking production go-live until connection pooling and idempotent retry handling are deployed.

## SCRUM-6: Project X: OAuth2 Token Refresh Loop
- **Priority:** High
- **Status:** Done
- **Classification:** Resolved blocker
- **Details:** Concurrent browser tabs previously triggered an infinite OAuth2 token refresh loop in staging. The mutex lock and single-flight refresh patch has been merged and verified; `SCRUM-6` is closed as Done.

## SCRUM-7: Project X: Staging Redis Cache Eviction Spike
- **Priority:** Medium
- **Status:** To Do
- **Classification:** Non-blocking noise
- **Details:** Staging Redis cache eviction rate rises during synthetic load tests due to conservative maxmemory settings. Engineering confirmed this is a staging-only tuning task and is non-blocking for the December 18 launch.
