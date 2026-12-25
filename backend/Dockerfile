# Multi-stage build: compile wheels/extensions in builder so gcc stays out of runtime image
FROM python:3.11-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements/ requirements/
COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements/api.txt


# Slim runtime image without gcc
FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Create package structure for correct imports (backend.app...)
RUN mkdir -p backend/app

# Copy application code into the package structure
COPY app/ backend/app/

# Copy Alembic configuration and migrations
COPY alembic.ini .
COPY alembic/ alembic/

# Set PYTHONPATH so python can find both 'backend.app' and 'app' packages and disable stdout buffering
ENV PYTHONPATH=/app/backend:/app
ENV PYTHONUNBUFFERED=1
ENV MALLOC_ARENA_MAX=2

# Expose port
EXPOSE 8000

# Create entrypoint script that runs migrations then starts server
RUN echo '#!/bin/sh\n\
set -e\n\
echo "Running database migrations..."\n\
alembic upgrade head\n\
echo "Database migrations completed successfully."\n\
echo "Starting uvicorn server..."\n\
exec uvicorn backend.app.main:app --host 0.0.0.0 --port 8000\n\
' > /app/entrypoint.sh && chmod +x /app/entrypoint.sh

# Run entrypoint script
CMD ["/app/entrypoint.sh"]
