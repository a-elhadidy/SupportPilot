# Using the store-tools MCP server from other MCP clients

`backend/mcp_server/server.py` is a standalone MCP server (Python MCP SDK 2.x, `MCPServer`).
SupportPilot's API calls it over Streamable HTTP when `TOOLS_TRANSPORT=mcp`, but any MCP client
can use it.

## Claude Desktop (stdio)

Add to `claude_desktop_config.json` (Settings → Developer → Edit config), adjusting paths:

```json
{
  "mcpServers": {
    "nile-gear-store-tools": {
      "command": "A:/Folder/Projects/EcommerceAgent/backend/.venv/Scripts/python.exe",
      "args": ["-m", "mcp_server.server", "--stdio"],
      "cwd": "A:/Folder/Projects/EcommerceAgent/backend",
      "env": { "DATABASE_URL": "sqlite:///A:/Folder/Projects/EcommerceAgent/backend/storage/supportpilot.db" }
    }
  }
}
```

Run `python -m app.seed` once first so the database exists. Then ask Claude things like
"Using the store tools, what's the status of order 1042 for customer 1?"

## Cursor / other clients (Streamable HTTP)

```bash
cd backend
python -m mcp_server.server --port 8765          # http://127.0.0.1:8765/mcp
```

Point the client at `http://127.0.0.1:8765/mcp`. Set `MCP_ALLOWED_HOSTS` if it connects through
another host name (DNS-rebinding protection rejects unknown `Host` headers).

## Security note

Every order tool takes `customer_id` and refuses orders that belong to someone else, and write
tools only create **pending** actions. Inside SupportPilot the backend injects `customer_id` from
the logged-in session, so the LLM never chooses it. A desktop MCP client, however, can pass any
`customer_id`: treat this server as a trusted internal/admin tool and never expose it publicly
without authentication in front of it.
