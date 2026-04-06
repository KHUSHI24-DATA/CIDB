# Build from repo root: docker build -f rag/Dockerfile .
FROM node:20-alpine AS web
WORKDIR /web
COPY rag/web/package.json ./
RUN npm install
COPY rag/web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
COPY rag/backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY rag/backend /app/backend
COPY --from=web /web/dist /app/static
ENV STATIC_DIR=/app/static
WORKDIR /app/backend
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
