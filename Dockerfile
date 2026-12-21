FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Real leads live on the host's persistent disk at /data, never in the image or the repo.
ENV LEADS_HOST=0.0.0.0 LEADS_DATA_DIR=/data PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["sh", "deploy/start.sh"]
