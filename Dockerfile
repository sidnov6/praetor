# PRAETOR backend (FastAPI) — for a persistent host (Render / Railway / Fly / any VM).
# Vercel serverless is NOT suitable for this service (long live runs + SQLite state).
FROM python:3.11-slim

WORKDIR /app

# system deps kept minimal; all Python deps are wheels
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY sample_data/ ./sample_data/

# writable data dir for the SQLite lakehouse + caches (GeoNames, EDGAR, OFAC).
# /tmp is writable on every host incl. HF Spaces (non-root); Render overrides via env.
ENV PRAETOR_DATA_DIR=/tmp/praetor_data \
    PYTHONUNBUFFERED=1
RUN mkdir -p /tmp/praetor_data && chmod 777 /tmp/praetor_data

WORKDIR /app/backend
# HF Spaces serve on 7860 (app_port); Render/Railway inject $PORT.
EXPOSE 7860
CMD ["sh", "-c", "uvicorn praetor.api:app --host 0.0.0.0 --port ${PORT:-7860}"]
