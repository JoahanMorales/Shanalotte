"""Configuración del backend, leída de variables de entorno."""
import os
from pathlib import Path

# URL del servicio Ollama (modelo local). En compose: http://ollama:11434.
OLLAMA_URL: str = os.getenv("OLLAMA_URL", "http://localhost:11434")

# Modelo por defecto. Pequeño y cuantizado para caber en la Jetson (8GB).
SHANA_MODEL: str = os.getenv("SHANA_MODEL", "qwen2.5:3b")

# Dónde se guarda el perfil del usuario (Fase 1 de memoria).
DATA_DIR: Path = Path(os.getenv("SHANA_DATA_DIR", "./data"))

# Búsqueda web (herramienta `buscar_web`). Buscar saca la consulta del dispositivo
# — es modo Híbrido, no Local (ver SECURITY.md). Poner SHANA_WEB_SEARCH=0 para
# volver al modo estrictamente local, donde Shana admite lo que no sabe.
WEB_SEARCH: bool = os.getenv("SHANA_WEB_SEARCH", "1").lower() not in ("0", "false", "no")

# Directorio del frontend estático. Por defecto, ../frontend respecto al repo.
_default_frontend = Path(__file__).resolve().parent.parent.parent / "frontend"
FRONTEND_DIR: Path = Path(os.getenv("FRONTEND_DIR", str(_default_frontend)))
