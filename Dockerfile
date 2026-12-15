# skydive-open remote worker: one container = one worker loop (a private Xvfb + Chromium per task).
# It claims tasks from the coordinator over HTTP(S); see README "Docker".
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium xvfb ca-certificates fonts-noto-cjk fonts-dejavu \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix

WORKDIR /app
COPY requirements-worker.txt .
RUN pip install --no-cache-dir -r requirements-worker.txt
COPY src src
COPY scripts scripts

# Chromium will not start as root with its sandbox on: run as an ordinary user.
# /app/.profiles holds the browser profiles (logins): mount a volume there to keep them.
RUN useradd --create-home --uid 1000 sky \
 && mkdir -p /app/.profiles /app/.screenshots /app/.state \
 && chown sky /app/.profiles /app/.screenshots /app/.state
USER sky
ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1

ENTRYPOINT ["python3", "scripts/remote_worker.py"]
