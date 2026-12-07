FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# FFmpeg SISTEM — jangan bundle binary manual. apt install di sini
# sudah termasuk libass / libfreetype di sebagian besar build Debian,
# jadi subtitle ASS / drawtext biasanya tersedia.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-dejavu-core \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && ffmpeg -version | head -n 1

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app/ ./app/
RUN mkdir -p output

EXPOSE 8000

# Render / Fly.io menyetel $PORT; default 8000 untuk lokal.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
