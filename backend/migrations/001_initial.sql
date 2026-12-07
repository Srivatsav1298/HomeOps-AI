CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TABLE IF NOT EXISTS schema_migrations (
  version varchar(255) PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS resident_requests (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), organization_id uuid NOT NULL,
  property_id uuid NOT NULL, resident_id uuid NOT NULL, title varchar(200) NOT NULL,
  description text NOT NULL, status varchar(40) NOT NULL DEFAULT 'new',
  priority varchar(20) NOT NULL DEFAULT 'medium', category varchar(80) NOT NULL DEFAULT 'other',
  ai_summary text, ai_recommendation text, created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_resident_requests_org ON resident_requests (organization_id, created_at DESC);

CREATE TABLE IF NOT EXISTS audit_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), organization_id uuid NOT NULL,
  actor_id uuid NOT NULL, action varchar(120) NOT NULL, entity_id uuid NOT NULL,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_audit_events_org ON audit_events (organization_id, created_at DESC);

CREATE TABLE IF NOT EXISTS documents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), organization_id uuid NOT NULL,
  property_id uuid, title varchar(200) NOT NULL, content text NOT NULL,
  document_type varchar(50) NOT NULL DEFAULT 'policy', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_documents_org ON documents (organization_id, property_id);

CREATE TABLE IF NOT EXISTS maintenance_tasks (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), organization_id uuid NOT NULL,
  request_id uuid NOT NULL, assignee varchar(200), status varchar(40) NOT NULL DEFAULT 'open',
  outcome text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_tasks_org ON maintenance_tasks (organization_id, status);

CREATE TABLE IF NOT EXISTS properties (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), organization_id uuid NOT NULL,
  name varchar(120) NOT NULL, address varchar(300) NOT NULL, resident_ids jsonb NOT NULL DEFAULT '[]'::jsonb
);
CREATE INDEX IF NOT EXISTS ix_properties_org ON properties (organization_id);

CREATE TABLE IF NOT EXISTS users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), organization_id uuid NOT NULL,
  name varchar(120) NOT NULL, email varchar(200) NOT NULL, role varchar(40) NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_users_org ON users (organization_id);

CREATE TABLE IF NOT EXISTS ai_usage (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), organization_id uuid NOT NULL,
  request_id uuid NOT NULL, provider varchar(40) NOT NULL, model varchar(120),
  input_tokens integer NOT NULL DEFAULT 0, output_tokens integer NOT NULL DEFAULT 0,
  estimated_cost_usd numeric(12,6) NOT NULL DEFAULT 0, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_ai_usage_org ON ai_usage (organization_id, created_at DESC);

CREATE TABLE IF NOT EXISTS request_messages (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), organization_id uuid NOT NULL,
  request_id uuid NOT NULL, author_id uuid NOT NULL, author_role varchar(40) NOT NULL,
  body text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_messages_request ON request_messages (organization_id, request_id, created_at);

CREATE TABLE IF NOT EXISTS organizations (
  id uuid PRIMARY KEY, name varchar(160) NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
