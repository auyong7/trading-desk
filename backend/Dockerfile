FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
WORKDIR /app
# The project runs from the source tree (never pip-installed). uvicorn keeps
# the cwd on sys.path but the celery CLI removes it after loading the app
# module, so task-time imports of ingest/analysis/backtest/... need this.
ENV PYTHONPATH=/app
# Platform-wide timezone (market-hours logic + daily worker/beat log rotation
# both key off this — see README's Timezone section). System tzdata is
# needed for stdlib time.localtime() (log rotation); requirements.txt's
# tzdata package covers zoneinfo.ZoneInfo() independently of it.
ENV TZ=America/New_York
# Both compose files mount the log volume here.
ENV LOG_DIR=/app/logs
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY . .
RUN mkdir -p logs && useradd -m appuser && chown -R appuser:appuser /app
USER appuser
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
