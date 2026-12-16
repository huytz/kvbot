FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt kvbot.py kvchart.py pullback.py ./
RUN pip install --no-cache-dir -r requirements.txt
VOLUME /data
CMD ["python", "kvbot.py", "--config", "/data/config.json"]
