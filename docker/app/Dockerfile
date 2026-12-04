FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /service

FROM base AS builder

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY requirements.txt requirements-dev.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

FROM builder AS test-dependencies

RUN python -m pip install --no-cache-dir -r requirements-dev.txt

FROM base AS runtime-base

ENV PATH="/opt/venv/bin:$PATH"
RUN useradd --system --uid 10001 app
COPY app ./app

FROM runtime-base AS test

COPY --from=test-dependencies /opt/venv /opt/venv
COPY tests ./tests
COPY pyproject.toml .
USER app
CMD ["python", "-m", "pytest", "-p", "no:cacheprovider"]

FROM runtime-base AS runtime

COPY --from=builder /opt/venv /opt/venv
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
