# Stage 1: Build Vue 3 frontend (skipped gracefully if frontend/ has no package.json yet)
FROM node:20-alpine AS frontend-builder
WORKDIR /build/frontend
COPY frontend/ /build/frontend/
RUN if [ -f package.json ]; then \
        npm ci && npm run build; \
    else \
        mkdir -p dist; \
    fi

# Stage 2: Lightweight multi-arch Python 3.11 runtime (linux/amd64, linux/arm64)
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MEDIAARKER_CONFIG_DIR=/app/config \
    MEDIAARKER_STATIC_DIR=/app/static \
    PUID=1000 \
    PGID=1000 \
    UMASK=022 \
    TZ=Asia/Shanghai

RUN apt-get update && apt-get install -y --no-install-recommends \
        gosu \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/pyproject.toml /app/backend/pyproject.toml
COPY backend/app /app/backend/app
RUN pip install --no-cache-dir /app/backend

COPY --from=frontend-builder /build/frontend/dist /app/static
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh && mkdir -p /app/config

EXPOSE 8787

ENTRYPOINT ["/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8787"]
