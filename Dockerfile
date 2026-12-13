# Talent Market Scout - Hugging Face Docker Space (port 7860).
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src \
    PORT=7860

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY web/ ./web/
COPY data/ ./data/

# The Space runs unprivileged. The store lives in /tmp because a free Space has
# no persistent volume: preferences survive within a running container only.
RUN useradd --create-home --uid 1000 scout \
    && chown -R scout:scout /app
USER scout

ENV JOBS_SOURCE=fixture \
    LLM_PROVIDER=offline \
    SCOUT_STORE_PATH=/tmp/store.json

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:7860/api/health')"

CMD ["uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "7860"]
