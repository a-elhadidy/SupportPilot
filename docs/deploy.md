# Deploying SupportPilot

Secrets live in environment variables only (`OPENAI_API_KEY`, `JWT_SECRET`, `AUTH_SECRET`,
`DATABASE_URL`, `REDIS_URL`, optional `LANGFUSE_*`). Generate long random values for both secrets.

## Option A: AWS (ECS Fargate + RDS + ElastiCache)

1. **Database**: RDS PostgreSQL 16 with the `vector` extension available (RDS supports pgvector).
   The API runs `alembic upgrade head` on start, which runs `CREATE EXTENSION IF NOT EXISTS vector`.
2. **Redis**: ElastiCache (Redis 7), used for rate limits and the re-index queue.
3. **Images**: push `backend/` and `frontend/` images to ECR (the CI `docker` job builds both).
4. **ECS services** (Fargate, same VPC):
   - `api`: backend image, default command, port 8000, health check `/health`.
   - `mcp-server`: backend image, command `python -m mcp_server.server --host 0.0.0.0 --port 8765`,
     `MCP_ALLOWED_HOSTS=<service discovery name>:8765`. Internal only (no public load balancer).
   - `worker`: backend image, command `python -m app.worker`.
   - `web`: frontend image, port 3000, `API_URL=http://api.internal:8000`.
   Put an ALB in front of `web` only; the browser never talks to the API directly.
5. Secrets via AWS Secrets Manager → ECS task environment.

App Runner works too for `web` and `api` (VPC connector to RDS/ElastiCache); run the MCP
server and worker as ECS tasks.

## Option B: Vercel (web) + Railway or Render (api, db, redis)

1. Railway/Render: create Postgres (pgvector-enabled image or plugin) and Redis.
2. Deploy `backend/` as a Docker service (`api`), plus two more services from the same image
   with the `mcp-server` and `worker` commands above. Set `TOOLS_TRANSPORT=mcp` and
   `MCP_URL=http://<mcp-service-private-host>:8765/mcp` on the API.
3. Vercel: import `frontend/`, set `API_URL` to the API's URL and `AUTH_SECRET`.

## Demo accounts

The seed creates `alex@example.com` / `customer123`, `jordan@example.com` / `customer123` and
`admin@nilegear.example` / `admin123`. Change or remove them before exposing anything real; for a
public demo, keep them but reset the database on a schedule (`python -m app.seed --reset`).
