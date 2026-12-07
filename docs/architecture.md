# HomeOps AI architecture

## Request lifecycle

1. A resident or operator submits a request scoped to an organization.
2. A property manager or maintenance coordinator starts triage.
3. The AI gateway classifies category/priority and the retrieval gateway supplies policy context.
4. The request moves to `awaiting_approval`; no external action is taken automatically.
5. An authorized operator approves or rejects the recommendation.
6. Approval executes the idempotent maintenance tool through the agent registry, creates a maintenance task, and records immutable approval and tool-execution audit events.

Provider tool calls follow the same boundary: provider-specific function-call payloads are normalized into `AIToolCall` objects, then dispatched through `ToolRegistry` only after approval. Tool results are idempotent for a request, preventing duplicate maintenance tasks on retries.

## Identity and tenant boundaries

Production requests use `Authorization: Bearer <token>`. The token must contain `sub`, `org_id`, `role`, and `exp`; when `OIDC_JWKS_URL` is configured, signatures are verified against that JWKS and optional `OIDC_ISSUER`/`OIDC_AUDIENCE` claims are enforced. Development-only identity headers exist for local demos. Every repository query carries `organization_id`, and residents additionally require request ownership or explicit property membership.

## Runtime configuration

- `AI_PROVIDER=mock` uses deterministic triage for local development.
- `AI_PROVIDER=openai|anthropic|gemini` enables the provider-specific official REST adapter and requires the matching environment secret.
- `QDRANT_ENABLED=true` enables embedding/upsert on document ingestion and semantic retrieval during triage.
- `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` enable best-effort generation ingestion; telemetry failures never fail business requests.
- Triage emits separate best-effort retrieval and model-generation spans with organization/request metadata; semantic retrieval failures are recorded as fallbacks and do not fail the request.
- `DATABASE_URL` selects the PostgreSQL repository; without it, the deterministic in-memory adapter is used.

## Production hardening roadmap

- Add refresh-token/session lifecycle and organization administration above the verified OIDC boundary.
- Expand SQL transaction boundaries and add migration locking/version compatibility for rolling deployments.
- Add Qdrant ingestion pipelines for leases, policies, and work-order history with tenant filters.
- Add bounded retry/backoff policies and provider circuit breakers around model calls.
- Expand Langfuse spans around retrieval, model calls, and tool execution.
- Add Azure Container Apps or AKS Terraform modules, managed identity, Key Vault, and private networking.
- Kubernetes workloads run as non-root with the RuntimeDefault seccomp profile, dropped Linux capabilities, and read-only root filesystems where the runtime permits.
