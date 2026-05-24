FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UIMP_PORT=8502 \
    UIMP_HEADLESS=true \
    UIMP_LOG_DIR=/app/uimp_live_logs \
    UIMP_CONFIG_FILE=/app/.uimp_fyers_config.json \
    UIMP_TOKEN_FILE=/app/.uimp_fyers_token.json

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8502
CMD ["python", "uimp_app.py", "--server.address", "0.0.0.0"]
