# SentinelTrace app image. Runs as a non-root user (guardrail #16).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --gid 10001 sentinel \
 && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin sentinel

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# CNN face screening (FR-12): CPU torch, then facenet-pytorch without its pinned old torch (see requirements-cnn.txt;
# its bare --no-deps line is not valid inside a requirements file). Weights are fetched once at build time, so the
# running container needs no internet and never downloads anything.
RUN pip install torch torchvision --extra-index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-deps facenet-pytorch==2.6.0 tqdm
COPY scripts/fetch_face_model.py ./scripts/fetch_face_model.py
RUN python scripts/fetch_face_model.py

COPY app ./app
COPY ui ./ui
COPY .streamlit ./.streamlit
COPY data ./data
COPY policies ./policies
COPY .mcp.json ./.mcp.json
RUN mkdir -p /app/logs && chown -R sentinel:sentinel /app/logs

USER 10001:10001
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)"

CMD ["streamlit", "run", "ui/streamlit_app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
