"""Configuración del backend, leída de variables de entorno."""
import os
from pathlib import Path

# URL del servicio Ollama (modelo local). En compose: http://ollama:11434.
OLLAMA_URL: str = os.getenv("OLLAMA_URL", "http://localhost:11434")

# Modelo por defecto. Pequeño y cuantizado para caber en la Jetson (8GB).
SHANA_MODEL: str = os.getenv("SHANA_MODEL", "qwen2.5:3b")

# Dónde se guarda el perfil del usuario (Fase 1 de memoria).
DATA_DIR: Path = Path(os.getenv("SHANA_DATA_DIR", "./data"))

# Directorio del frontend estático. Por defecto, ../frontend respecto al repo.
_default_frontend = Path(__file__).resolve().parent.parent.parent / "frontend"
FRONTEND_DIR: Path = Path(os.getenv("FRONTEND_DIR", str(_default_frontend)))
