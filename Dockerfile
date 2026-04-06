# CIDB: Python tools + PostgreSQL client for migrations
FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY sql ./sql
COPY tools ./tools
COPY Data ./Data
COPY docker ./docker

ENV PYTHONUNBUFFERED=1
ENV DB_HOST=db

# Python entrypoint avoids Windows CRLF breaking /bin/sh scripts
ENTRYPOINT ["python", "/app/tools/docker_entrypoint.py"]
CMD []
