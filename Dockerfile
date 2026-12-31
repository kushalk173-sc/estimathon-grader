FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements-cloud.txt ./
RUN python -m pip install --no-cache-dir -r requirements-cloud.txt

COPY app ./app
COPY cloud_start.py ./

CMD ["python", "cloud_start.py"]
