FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 REQUIRE_POSTGRES=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY twiggy ./twiggy
COPY migrations ./migrations
COPY web ./web
RUN .venv/bin/python -m twiggy.catalog
USER 10001
EXPOSE 8000
CMD ["sh", "-c", "exec .venv/bin/uvicorn twiggy.app:create_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
