# The API, and the backup job, which is the same code plus the PostgreSQL tools.
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.13-slim-trixie AS packages
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app/backend
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.13-slim-trixie AS api
RUN useradd --uid 1000 app
ENV PATH=/app/backend/.venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app/backend
COPY --from=packages /app/backend/.venv .venv
COPY . .
USER app
CMD ["python", "-m", "app", "--host", "0.0.0.0"]

FROM api AS backup
USER root
# The tools must not be older than the database, so they come from PostgreSQL's own packages.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates postgresql-common rclone \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install --yes --no-install-recommends postgresql-client-19 \
    && rm -rf /var/lib/apt/lists/*
USER app
CMD ["python", "-m", "app.daily_backup"]
