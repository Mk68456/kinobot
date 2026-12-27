# Bothost: one managed container, no Docker daemon or Compose inside it.
FROM ghcr.io/mk68456/kinotime-telegram-bot-api-base@sha256:a0ea03436cae358a9e0e7fe4df945232d2d3ad7362ea550db3c1e3762d774d85
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_PREFERENCE=only-system \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    KINOTIME_APP_ROOT=/opt/kinotime \
    DATA_DIR=/app/data \
    BOTHOST_LOCAL_API=0
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/kinotime
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY --chown=bot:bot . .
COPY --chown=bot:bot deploy/bothost_config.py /opt/kinotime/data/config.py
# Bothost can replace /app with a bind mount. Keep the supervisor outside it.
COPY deploy/bothost_supervisor.py /usr/local/bin/kinotime-bothost.py
RUN mkdir -p /app/data && chown bot:bot /app/data
ENTRYPOINT ["/opt/venv/bin/python", "/usr/local/bin/kinotime-bothost.py"]
CMD ["/opt/venv/bin/python", "/opt/kinotime/app.py"]
