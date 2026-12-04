FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends gunicorn python3 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 /data
WORKDIR /app
COPY quest.py .
COPY config/ config/
COPY web/ web/
USER 10001:10001
ENV QUEST_DB=/data/quest.sqlite3 QUEST_COOKIE_SECURE=1 PYTHONDONTWRITEBYTECODE=1
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", "--worker-tmp-dir", "/tmp", "quest:application"]
