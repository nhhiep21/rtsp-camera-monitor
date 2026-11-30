FROM python:3.13.18-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# ffmpeg: one decoder process per camera. procps: pgrep/pkill for the fault-injection tests.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg procps \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-dev.txt ./
# Dev requirements (pytest, ruff) are included so tests can run inside the stack.
RUN pip install -r requirements.txt -r requirements-dev.txt

COPY . .
RUN useradd --system --uid 10001 --no-create-home app
USER app

EXPOSE 8000
# Exactly one worker: the stream supervisor (one ffmpeg per camera) must not be duplicated.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1"]
