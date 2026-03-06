# Blogger Agent Frontend

Polished Next.js product UI for the Blogger Agent API.

## 1) Install

```bash
cd /Users/sandhyabantiduttaborah/Desktop/blogger_translator/blog-writing-agent/product_frontend
npm install
```

## 2) Configure API base URL

Create `.env.local`:

```bash
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

## 3) Run

```bash
npm run dev
```

Open `http://localhost:3000`.

## Features

- Create blog generation jobs
- Monitor status (queued/running/completed/failed)
- Preview translated and English outputs
- Download markdown outputs
- Browse recent jobs

## Docker

From project root:

```bash
docker compose up --build
```
