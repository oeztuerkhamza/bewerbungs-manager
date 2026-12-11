# Build-Kontext ist der Projektordner; .dockerignore lässt nur Code hinein.
FROM python:3.13-slim

# tk: bewerbungs_manager importiert tkinter. Carlito hat die Maße von Calibri.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tk fonts-crosextra-carlito \
 && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /app/fonts \
 && c=/usr/share/fonts/truetype/crosextra \
 && ln -s $c/Carlito-Regular.ttf    /app/fonts/calibri.ttf \
 && ln -s $c/Carlito-Bold.ttf       /app/fonts/calibrib.ttf \
 && ln -s $c/Carlito-Italic.ttf     /app/fonts/calibrii.ttf \
 && ln -s $c/Carlito-BoldItalic.ttf /app/fonts/calibriz.ttf

WORKDIR /app
COPY web/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

ENV BEWERBUNG_DATA=/data FONT_DIR=/app/fonts COOKIE_SECURE=1 \
    PYTHONUNBUFFERED=1 TZ=Europe/Berlin

# Ein Prozess: laufende Aufgaben und die Tabellen-Sperre leben im Speicher.
CMD ["gunicorn", "--workers", "1", "--threads", "8", "--timeout", "120", \
     "--bind", "0.0.0.0:8000", "--chdir", "web", "app:app"]
