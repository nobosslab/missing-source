FROM python:3.12-slim
RUN pip install --no-cache-dir uv && useradd -m missing
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY missing ./missing
RUN uv sync --frozen --no-dev && mkdir /data && chown missing /data
USER missing
WORKDIR /data
ENTRYPOINT ["/app/.venv/bin/python", "-m"]
