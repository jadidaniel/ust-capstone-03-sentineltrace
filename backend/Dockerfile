# SentinelTrace backend image: the API and the queue worker run from this one image (ADR-004).
# Build from the backend/ folder:  docker build -t sentineltrace-backend:prod backend
# Runs as a non-root user. Nothing is downloaded at run time.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --gid 10001 sentinel \
 && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin sentinel

WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
COPY data ./data
RUN pip install .

USER 10001:10001
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
