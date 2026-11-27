FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV OTA_DB=/data/ota.db PORT=8000
VOLUME /data
EXPOSE 8000
# run.py creates and seeds the database on first start
CMD ["gunicorn", "-b", "0.0.0.0:8000", "-w", "1", "--threads", "4", "run:app"]
