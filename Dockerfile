FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m operator && mkdir /data && chown operator /data
COPY app app
USER operator
ENV DB_PATH=/data/opspilot.sqlite PYTHONDONTWRITEBYTECODE=1
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
