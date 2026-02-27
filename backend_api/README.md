# Blogger Agent API (Phase 1)

This module adds a product-oriented backend layer to the existing LangGraph blog generator.

## Run

```bash
uvicorn backend_api.main:app --reload --port 8000
```

## Endpoints

- `GET /health`
- `POST /v1/jobs`
- `GET /v1/jobs/{job_id}`
- `GET /v1/jobs?limit=20`

## Example request

```json
{
  "topic": "Latest GenAI trends in healthcare",
  "target_language": "Assamese",
  "research_timeframe": "Last 30 Days"
}
```

The service persists jobs in `product_data/blogger_agent.db`.

