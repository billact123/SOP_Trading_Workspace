FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    TZ=America/New_York

RUN groupadd -g 10001 -r appgroup && useradd -u 10001 -r -g appgroup -d /app -s /sbin/nologin appuser

COPY bot/requirements.txt /app/bot/requirements.txt
RUN pip install --no-cache-dir -r /app/bot/requirements.txt

COPY bot /app/bot
RUN mkdir -p /app/bot/data /app/bot/logs /app/bot/data_crypto /app/bot/logs_crypto \
    && chown -R appuser:appgroup /app/bot

USER appuser

HEALTHCHECK --interval=60s --timeout=10s --start-period=20s --retries=3 \
    CMD python -c "import os, sys; sys.exit(0 if os.path.isdir('/app/bot') else 1)"

CMD ["python", "-m", "bot.runner", "--daemon"]
