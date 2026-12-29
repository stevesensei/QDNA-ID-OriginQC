FROM python:3.11-slim-bookworm AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates libatomic1 libcurl4 libgomp1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt && python -m pip check
COPY app.py challenge.py circuits.py config.py crypto.py devices.py features.py \
     origin_execution.py result_import.py seed.py storage.py verification.py LICENSE ./
RUN python -c "import challenge, config, origin_execution"

FROM runtime AS test
COPY tests/ tests/
RUN python -m unittest discover -s tests -q

FROM runtime AS dashboard
COPY deploy/start.py /app/deploy/start.py
RUN install -d -m 0700 -o 10001 -g 10001 /data && ln -s /data/qdna_keys /app/qdna_keys
ENV PYTHONPATH=/app HOME=/tmp \
    QDNA_RSA_PRIV_PEM=/data/qdna_keys/qdna_rsa_priv.pem \
    QDNA_RSA_PUB_PEM=/data/qdna_keys/qdna_rsa_pub.pem
WORKDIR /data
USER 10001:10001
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3).close()"]
CMD ["python", "/app/deploy/start.py"]
