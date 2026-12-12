FROM python:3.12-slim

WORKDIR /srv/app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY corpus ./corpus
COPY demo ./demo

ENV PXREAD_PUBLIC_DATA_DIR=/data \
    PXREAD_PUBLIC_CORPUS_DIR=/srv/app/corpus

VOLUME /data
EXPOSE 8000

CMD ["python", "-m", "app.serve"]
