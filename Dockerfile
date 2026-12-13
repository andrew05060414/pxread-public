FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PXREAD_PUBLIC_DATA_DIR=/data \
    PXREAD_PUBLIC_CORPUS_DIR=/srv/app/corpus \
    PXREAD_PUBLIC_HOST=0.0.0.0 \
    PXREAD_PUBLIC_PORT=8000

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin app

WORKDIR /srv/app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY corpus ./corpus
COPY demo ./demo

RUN mkdir -p /data && chown -R app:app /data

VOLUME /data
USER app
EXPOSE 8000

CMD ["python", "-m", "app.serve"]
