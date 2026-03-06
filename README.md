# Blogger Agent Studio

Async multilingual blog-generation product with:
- LangGraph-based research + writing pipeline
- Dynamic translation (Assamese provider switching supported)
- Image planning/generation with markdown rendering
- FastAPI backend + Next.js frontend + Docker local deployment

## Architecture (One-Slide)

```mermaid
flowchart LR
    U["Users"] --> FE["Frontend UI<br/>(Next.js)"]
    FE --> API["Backend API + Worker<br/>(FastAPI)"]
    API --> LG["LangGraph Pipeline"]
    LG --> RS["Research<br/>(Tavily)"]
    LG --> TR["Translation<br/>(OpenAI / Anthropic for Assamese)"]
    LG --> IM["Image Generation<br/>(Gemini)"]
    API --> DB["SQLite Job Store"]
    API --> FS["Image/File Storage"]

    subgraph Deploy["Deployment"]
      AMP["AWS Amplify<br/>(Frontend)"]
      ECS["ECS Fargate + ALB<br/>(Backend)"]
      EFS["EFS<br/>(Persistent Data)"]
    end

    AMP --> ECS
    ECS --> EFS
```

## Local Run

```bash
docker compose up --build
```

- Frontend: `http://localhost:3000`
- Backend health: `http://localhost:8000/health`

## Key Environment Variables

- `OPENAI_API_KEY`
- `ANTHROPIC_API_KEY`
- `ASSAMESE_TRANSLATION_PROVIDER=anthropic|openai`
- `ANTHROPIC_TRANSLATION_MODEL`
- `TAVILY_API_KEY`
- `GOOGLE_API_KEY`
- `TRANSLATION_MODEL`
- `ENABLE_IMAGE_GENERATION=true|false`

