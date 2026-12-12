# Project X — Technical Architecture

Project X is built on a modular event-driven backend handling OAuth2 session management and asynchronous payment gateway webhooks.

## Payment Webhook Worker Pool
Incoming payment webhooks are verified for HMAC-SHA256 signatures, deduplicated by an idempotency key in PostgreSQL, and dispatched to an asynchronous worker pool with exponential backoff. Under `SCRUM-5`, timeout thresholds in the upstream HTTP client caused worker starvation during burst tests.

## Caching Strategy
Read-mostly user profile lookups use a staging Redis read-through cache with a 15-minute TTL. Cache evictions observed in `SCRUM-7` fall back safely to PostgreSQL without data loss.
