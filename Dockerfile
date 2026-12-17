FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN install -d -m 0700 -o 10001 -g 10001 /data
COPY app app
USER 10001:10001
ENV HOME=/data DB_PATH=/data/opspilot.sqlite PYTHONDONTWRITEBYTECODE=1
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
