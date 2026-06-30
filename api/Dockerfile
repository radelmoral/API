FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir flask flask-cors requests gunicorn

COPY main.py .

# Carpeta de datos (montar como volumen en EasyPanel)
RUN mkdir -p /data/top20

ENV DATA_DIR=/data/top20
ENV PORT=5001

EXPOSE 5001

CMD ["gunicorn", "-w", "2", "-b", "0.0.0.0:5001", "--timeout", "120", "main:app"]
