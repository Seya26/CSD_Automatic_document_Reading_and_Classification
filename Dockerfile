FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Tesseract + Italian language data for the OCR fallback (Gantt task 46)
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-ita \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install ".[postgres]"

COPY config ./config

ENV ALBO_DATA_DIR=/app/data \
    ALBO_CONFIG_DIR=/app/config

CMD ["python", "-m", "albo", "--help"]
