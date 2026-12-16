FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY render_apprise_router ./render_apprise_router
RUN pip install . && useradd --system --uid 10001 app

COPY examples ./examples
USER app

ENV PORT=10000
EXPOSE 10000
# `serve` checks the config first and exits with a readable error if it is wrong.
CMD ["render-apprise-router", "serve"]
