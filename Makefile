AWS_ACCOUNT_ID  := 325460142433
AWS_REGION      := eu-west-1
ECR_WORKER      := $(AWS_ACCOUNT_ID).dkr.ecr.$(AWS_REGION).amazonaws.com/taskmanager/worker
LAMBDA_NAME     := taskmanager-sqs-worker
SQS_QUEUE_ARN   := arn:aws:sqs:$(AWS_REGION):$(AWS_ACCOUNT_ID):taskmanager-notifications.fifo

.PHONY: up down build logs shell migrate revision psql \
        lambda-ecr-login lambda-build lambda-push lambda-create-role \
        lambda-deploy lambda-trigger lambda-setup

up:
	docker compose up --build -d

down:
	docker compose down

build:
	docker compose build

logs:
	docker compose logs -f app

shell:
	docker compose exec app bash

# Create a new migration: make revision MSG="add something"
revision:
	docker compose exec app alembic revision --autogenerate -m "$(MSG)"

migrate:
	docker compose exec app alembic upgrade head

downgrade:
	docker compose exec app alembic downgrade -1

psql:
	docker compose exec db psql -U postgres -d taskmanager

# ── Lambda worker ─────────────────────────────────────────────────────────────

lambda-ecr-login:
	aws ecr get-login-password --region $(AWS_REGION) \
	  | docker login --username AWS --password-stdin \
	    $(AWS_ACCOUNT_ID).dkr.ecr.$(AWS_REGION).amazonaws.com

lambda-ecr-create:
	aws ecr create-repository --repository-name taskmanager/worker \
	  --region $(AWS_REGION) || true

lambda-build:
	docker build -f lambda/Dockerfile -t $(ECR_WORKER):latest .

lambda-push: lambda-ecr-login
	docker push $(ECR_WORKER):latest

# Create the IAM execution role (idempotent — fails silently if already exists)
lambda-create-role:
	aws iam create-role \
	  --role-name taskmanager-lambda-worker-role \
	  --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' 2>/dev/null || true
	aws iam attach-role-policy \
	  --role-name taskmanager-lambda-worker-role \
	  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaSQSQueueExecutionRole
	aws iam attach-role-policy \
	  --role-name taskmanager-lambda-worker-role \
	  --policy-arn arn:aws:iam::aws:policy/AmazonSESFullAccess

# Create the Lambda function
lambda-create:
	aws lambda create-function \
	  --function-name $(LAMBDA_NAME) \
	  --package-type Image \
	  --code ImageUri=$(ECR_WORKER):latest \
	  --role arn:aws:iam::$(AWS_ACCOUNT_ID):role/taskmanager-lambda-worker-role \
	  --region $(AWS_REGION) \
	  --timeout 30 \
	  --memory-size 256 \
	  --environment "Variables={SES_REGION=$(AWS_REGION),SQS_REGION=$(AWS_REGION)}"

# Update function code after a new image push
lambda-update:
	aws lambda update-function-code \
	  --function-name $(LAMBDA_NAME) \
	  --image-uri $(ECR_WORKER):latest \
	  --region $(AWS_REGION)

# Wire SQS queue as the event source
lambda-trigger:
	aws lambda create-event-source-mapping \
	  --function-name $(LAMBDA_NAME) \
	  --event-source-arn $(SQS_QUEUE_ARN) \
	  --batch-size 10 \
	  --function-response-types ReportBatchItemFailures \
	  --region $(AWS_REGION)

# Full first-time setup: build → push → role → create → trigger
lambda-setup: lambda-ecr-create lambda-build lambda-push lambda-create-role lambda-create lambda-trigger
