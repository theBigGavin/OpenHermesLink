FROM python:3.12-slim

WORKDIR /app
COPY . /app/gw

RUN pip install --no-cache-dir aiohttp asyncpg

ENV HERMESLINK_GW_HOST=0.0.0.0
ENV HERMESLINK_GW_PORT=8890

WORKDIR /app/gw
CMD ["python", "run.py"]
