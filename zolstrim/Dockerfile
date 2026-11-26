FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Les fichiers statiques sont prepares a la construction de l'image. Ces valeurs ne servent
# qu'a cette etape : les vraies variables viennent du fichier .env au demarrage.
RUN DJANGO_SECRET_KEY=build-only \
    FERNET_KEYS=MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA= \
    NOTCHPAY_PUBLIC_KEY=build NOTCHPAY_WEBHOOK_HASH=build \
    python manage.py collectstatic --noinput

RUN useradd --create-home --uid 1000 app && chown -R app:app /app
USER app

EXPOSE 8000
ENTRYPOINT ["./entrypoint.sh"]
