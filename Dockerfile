# skydive-open worker: one container = one Xvfb + one Chromium + one task worker.
# The scheduler runs outside (it spawns workers); here we only bundle the worker runtime.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium xvfb ca-certificates fonts-noto-cjk fonts-dejavu \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-worker.txt .
RUN pip install --no-cache-dir -r requirements-worker.txt
COPY src src
COPY scripts scripts
ENV PYTHONPATH=/app/src
ENV PYTHONUNBUFFERED=1

ENTRYPOINT ["python3", "scripts/worker_runner.py"]
