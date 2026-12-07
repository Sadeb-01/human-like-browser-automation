# Playwright's image already ships Chromium, its system libraries and Python.
FROM mcr.microsoft.com/playwright/python:v1.49.0-jammy

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# Xvfb is only needed for headed runs (HBA_USE_XVFB=true).
RUN apt-get update \
    && apt-get install -y --no-install-recommends xvfb \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md ./
COPY hba ./hba
RUN pip install . && mkdir -p /app/runs /app/screenshots /app/.hba

COPY skills ./skills

# The entrypoint is the CLI, not a hard-coded script: `docker run ... run "goal" --url ...`
ENTRYPOINT ["python", "-m", "hba"]
CMD ["--help"]
