FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TESSERACT_CMD=/usr/bin/tesseract

WORKDIR /app

# Install Tesseract OCR binary for image & scanned PDF extraction
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt gunicorn

COPY . .

RUN mkdir -p /app/uploads /app/instance

EXPOSE 5000

CMD ["sh", "-c", "flask --app run.py init-db && flask --app run.py seed-db && gunicorn --bind 0.0.0.0:5000 --workers 2 run:app"]
