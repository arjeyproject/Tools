FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# V6.3 toolbox: ffmpeg (audio/video/image) + poppler-utils (pdf->txt/jpg/png)
# + LibreOffice headless (real docx/pdf/xlsx/pptx/odt/rtf/csv/html conversion)
# + Persian font so converted documents render properly.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg poppler-utils \
    && (apt-get install -y --no-install-recommends \
          libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui \
        || apt-get install -y --no-install-recommends \
          libreoffice-writer libreoffice-calc libreoffice-impress) \
    && (apt-get install -y --no-install-recommends fonts-vazirmatn \
        || apt-get install -y --no-install-recommends fonts-dejavu-core || true) \
    && rm -rf /var/lib/apt/lists/*
RUN addgroup --system cfhub && adduser --system --ingroup cfhub cfhub
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# V4.4 — WarpScout engine (https://github.com/vernette/warpscout): real
# multi-protocol WARP endpoint scanner used by the background scanner.
ARG WARPSCOUT_VERSION=0.17.0
ADD https://github.com/vernette/warpscout/releases/download/v${WARPSCOUT_VERSION}/warpscout_${WARPSCOUT_VERSION}_linux_amd64.tar.gz /tmp/warpscout.tar.gz
RUN mkdir -p /app/bin \
    && tar -xzf /tmp/warpscout.tar.gz -C /app/bin \
    && chmod +x /app/bin/warpscout \
    && rm -f /tmp/warpscout.tar.gz \
    && chown -R cfhub:cfhub /app
USER cfhub
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=30s --start-period=60s --retries=5 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=20)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
