FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    less \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN git clone https://github.com/pallets/click.git /app \
    && git checkout cf19179e8e2fd54c601378cec9e0d21bb12b6fb1 \
    && pip install --no-cache-dir -e . pytest==9.2.0

COPY . /tests/
