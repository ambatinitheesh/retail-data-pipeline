FROM python:3.12-slim
WORKDIR /app
COPY scripts/ scripts/
COPY sql/ sql/
CMD ["python", "-u", "scripts/run_pipeline.py"]
