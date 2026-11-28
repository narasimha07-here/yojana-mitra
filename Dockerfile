FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN adduser --disabled-password --gecos "" appuser
COPY --chown=appuser:appuser backend backend
COPY --chown=appuser:appuser database database
COPY --chown=appuser:appuser frontend frontend
RUN mkdir -p /app/data && chown appuser:appuser /app/data
USER appuser
EXPOSE 8001
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8001", "--proxy-headers"]
