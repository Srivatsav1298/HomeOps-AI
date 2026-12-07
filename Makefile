.PHONY: verify backend-test ai-eval frontend-build compose-config security-audit

backend-test:
	pytest -q

ai-eval:
	cd backend && python -m evals.run

frontend-build:
	cd frontend && npm ci && npm run build

compose-config:
	docker compose --env-file .env.example config >/dev/null

security-audit:
	pip-audit --disable-pip --no-deps -r backend/requirements.txt
	cd frontend && npm audit --omit=dev --audit-level=high

verify: backend-test ai-eval frontend-build compose-config security-audit
