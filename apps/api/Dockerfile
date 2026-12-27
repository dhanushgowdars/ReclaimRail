# One image for the API, the webhook entry, the workers and the migrations. Only the command differs.
FROM python:3.11-slim
RUN pip install --no-cache-dir --disable-pip-version-check uv==0.11.28
WORKDIR /srv/reclaimrail/api
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy \
    PATH=/srv/reclaimrail/api/.venv/bin:$PATH
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache
COPY alembic.ini ./
COPY migrations ./migrations
COPY benchmarks ./benchmarks
COPY app ./app
USER nobody
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
