FROM ghcr.io/astral-sh/uv:0.13.9 AS uv
FROM python:3.13-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

FROM python:3.13-slim-trixie
LABEL org.opencontainers.image.source="https://github.com/ArcGabito/bank-bot" \
      org.opencontainers.image.licenses="MIT"
RUN python -m pip uninstall -y pip && rm -rf /usr/local/lib/python*/ensurepip \
 && apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
 && curl -fsSL https://packages.microsoft.com/config/debian/13/packages-microsoft-prod.deb -o /tmp/mprod.deb \
 && dpkg -i /tmp/mprod.deb && rm /tmp/mprod.deb && apt-get update \
 && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 unixodbc libgssapi-krb5-2 tzdata \
 && apt-get purge -y curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    TZ=America/Lima BANKBOT_DATA_DIR=/data/app BANKBOT_INBOX_DIR=/data/inbox \
    BANKBOT_EXPORT_DIR=/data/exports BANKBOT_SERVE_HOST=0.0.0.0 BANKBOT_SERVE_PORT=8000 \
    BANKBOT_LOG_FORMAT=json BANKBOT_LOG_LEVEL=info
RUN mkdir -p /data/app /data/inbox/partidas /data/exports && chown -R 10001:10001 /data
COPY --from=build /opt/venv /opt/venv
USER 10001:10001
WORKDIR /data
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=4)"]
ENTRYPOINT ["bankbot"]
CMD ["serve"]
