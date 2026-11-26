# API FastAPI + pipeline GraphRAG. Construit depuis la racine du projet :
#   docker compose build backend
#
# torch est installé en version CPU par défaut (image ~2 Go plus légère). Pour le
# GPU NVIDIA : --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu128
# et décommenter le bloc `deploy` du service dans docker-compose.yml.
#
# Les modèles (models/, 2 Go) et les données ESCO (data/) ne sont pas copiés dans
# l'image : ils sont montés en volumes, et restent hors de git.
FROM python:3.12-slim

ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements-app.txt requirements-api.txt ./
RUN pip install torch==2.11.0 --index-url ${TORCH_INDEX} \
 && pip install -r requirements-app.txt -r requirements-api.txt \
 && useradd --create-home --uid 1000 app

COPY src/ src/
COPY backend/ backend/
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=8)"
CMD ["python", "-m", "backend", "--host", "0.0.0.0", "--port", "8000"]
