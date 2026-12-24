FROM python:3.11-slim
WORKDIR /workspace
COPY pyproject.toml uv.lock ./
COPY packages/agent-core packages/agent-core
COPY vendor/wheels vendor/wheels
RUN pip install --no-cache-dir uv==0.11.3 && uv sync --frozen --no-install-project --no-dev --extra local --no-cache
ENV PATH="/workspace/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY app app
COPY configs configs
COPY knowledge knowledge
COPY scripts scripts
COPY docker/teaching.py teaching.py
CMD ["python", "teaching.py"]
