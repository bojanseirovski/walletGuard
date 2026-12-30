# syntax=docker/dockerfile:1
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

WORKDIR /srv
COPY requirements.txt .
# The optional ca_bundle secret is only for builds behind a TLS-inspecting proxy.
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -f /run/secrets/ca_bundle ]; then export PIP_CERT=/run/secrets/ca_bundle; fi; \
    pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Run as an unprivileged user. /data is created here so a fresh named volume
# inherits this ownership.
RUN useradd --system --uid 10001 --home-dir /srv sentinel \
    && mkdir -p /data && chown sentinel /data
USER sentinel
VOLUME ["/data"]

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]

LABEL org.opencontainers.image.title="Wallet Sentinel" \
      org.opencontainers.image.description="Scan a crypto wallet and flag activity that looks like fraud or an account takeover." \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.source="https://github.com/bojanseirovski/walletGuard"
