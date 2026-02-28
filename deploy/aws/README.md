# AWS Deployment Runbook (Blogger Agent)

This runbook deploys:
- Backend API: **ECS Fargate + ECR + ALB**
- Frontend: **AWS Amplify** (recommended for Next.js)

## 1) Prerequisites

- AWS account + CLI configured (`aws configure`)
- Docker installed
- Node 20+ installed

## 2) Build and push backend image

```bash
cd /Users/sandhyabantiduttaborah/Desktop/blogger_translator/blog-writing-agent

aws ecr create-repository --repository-name blogger-agent-backend --region <REGION>
aws ecr get-login-password --region <REGION> | docker login --username AWS --password-stdin <ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com

docker build -f Dockerfile.backend -t blogger-agent-backend:latest .
docker tag blogger-agent-backend:latest <ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/blogger-agent-backend:latest
docker push <ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com/blogger-agent-backend:latest
```

## 3) Store secrets in SSM Parameter Store

```bash
aws ssm put-parameter --name /blogger-agent/OPENAI_API_KEY --type SecureString --value "sk-..." --overwrite --region <REGION>
aws ssm put-parameter --name /blogger-agent/TAVILY_API_KEY --type SecureString --value "tvly-..." --overwrite --region <REGION>
aws ssm put-parameter --name /blogger-agent/GOOGLE_API_KEY --type SecureString --value "AIza..." --overwrite --region <REGION>
```

## 4) Deploy ECS backend

1. Create ECS cluster, ALB, target group, and service (Fargate).
2. Create EFS file system for `/data` persistence.
3. Update placeholders in `deploy/aws/ecs-task-backend.json`.
4. Register task definition:

```bash
aws ecs register-task-definition --cli-input-json file://deploy/aws/ecs-task-backend.json --region <REGION>
```

5. Point ECS service to this task definition and expose port `8000` through ALB.

## 5) Deploy frontend in Amplify

1. Connect the Git repo in Amplify.
2. Set environment variable in Amplify:
   - `NEXT_PUBLIC_API_BASE_URL=https://<BACKEND_ALB_DOMAIN>`
3. Build settings:
   - Use the checked-in `/Users/sandhyabantiduttaborah/Desktop/blogger_translator/blog-writing-agent/amplify.yml`.
   - App root: `product_frontend` (already configured in `amplify.yml`).

## 6) CORS and runtime environment

Set backend env:
- `BLOGGER_AGENT_CORS_ORIGINS=https://<AMPLIFY_DOMAIN>`
- `ENABLE_IMAGE_GENERATION=true` (or `false` if Google image quota is limited)
- `BLOGGER_AGENT_DB_PATH=/data/blogger_agent.db`

## 7) Production checks

- `GET https://<BACKEND_ALB_DOMAIN>/health` returns `{"ok":true}`
- Create job in frontend and verify:
  - `queued -> running -> completed`
  - output appears in both language tabs

## 8) Recommended next hardening

- Move from SQLite to RDS Postgres.
- Replace in-process queue with SQS + dedicated worker service.
- Add auth (Cognito) and tenant/project model.
- Add CloudWatch alarms for error rate and p95 latency.
