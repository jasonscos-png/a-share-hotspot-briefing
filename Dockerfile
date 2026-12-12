FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    HOST=0.0.0.0 \
    PORT=7860

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 预建输出目录并确保非 root（兼容 Hugging Face Spaces 权限要求）
RUN mkdir -p /app/output /app/logs /app/docs && chmod -R 777 /app/output /app/logs /app/docs

EXPOSE 7860

# 默认每 180 秒（3 分钟）高频快刷新 + 每 1800 秒（30 分钟）全量深扫
# 若需私密访问，可在平台 Secrets 中设置 LIVE_ACCESS_TOKEN=你的口令
CMD ["sh", "-c", "python live_server.py --host 0.0.0.0 --port ${PORT:-7860} --interval ${FAST_INTERVAL:-180} --deep-interval ${DEEP_INTERVAL:-1800}"]
