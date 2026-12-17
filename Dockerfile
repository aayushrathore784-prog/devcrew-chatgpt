FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml ./
RUN pip install --no-cache-dir \
    "mcp==1.30.0" \
    "openai>=2.8,<3" \
    "PyJWT[crypto]>=2.10,<3" \
    "PyYAML>=6.0,<7" \
    "uvicorn[standard]>=0.34,<1"

COPY server ./server
RUN mkdir -p /data && chown -R 10001:10001 /app /data
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "server.devcrew:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

