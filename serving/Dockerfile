# Lesson 11.1: the API image. Build from the project root:
#   docker build -f serving/Dockerfile -t pdm-api .
#   docker run -p 8000:8000 -v $PWD/models:/app/models -v $PWD/data:/app/data pdm-api
# On AWS: pushed to ECR, run on ECS Fargate (2 tasks behind an ALB), models pulled from S3 at start.
FROM python:3.11-slim
WORKDIR /app
COPY requirements-serving.txt .
RUN pip install --no-cache-dir -r requirements-serving.txt
COPY alerts alerts
COPY batch batch
COPY ml ml
COPY schemas schemas
COPY serving serving
ENV TF_CPP_MIN_LOG_LEVEL=2 PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"
CMD ["uvicorn", "serving.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
