FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# ffmpeg/ffprobe: conversion AVI/MKV/MOV->MP4 y validacion de videos (video.py)
# exiftool: fechas EXIF de cada subida (apps/core/exif.py)
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg exiftool \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn

COPY . .

RUN useradd --create-home appuser \
 && mkdir -p /app/media /app/staticfiles /app/logs \
 && chown -R appuser:appuser /app

USER appuser
EXPOSE 8000

CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2"]
