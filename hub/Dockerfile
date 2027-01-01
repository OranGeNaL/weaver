# Build context: repository root (see docker-compose.yml).

# --- PWA ---------------------------------------------------------------------------------
FROM node:22.20.0-bookworm-slim AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json* ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# --- Admin panel ---------------------------------------------------------------------------
FROM node:22.20.0-bookworm-slim AS admin
WORKDIR /src/admin
COPY admin/package.json admin/package-lock.json* ./
RUN npm ci --no-audit --no-fund
COPY admin/ ./
RUN npm run build

# --- Deno (JS runtime yt-dlp needs for YouTube) --------------------------------------------
FROM denoland/deno:bin-2.9.8 AS deno

# --- Hub -------------------------------------------------------------------------------------
FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates tzdata curl gnupg age \
    && rm -rf /var/lib/apt/lists/*
# pg_dump/pg_restore must match the server (17): Debian bookworm ships 15, so take the client from PGDG
RUN install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
       https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] \
https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=deno /deno /usr/local/bin/deno
COPY --from=ghcr.io/astral-sh/uv:0.9.5 /uv /usr/local/bin/uv
WORKDIR /app
COPY hub/pyproject.toml hub/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY hub/ ./
RUN rm -rf /app/.venv /app/data && uv sync --frozen --no-dev
COPY --from=web /src/hub/app/static /app/app/static
COPY --from=admin /src/hub/app/admin_static /app/app/admin_static
RUN groupadd --gid 10001 weaver && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin weaver \
    && mkdir -p /app/data /data /data/cache /data/assistant /backups /music/staging \
    && chown -R 10001:10001 /app /data /backups /music
ENV FORWARDED_ALLOW_IPS=127.0.0.1
USER 10001:10001
EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
