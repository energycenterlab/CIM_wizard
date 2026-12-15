# CityDB Gateway: read-only FastAPI service over a 3DCityDB 4.x database.
# Configuration comes from environment variables only (see .env.example); no .env in the image.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .
COPY app ./app
COPY schemas ./schemas

RUN useradd --create-home --uid 1000 gateway \
    && mkdir -p /var/cache/citydb_gateway/clips && chown -R gateway /var/cache/citydb_gateway
USER gateway

EXPOSE 8012
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8012/health', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8012", "--workers", "2"]
