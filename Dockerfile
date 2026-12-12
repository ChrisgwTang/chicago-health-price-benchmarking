# Serving image: Streamlit app + MCP server over the Snowflake SERVE layer.
# Also runs the test suite. Secrets are NEVER baked in: pass .env at run time
# (docker compose does this via env_file; see README §10).
#
#   docker compose up app                         # Streamlit on http://localhost:8501
#   docker compose run --rm tests                 # pytest
#   docker run -i --rm --env-file .env chicago-health-prices python mcp_server/server.py   # MCP (stdio)
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so code edits do not reinstall them
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Run as a non-root user
RUN useradd --create-home --uid 1000 appuser && chown -R appuser /app
USER appuser

EXPOSE 8501
CMD ["python", "-m", "streamlit", "run", "app/app.py", \
     "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
