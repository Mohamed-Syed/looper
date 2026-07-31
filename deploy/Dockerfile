# App container — the orchestrator daemon (provider-agnostic; no vendor SDK).
FROM python:3.12-slim

# Optional static security scanners for the security gate (still free/OSS).
RUN pip install --no-cache-dir semgrep bandit

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY loopeng/ loopeng/
COPY cli.py .

ENV LOOP_HOME=/data \
    LOOP_CONFIG_DIR=/app/config
VOLUME ["/data"]

CMD ["python", "cli.py", "run"]
