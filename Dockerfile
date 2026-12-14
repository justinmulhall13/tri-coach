# Tri Coach — container image for cloud hosting (Fly.io).
FROM python:3.12-slim

WORKDIR /srv

# Deps first for layer caching.
COPY requirements.txt .
# Brotli is only needed here, to compress the page once at build time. The app
# serves those bodies as files and runs without the package if it is absent.
RUN pip install --no-cache-dir -r requirements.txt "brotli>=1.1,<2"

# App code.
COPY app ./app
COPY static ./static

# Work a cold machine would otherwise do while the first request waits:
# compile the app to bytecode (the root filesystem is reset on every cold start,
# so nothing compiled at runtime survives) and compress the page shell once.
RUN python -m compileall -q app \
 && python -m app.assets static/index.html static/sw.js

# Server + persistent paths (mounted volume lives at /data on Fly).
ENV PYTHONUNBUFFERED=1 \
    DASHBOARD_HOST=0.0.0.0 \
    DASHBOARD_PORT=8080 \
    DB_PATH=/data/coach.db \
    GARMIN_TOKENSTORE=/data/garminconnect

EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
