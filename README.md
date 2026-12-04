# Cohort Insights API

A FastAPI service that accepts documents, summarizes them in a background worker, and derives keyword tags from the summary. MongoDB owns the document state and durable work queue. Redis caches reusable outputs and tracks each user's active job count.

![Cohort Insights API Swagger UI showing the health, document, and user endpoints](docs/swagger-ui.png)

## Run locally

### How do I start the API and its dependencies?

From the repository root, use Docker with Compose.

```sh
test -f .env || cp .env.example .env
docker compose --env-file .env -f docker/docker-compose.yaml up --build -d --wait
```

Compose starts the API, worker, MongoDB, and Redis. The API binds to localhost by default, and MongoDB persists data in a named volume. The sample configuration sets `MS_PREFIX=insights`, so Swagger lists business routes under `/insights/v1`. Open [Swagger UI](http://localhost:8000/docs) or check readiness at [the health endpoint](http://localhost:8000/health).

To run three worker replicas, add `--scale worker=3` to the Compose command. Each replica claims work from the same MongoDB queue.

### How do I run the API and worker directly?

Install `requirements.txt` in a Python 3.11+ virtual environment, make MongoDB and Redis reachable via the settings in `.env`, and run these commands in separate terminals from the repository root.

```sh
python .
python -m app.worker
```

## Run in sandbox or production

### Where does each profile load its configuration?

The API and worker read the dotenv file for the selected profile when started from the repository root.

| `APP_ENV` | Dotenv file | Template | Default MongoDB database |
| --- | --- | --- | --- |
| `local` (default) | `.env` | [.env.example](.env.example) | `cohort` |
| `sandbox` | `.env.sandbox` | [.env.sandbox.example](.env.sandbox.example) | `cohort_sandbox` |
| `prod` | `.env.prod` | [.env.prod.example](.env.prod.example) | `cohort` |

Copy the template to its corresponding dotenv file if the file does not already exist. Set `APP_ENV` in the process environment to select the profile. You can also put the selector in `.env`. The process environment takes precedence, and sandbox and production settings only read their own dotenv file. Deployment platforms can inject the settings directly without creating a dotenv file. Keep credential-bearing dotenv files out of Git and commit the `.example` templates for setup.

Set `MONGO_URI`, `REDIS_URL`, and `ALLOWED_HOSTS` for the selected deployment. Pass `ALLOWED_HOSTS` as a JSON array, for example `["api.example.com"]`. Both profiles enable HTTPS redirects by default. If a reverse proxy terminates TLS, configure Uvicorn to trust forwarded headers from that proxy. Set `PARTNER_API_KEY` if partner access is needed. Configure production user credentials and reference writers as described below.

Sandbox defaults to the `cohort_sandbox` database and keeps the simulated delays and failures. Production defaults to `cohort` and disables simulated delays and failures. Both profiles accept `MONGO_DB` and the other overrides listed in [.env.example](.env.example).

### How do I start both processes with the selected profile?

Start both processes with the same profile. For sandbox, run these commands in separate terminals. Substitute `prod` in both commands for production.

```sh
APP_ENV=sandbox uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
APP_ENV=sandbox python -m app.worker
```

The repository's Compose file is for local development and injects its own MongoDB and Redis connection settings.

## Authentication and Authorization

### How does the API identify a user and enforce document ownership?

The assignment requires document ownership checks and leaves the identity mechanism open. The local and sandbox profiles use `X-User-ID` to simulate the caller for evaluation. User IDs must be UUIDs and are normalized to lowercase, hyphenated strings. A missing or invalid identity header returns 400. An invalid UUID in the POST body or list path returns 422. POST returns 403 if the submitted `user_id` differs from the header. If an existing database contains non-UUID owners, assign each legacy owner a UUID and migrate the stored ownership before switching clients.

For GET and PATCH by document ID, MongoDB filters by both document ID and owner. PATCH also checks the content version in the atomic write. Listing requires the path user to match the header and queries only that user's documents. Foreign and missing documents return the same 404 response so callers cannot use these endpoints to discover someone else's documents.

### How does the partner look up a document?

The assignment leaves partner authentication unspecified. The design assumes a trusted partner with read access to all documents that have an external reference. The partner must supply `X-Partner-Key` using the server's `PARTNER_API_KEY` environment value. Missing or incorrect credentials return 403. An empty server setting disables partner access. A partner key grants access only through the reference lookup. `client_doc_ref` identifies a document in the URL, and `X-Partner-Key` carries the shared secret. Generate a secret for local testing, keep it out of source control, and share it only with the partner.

## API walkthrough

### How do I try all five business endpoints?

The following commands use the `/insights` prefix and the default port 8000. Set the prefix explicitly for this walkthrough and generate a local partner secret.

```sh
test -f .env || cp .env.example .env
export MS_PREFIX=insights
export PARTNER_API_KEY="$(openssl rand -hex 32)"
docker compose --env-file .env -f docker/docker-compose.yaml up --build -d --wait
```

In Swagger UI at [localhost:8000/docs](http://localhost:8000/docs), expand an operation and select **Try it out**. Use `8b36ec52-4848-4cf3-8cf0-623b020bc885` in the user header, the POST body, and the list path. Copy the POST response's `document_id` for GET and PATCH. Use `cms-101` and your configured key for the partner lookup. Health takes no credentials.

```sh
BASE=http://localhost:8000
API="$BASE/insights/v1"

curl "$BASE/health"

curl -i "$API/documents" \
  -H 'X-User-ID: 8b36ec52-4848-4cf3-8cf0-623b020bc885' -H 'Content-Type: application/json' \
  -d '{"user_id":"8b36ec52-4848-4cf3-8cf0-623b020bc885","title":"Orchard notes","content":"Apples apples citrus fruit","client_doc_ref":"cms-101"}'

# Copy document_id from the POST response.
DOC_ID=replace-with-document-id
# Poll until the response is completed to see result.summary and result.tags.
curl "$API/documents/$DOC_ID" -H 'X-User-ID: 8b36ec52-4848-4cf3-8cf0-623b020bc885'

curl -i -X PATCH "$API/documents/$DOC_ID" \
  -H 'X-User-ID: 8b36ec52-4848-4cf3-8cf0-623b020bc885' -H 'X-Content-Version: 1' -H 'Content-Type: application/json' \
  -d '{"content":"Updated orchard notes"}'

curl "$API/users/8b36ec52-4848-4cf3-8cf0-623b020bc885/documents?page=1&page_size=20" -H 'X-User-ID: 8b36ec52-4848-4cf3-8cf0-623b020bc885'

curl "$API/documents/by-ref/cms-101" -H "X-Partner-Key: $PARTNER_API_KEY"
```

Try the ID GET with `X-User-ID: 0994c143-1007-4e0a-a0a2-0c73fceb3c73` for a 404, or repeat the partner lookup without `X-Partner-Key` for a 403. Use a fresh `client_doc_ref` when repeating POST, since references are globally unique.

## Project layout

### How is the service organized?

The application factory and ASGI entry point are in `app/main.py`. HTTP routes
are under `app/api/v1`, models under `app/schemas`, and document operations
under `app/db_controller`. Connection lifecycle and storage are under `app/db`.
Settings, authentication, logging, middleware, and error handlers are under
`app/core`. The worker runs separately and uses the processing functions in
`app/services`.

## API behavior

### Which URLs does the service expose?

The OpenAPI schema lists the versioned routes. Set `MS_PREFIX` to mount them
under a service-specific path, for example `/cohort/v1/documents`. Existing
unversioned URLs remain available. Swagger stays at `/docs`, the OpenAPI schema
at `/openapi.json`, and health at `/health`. With `MS_PREFIX=insights`, Swagger
lists the business routes under `/insights/v1`.

After changing `MS_PREFIX` in `.env`, restart a directly launched API. For
Compose, apply the updated environment by recreating the API container from
the repository root:

```sh
docker compose --env-file .env -f docker/docker-compose.yaml up -d --force-recreate api
```

### What does each endpoint return?

The table uses `/v1` paths. Prepend `MS_PREFIX` to those paths when configured.

Document API errors return `detail`, `http_status_code`, and
`service_error_code`. Clients can distinguish a duplicate reference
(`external_reference_unavailable`) from a stale content version
(`content_version_changed`) even though both return HTTP 409. Request
validation errors use `SERVICE01001`, and unexpected failures use `SERVICE01002`.

| Endpoint | Behavior |
| --- | --- |
| `POST /v1/documents` | 201 and a `Location` header. The body contains `document_id` and `status` (`queued`, or `completed` on a content cache hit). The submitted `user_id` must match the caller's identity. |
| `PATCH /v1/documents/{id}` | 202 with the same ID and an incremented version. Always runs both stages again. Optional `X-Content-Version` makes the write conditional. A version conflict returns 409. Without the header, overlapping writes that read the same version still conflict. |
| `GET /v1/documents/{id}` | 200 with current status, version and hash. Completed documents include a result. Terminal failures include the stage and error code. |
| `GET /v1/documents/by-ref/{ref}` | 200 for a matching reference with valid partner credentials, or 404 for an unknown reference. The ref is case-sensitive and remains bound to the original ID through PATCH. |
| `GET /v1/users/{user_id}/documents` | 200 with `items`, `page`, `page_size` and `has_more`. Defaults to page 1 and 20 items, up to 100 per page. Optional `status` filter. |
| `GET /health` | Pings both stores and returns 200 when both respond or 503 with dependency status. Document operations can still run during a Redis outage. |

GET by ID, GET by external reference, and each item in the user list expose `summary` and `tags` inside the versioned `result` object. A document without a completed result for its current version has `result: null`. For example, a completed response contains this result:

```json
{
  "version": 1,
  "content_hash": "6e3cc54a25240a990c34c5801ca43e2009de8d9bb366e6d6d385aba1752c774f",
  "summary": "Apples apples citrus fruit",
  "tags": ["apples", "citrus", "fruit"]
}
```

### How are duplicate submissions and references handled?

For retry-safe creation, send an optional `Idempotency-Key` header on POST. Replaying the same validated request with the same key under the same caller returns 201, the original document ID and Location, and the document's current status. It creates no extra document or active slot, even if the document has since been edited. Reusing the key for a different submission returns 409 with `idempotency_conflict`. Keys are tied to the original document for its lifetime. Treat each logical submission as a separate key.

New submissions that repeat a ref return 409 regardless of content or arrival order. The first successful insert wins, and a replay never modifies it. A partner can resolve the accepted ID by ref. The owner can then use a version-conditional PATCH for an explicit edit. The unique partial `external_ref` index is on `client_doc_ref`. The partner lookup uses an equality query and explicitly hints this index. Documents without a reference omit the field.

## Per-user concurrency and caching

### How is the three-document limit enforced?

The active states are `queued`, `processing`, and `enriching`. Each holds the same slot across both stages and retries. The partial unique `user_active_slot` index on `(user_id, active_slot)` permits three slots per owner. Inserting queued work or reactivating a terminal document acquires one atomically. An active PATCH reuses its slot. Terminal writes release it. Contention for all three slots returns 429 with `Retry-After`. A completed cache hit consumes no slot. Redis stores a short-lived snapshot of the occupied-slot count after acquisitions and releases. When Redis reports three, the API consults the MongoDB slot index to avoid probing occupied slots. Stale or unavailable Redis data can add work, and the unique index still enforces the cap.

### When does a submission use a cached result?

POST checks Redis using `cohort:result:v1:<database>:<user_id>:<content_hash>`. The hash covers the exact UTF-8 content, so changing the title leaves the key unchanged and changing the content produces another key. A Redis miss or outage falls back to MongoDB's `content_results` collection. The Redis result expires after one hour by default. The separate active-count snapshot expires after 60 seconds.

A hit creates a fresh completed document and uses no active slot. A miss queues work if the user has capacity. Identical requests can both queue before either produces a result unless they share an `Idempotency-Key`. PATCH always reruns both stages for the new version.

## Schema & Staleness Design

### What does MongoDB store?

| Collection | Record and fields |
| --- | --- |
| `documents` | One record per document. Stores the ObjectId, owner UUID string, title, content, optional external reference, timestamps, version, hash, and status. Active jobs also carry queue fields such as `active_slot`, `available_at`, and a lease token while claimed. |
| `documents` derived state | `stage_one` holds the summary checkpoint. `result` holds the published summary and tags with their version and hash. `failure` records the terminal stage and error code when present. |
| `content_results` | A reusable summary and tags pair keyed by database, owner, content hash, and pipeline revision. |

### What happens when a document is edited while a worker is running?

Each document has a monotonically increasing `content_version` and the SHA-256 `content_hash` of the exact UTF-8 bytes. PATCH changes the content, hash, version, and queue state in one MongoDB write. That write removes the published result, summary checkpoint, failure, and worker lease. A read after the PATCH commit sees the new version with a null result until enrichment succeeds. A read that overlaps the write can see the earlier consistent snapshot. Document responses carry `Cache-Control: no-store`.

Processing writes a checkpoint with the summary, version, and hash. Enrichment verifies that checkpoint against its claimed document and derives tags from that summary. The enrichment commit writes the summary and tags together in one `result` object marked with their shared version and hash. Both stages commit only when the document ID, claimed version, stage, and lease token still match. A newer PATCH or replacement claim invalidates the old predicate, including when a PATCH resubmits identical content. All read paths also require `completed` and matching version and hash before exposing the result. No code path publishes one output field independently, so a mixed-version pair cannot appear in a response.

### Why can a cache hit still be safe after an edit?

A cache entry holds the complete pair and is keyed by owner, hash, and pipeline revision. On Redis miss or outage, the API looks up a durable copy by the same key in MongoDB's `content_results` collection. A fresh document copies the pair into its own version-1 result. A worker can persist a reusable pair for a hash even if an intervening PATCH superseded its lease. Publication to that document still requires a matching version and token. A client that kept an older response can compare its result version and hash to the latest document metadata.

## Processing and operations

### How do the two stages run and recover from failures?

The normal lifecycle is `queued → processing → enriching → completed`. Each stage can also end in `failed` after exhausting its attempts. The API writes queue state into the document, then returns while a separate Python worker processes it. Each worker process runs four `asyncio` polling loops by default.

Workers atomically claim the earliest due document using the partial `claimable` index on `(available_at, _id)`. A claim stamps a random lease token and moves `available_at` to lease expiry. Another worker can resume the same stage after expiry. Stage writes are fenced by the token, so duplicate attempts after expiry cannot overwrite the replacement claim. Submitting a durable queued document and making it discoverable are the same write. A heartbeat renews a still-valid lease every third of its configured duration using the current claim token. When renewals stop, another worker can reclaim the stage after expiry. A worker can publish only while its claim is current and unexpired.

Each idle loop doubles its polling interval up to 60 seconds and resets to the configured starting interval when it finds work. A new document can wait up to about a minute for pickup when all loops are sleeping at the cap.

Processing waits 10–20 seconds and takes the first 40 words as a mock summary. Enrichment waits 5–15 seconds and derives up to five frequent keywords from that summary. These are simulated delays at the default speed. Each attempt has an independent 10% simulated failure chance. Failed attempts retry with exponential delays and keep their slot. Enrichment retries use the stored summary. With three attempts by default, a third failed attempt ends the pipeline and records its stage.

### What can I observe in production, and what would I improve next?

Application logs are JSON lines with a UTC timestamp, level, logger, and event. HTTP access events include the method, route template, status code, and duration in milliseconds. Document submissions and edits record the document ID, version, and status. Worker events add the stage and attempt. Claim logs include `pickup_lag_ms` from the previous eligible time, and `stage_lease_expired` identifies a reclaimed lease. `result_cache_mongodb_hit` counts durable cache hits after Redis fallback. Worker failures include context, and committed failures include a failure code and the scheduled time when a retry is due. Dependency failure events include the exception type. Start Uvicorn with `--no-access-log` when invoking it directly to use the application's access events.

The two listing indexes support the newest-first sort with and without a status filter. The document index `(user_id, content_hash, status)` supports operational hash/status queries. The durable result collection uses its default unique `_id` index for cache lookups.

With more time, I would aggregate pickup lag and lease expiry events into dashboards, alert on Redis fallback rates, set retention for durable results, and use a production replica set with explicit write concerns and backups. The default lease exceeds the simulated stage durations. For real workloads, I would measure clock skew and ensure CPU-heavy tasks leave the worker event loop free to renew leases.

## At 100×

### What happens to `user_id`-based indexes if a single user has 500,000 documents?

A user with 500K documents occupies a large contiguous range in each user-prefixed index. An indexed lookup of their newest 20 documents still seeks to the first matching key and walks a short range. The status index does the same when a status is supplied. The issue is aggregate activity. Heavy writes and stage transitions put pressure on the same index ranges because status changes also update index keys. Large tenant scans compete for the working set, and deep offsets advance through many entries even when the final page is small. By-ID lookups still use the document ID index and validate ownership.

### What sharding or partition key would be used for horizontal scaling, and why?

I would start with a partition directory that gives ordinary tenants one bucket and assigns a bounded number of write buckets to heavy tenants. A MongoDB shard key such as `(user_id, bucket)` can distribute a heavy tenant if its buckets are placed across shards. Derive the bucket from the document ID for newly allocated bucket layouts and encode its routing metadata in new public IDs or keep a routing directory for existing IDs. A pure hashed user ID would distribute users, but a heavy user's documents would still share one hash value. Perform tenant listings across the known buckets with a bounded merge. Move globally unique refs into a crosswalk collection partitioned by ref and store the owner and routing location there. Use a transaction for crosswalk creation plus document creation or explicitly reconcile reservations after crashes. Partition queue claims by bucket to avoid scatter-gather polling.

### Does the Redis rate-limiter counter design still work at 100× submit QPS, and what would need to change?

The Redis count is advisory today. At 100×, the cost of recounting MongoDB slots and writing a snapshot after slot acquisition or release becomes significant, even though each count examines at most three slots. Redis Cluster can spread count keys across tenants. One hot user still lands on one key, and a burst of rejected submissions can reach that primary. I would coalesce snapshot refreshes per tenant, measure cache lag and rejections, and use durable, idempotent slot reservations in a separate admission collection partitioned by user. Moving admission out of the documents collection requires coordinating reservation and enqueue, with a transaction or an outbox and reservation recovery.

### Does skip/limit pagination still work at that scale, and what alternative should be used?

Skip/limit does more work as the offset grows and concurrent inserts can shift page boundaries. Use an opaque cursor carrying the last `(created_at, _id)` pair and the filter context. Seek strictly below that pair in each relevant index and merge bucket results in descending order. Status changes can still move documents into or out of a filtered traversal. Export workloads that need consistent membership should use a defined snapshot.

## Tests

### How do I verify the implementation?

With Docker, run the full suite against real MongoDB and Redis.

```sh
MS_PREFIX= docker compose -f docker/docker-compose.yaml --profile test run --build --rm tests
```

The integration fixtures use `/v1` paths, so the command sets an empty prefix for the test environment. Each integration test uses its own MongoDB database and exercises the API through `httpx.AsyncClient`. The suite covers concurrent submissions, duplicate references, per-user limits, cache reuse, PATCH during both stages, lease recovery, and Redis degradation.

For the unit suite, install `requirements-dev.txt` and run `python -m pytest`. To enable integration tests outside Compose, set `RUN_INTEGRATION=1`, set `MONGO_URI` and `REDIS_URL` to reachable test services, and run pytest with `MS_PREFIX=`.
