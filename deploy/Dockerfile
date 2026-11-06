# Image CPU pour l'interface de matching CV -> ESCO.
#
#   docker build -f deploy/Dockerfile -t cv-esco .
#   docker run --rm -p 7860:7860 cv-esco
#
# Les modeles ne sont PAS dans l'image (1,6 Go) : ils sont montes au lancement,
#   docker run --rm -p 7860:7860 -v "$PWD/models:/app/models:ro" cv-esco
# ou telecharges depuis le Hugging Face Hub via RETRIEVER_REPO / RERANKER_REPO.

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/app/.cache/huggingface \
    GRADIO_SERVER_NAME=0.0.0.0 \
    GRADIO_SERVER_PORT=7860

WORKDIR /app

# libgl + libglib sont requis par pdfplumber/pdfminer pour certains PDF
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

# torch CPU d'abord : la roue CUDA par defaut pese 2,5 Go pour rien ici
COPY requirements-app.txt .
RUN pip install --no-cache-dir torch==2.11.0 \
        --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir -r requirements-app.txt

COPY app.py .
COPY src/ ./src/
COPY kaggle_upload/occupation-retrieval-data/occupations_slim.csv \
     ./kaggle_upload/occupation-retrieval-data/
COPY data/processed/skills.csv data/processed/occupation_skill_relations.csv \
     ./data/processed/

# embeddings du catalogue precalcules (9 Mo) : evite 3 039 encodages au demarrage
COPY models/.cache/ ./models/.cache/

EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s \
    CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:7860/')"

CMD ["python", "app.py", "--host", "0.0.0.0"]
