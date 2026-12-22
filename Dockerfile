FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements-production.txt ./
RUN pip install --no-cache-dir -r requirements-production.txt \
    && groupadd -g 10001 teamdesk \
    && useradd -u 10001 -g 10001 -M teamdesk \
    && mkdir /teamdesk-data \
    && chown 10001:10001 /teamdesk-data
COPY *.py index.html privacy.html app-return.html main.js style.css favicon.svg google-g.png \
    icon-192.png icon-512.png apple-touch-icon.png manifest.webmanifest assetlinks.json ./
USER 10001:10001
CMD ["python", "-m", "production", "serve"]
