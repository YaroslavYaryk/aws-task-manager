# Lambda-compatible image using AWS's official Python 3.12 base.
# Build context must be the project root (docker_aws/):
#   docker build -f lambda/Dockerfile .
FROM public.ecr.aws/lambda/python:3.12

# Install only what the worker needs (no FastAPI, no DB drivers)
COPY lambda/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy only the app modules needed by the handler
COPY app/__init__.py                 ${LAMBDA_TASK_ROOT}/app/__init__.py
COPY app/core/__init__.py            ${LAMBDA_TASK_ROOT}/app/core/__init__.py
COPY app/core/config.py              ${LAMBDA_TASK_ROOT}/app/core/config.py
COPY app/services/__init__.py        ${LAMBDA_TASK_ROOT}/app/services/__init__.py
COPY app/services/ses.py             ${LAMBDA_TASK_ROOT}/app/services/ses.py

# Copy the handler itself
COPY lambda/handler.py ${LAMBDA_TASK_ROOT}/handler.py

# Lambda calls handler.handler
CMD ["handler.handler"]
