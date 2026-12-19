FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UNIFIED_DRY_RUN=1

WORKDIR /app

# Forex image-pair detection invokes the Tesseract CLI at runtime.
RUN apt-get update \
    && apt-get install --no-install-recommends -y tesseract-ocr \
    && tesseract --version \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 zaqora \
    && useradd --system --uid 10001 --gid zaqora --home-dir /app --no-create-home zaqora \
    && mkdir -p /app/gold_bot/data /app/qawi_bot/data \
    && chown -R zaqora:zaqora /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip check

COPY --chown=zaqora:zaqora . .

USER zaqora

CMD ["python", "-m", "unified_bot.application"]
