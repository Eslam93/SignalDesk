# syntax=docker/dockerfile:1.7

# ---- builder -------------------------------------------------------------
# Use the official uv image so we skip a pip-install step for uv itself.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/venv \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /src

# Install deps first (cacheable layer).
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Then copy the application code.
COPY app ./app


# ---- runtime -------------------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PATH="/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Non-root user so the container isn't running as root.
RUN groupadd --system --gid 1000 app \
 && useradd --system --uid 1000 --gid app --home /app --create-home app

WORKDIR /app

COPY --from=builder /venv /venv
COPY --from=builder --chown=app:app /src/app ./app

USER app

EXPOSE 8000

# Minimal healthcheck via stdlib urllib so we don't need curl in the image.
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status==200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
