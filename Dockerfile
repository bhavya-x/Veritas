FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 VERITAS_VAR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY veritas veritas
COPY integrations integrations
COPY extension extension
COPY demo demo
RUN useradd -r -u 10001 veritas && mkdir -p /data && chown veritas /data
USER veritas
EXPOSE 8000
CMD ["sh", "-c", "uvicorn veritas.app:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
