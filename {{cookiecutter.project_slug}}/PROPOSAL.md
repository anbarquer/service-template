{%- set name = cookiecutter.project_slug|replace('_', '-') -%}
# Production deployment proposal

How to run {{ cookiecutter.project_name }} in production, and what to add on top of what this
repository ships. The manifests in `kubernetes/` and the steps in `README.md` ("Deployment —
Kubernetes") are the starting point; this document covers what they deliberately leave to
each cluster and organisation. Items marked **(shipped)** already exist; the rest are
recommendations.

## How it should be configured and deployed

### Stateful services live outside the cluster

- **PostgreSQL as a managed service** (Amazon RDS or Aurora, Google Cloud SQL, Azure Database
  for PostgreSQL). Running it in the cluster means owning volumes, persistent volume claims,
  backups, failover and upgrades, and a cluster incident can then lose data. A managed
  instance gives point-in-time recovery, automated backups and failover.
{%- if cookiecutter.use_multi_tenant == 'yes' %}
  Every tenant's database lives on that server and must exist before its entry is added to
  `TENANTS`.
{%- endif %}
{%- if cookiecutter.use_taskiq == 'yes' %}
- **Redis as a managed service** (Amazon ElastiCache or MemoryDB, Google Memorystore, Azure
  Cache for Redis), version 7 or later. Use TLS (`rediss://` in `REDIS_URL`) and
  authentication. KEDA's scaler then needs `enableTLS: "true"` and `passwordFromEnv` in
  `kubernetes/<env>/worker/autoscaler.yml`. The broker instance must use the `noeviction`
  policy: an evicted stream entry is a lost task.
{%- endif %}

### One image, one Deployment per role **(shipped)**

The API{% if cookiecutter.use_taskiq == 'yes' %} and the worker run from the same image, as separate Deployments{% else %} runs as its own Deployment{% endif %} with their own
resources, replicas and autoscaling. One image means one build and one artifact to scan and
promote, and code that cannot drift between roles. Split it into several images only when
the roles' dependencies diverge enough to matter (a heavy library only the worker needs).
{%- if cookiecutter.use_taskiq == 'yes' %}
Workers serve no HTTP: they consume from the Redis stream, so no load-balancer rule ever
points at them.
{%- endif %}

### Scaling **(shipped)**

- **API**: a `HorizontalPodAutoscaler` on CPU. It needs metrics-server, and its
  `resources.requests` are what utilisation is measured against.
{%- if cookiecutter.use_taskiq == 'yes' %}
- **Worker**: a KEDA `ScaledObject` on the consumer group's lag (tasks queued and not yet
  delivered). It scales on the work actually waiting, which CPU does not reflect for I/O-bound
  tasks.
{%- endif %}
- **Tune both with load tests** before trusting the defaults: run
  [Locust](https://locust.io/) (or k6) against a staging environment with production-like
  data, then set requests, limits, replica bounds and thresholds from what you measure:
  latency percentiles, CPU and memory per pod{% if cookiecutter.use_taskiq == 'yes' %}, and queue lag{% endif %}.
- **Connections scale with replicas.** Each API{% if cookiecutter.use_taskiq == 'yes' %} and worker{% endif %} process holds its own pool:
  `{% if cookiecutter.use_multi_tenant == 'yes' %}tenants × {% endif %}(DB_POOL_SIZE + DB_MAX_OVERFLOW) × processes × max replicas` must stay
  below the server's `max_connections`. Cap `maxReplicas` accordingly, or put PgBouncer in
  front. With transaction pooling, disable asyncpg's prepared-statement cache.

### Exposure, TLS and identity

- **Ingress.** The Services are `ClusterIP`. Expose the API through an Ingress controller or
  the Gateway API, with TLS certificates from cert-manager or your cloud's load balancer.
{%- if cookiecutter.use_multi_tenant == 'yes' %}
  Route every tenant host to the API Service and keep the original `Host` header: the tenant is
  resolved from it, and an unknown host answers 421.
{%- endif %}
- **CORS and docs.** `environment/production` already sets `CORS_ALLOWED_ORIGINS=[]` and
  `EXPOSE_DOCS=false`. List only the browser origins you control, and keep the docs off in
  production: the OpenAPI document is in the repository for whoever needs it.
- **Authentication.** The service has none yet: the generator refuses operations that
  declare `security`, so no route looks protected while being public. When it is added,
  delegate identity to an OIDC provider (Keycloak, Amazon Cognito, Okta, Auth0). Validate the
  token's signature on the server, against the provider's JWKS (found through its
  `/.well-known/openid-configuration`), with the keys cached rather than fetched per request.
{%- if cookiecutter.use_multi_tenant == 'yes' %}
  A token must also belong to the tenant resolved from the `Host`.
{%- endif %}

### Configuration and secrets

- `kubernetes/<env>/secret.yml` holds empty placeholders only. In production, have secrets
  come from a manager: External Secrets Operator over AWS Secrets Manager, GCP Secret Manager
  or Vault, or Sealed Secrets. Nobody should apply a hand-filled file.
- The image ships its environment file, and `config.yml` overrides only what differs per
  cluster. Keep it that way: a setting added to `config.yml` silently wins over the file.

### Releases

- **Immutable tags.** Deploy a version tag (or the image digest) with
  `imagePullPolicy: IfNotPresent` **(shipped in prod)**: nodes reuse the cached image across
  rollouts, and a rollback runs exactly what ran before. Never deploy a moving tag (`latest`,
  `dev`) with `IfNotPresent`, since nodes would keep whichever version they pulled first.
- **Migrations run before the API serves.** The image's command applies them under an advisory
  lock **(shipped)**. During a rolling update, old pods keep running against the new schema, so
  every migration must be backwards compatible: expand first (add columns and tables, both
  versions work), deploy the code, and contract (drop or rename) in a later release. A
  long-running migration belongs in a Job run before the rollout, so it doesn't eat the
  startup probe's budget.
- **Disruptions.** Add a `PodDisruptionBudget` for the API (`minAvailable: 1`), so node drains
  and cluster upgrades never take every replica down at once.

## How do we know the app is healthy?

- **`/healthcheck/`** is a liveness check: it answers when the process can serve, without
  touching dependencies. The manifests use it for the startup and liveness probes
  **(shipped)**. Keep liveness this way: a liveness probe that fails when the database is down
  restarts every pod at once and turns a database incident into an outage.
- **`/readiness/`** answers 200 only when every external service the API needs is reachable:
  a trivial query against {% if cookiecutter.use_multi_tenant == 'yes' %}every tenant database{% else %}the database{% endif %}{% if cookiecutter.use_taskiq == 'yes' %} and a ping to Redis{% endif %}, each with a
  2-second timeout, and a 503 Problem Details otherwise. The `readinessProbe` uses it
  **(shipped)**, so a pod that cannot reach its dependencies stops receiving traffic without
  being restarted. A new required service adds its probe in `app/core/readiness.py`; optional
  ones (Sentry, a cache the code can work without) stay out, or their outage would take every
  pod out of rotation.
- **External checks.** Probe the public URL from outside the cluster too: your cloud's synthetic
  monitoring, the load balancer's target health checks, or Prometheus' blackbox exporter. A
  pod can be healthy while DNS, TLS or the ingress is broken.

## What alerts are useful in production?

- **Error tracking.**
{%- if cookiecutter.use_sentry == 'yes' %}
  Sentry is wired in **(shipped)**: set `SENTRY_DSN` in
  `kubernetes/prod/config.yml` and it reports unhandled exceptions and `ERROR` logs{% if cookiecutter.use_taskiq == 'yes' %}, failed
  tasks included{% endif %}, tagged with the environment and the release. Keep
  `SENTRY_TRACES_SAMPLE_RATE` low (0.1 or less): tracing every request costs quota and
  overhead without adding much.
{%- else %}
  Generate the project with `use_sentry=yes` (or add `sentry-sdk`) so unhandled exceptions
  and `ERROR` logs reach Sentry, tagged with the environment and the release.
{%- endif %}
  Prefer sentry.io, or a Sentry hosted outside the cluster, so an
  incident in the cluster cannot hide its own errors. Self-hosted Sentry is a multi-service
  stack that needs a large machine; take it on only for data-residency reasons. Route its
  alerts to Slack and create Jira issues from it, so unexpected errors have one place to
  triage.
- **Metrics and dashboards.** Install kube-prometheus-stack with Helm (Prometheus,
  Alertmanager, Grafana). It covers nodes, pods, restarts, HPA state and resource
  saturation out of the box. For application metrics, expose request rate, errors and latency
  from FastAPI (e.g. `prometheus-fastapi-instrumentator`){% if cookiecutter.use_taskiq == 'yes' %}, and task counts and durations with Taskiq's
  `PrometheusMiddleware`{% endif %}.
{%- if cookiecutter.use_taskiq == 'yes' %}
- **Task monitoring.** taskiq-admin runs in `dev` only. Running it in production would
  need authentication in front of it and persistent storage (its PostgreSQL driver,
  `TASKIQ_ADMIN_DB_URL`). Metrics and Sentry cover production; reach for the panel only to
  inspect individual tasks.
{%- endif %}
- **Logs.** The app logs JSON lines to stdout, ready for Loki (with Grafana) or your cloud's
  log service. Query them by field ({% if cookiecutter.use_multi_tenant == 'yes' %}tenant, {% endif %}level, logger) instead of grepping text.
- **What to page on.** Alert on symptoms users feel, not on every cause: 5xx rate and p95
  latency over threshold, the external check failing, pods crash-looping, the HPA pinned at
  `maxReplicas`{% if cookiecutter.use_taskiq == 'yes' %}, worker lag growing for more than a few minutes{% endif %}, and database CPU, storage
  or connections near their limits. Route them through Alertmanager to an on-call tool
  (PagerDuty, Opsgenie, Grafana OnCall) rather than a hand-built SMS or call integration.

## Known bottlenecks to watch out for

- **Database connections.** The first limit you hit when scaling out is usually connections,
  not CPU (see Scaling). Watch active connections against `max_connections`, and add
  PgBouncer before raising pools.
- **Database I/O and size.** Watch slow queries (`pg_stat_statements`), IOPS and storage
  growth. Scale vertically or with provisioned IOPS, move read-heavy queries to a read
  replica, and add the indexes the slow-query log asks for before buying hardware.
{%- if cookiecutter.use_multi_tenant == 'yes' %}
  One noisy tenant shares the server with all the others: when one outgrows it, move its
  database to a server of its own (only its `TENANTS` entry and `DB_HOST` change).
{%- endif %}
- **Node capacity.** When the HPA adds pods faster than the cluster autoscaler (or Karpenter)
  adds nodes, new pods wait in `Pending` while traffic is already high. Keep headroom: node
  sizes that fit several replicas, and requests that match measured usage so pods pack
  predictably.
{%- if cookiecutter.use_taskiq == 'yes' %}
- **Redis.** The broker's memory grows with the backlog and with stored results (results
  expire after an hour). Watch memory and stream length. If you add an application cache,
  give it its own Redis instance: a cache wants an eviction policy (`allkeys-lru`) the broker
  must never have, and invalidate cached entries when the data they mirror changes.
{%- else %}
- **Caching.** If you add a cache, use its own Redis instance with an eviction policy, and
  invalidate entries when the data they mirror changes.
{%- endif %}
