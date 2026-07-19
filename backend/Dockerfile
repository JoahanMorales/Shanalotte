# Backend de Shanalotte — FastAPI.
# Imagen slim multi-arch (funciona en arm64/Jetson y amd64).
FROM python:3.12-slim

WORKDIR /app

# Dependencias primero (mejor cache).
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Código.
COPY app ./app

# Directorio de datos (perfil). Se monta como volumen en compose.
RUN mkdir -p /app/data

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
