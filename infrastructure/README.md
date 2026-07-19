# infrastructure/

Configuración de infraestructura y despliegue.

**Estado:** el MVP se despliega con `docker-compose.yml` (en la raíz del repo). Este directorio queda para configuraciones futuras (K3s, multi-nodo, o retomar OpenShip). Ver `ARCHITECTURE.md` › *Infraestructura y despliegue*.

## Scripts

- **`setup-swap.sh`** — configura un swapfile en el NVMe de la Jetson (red de seguridad contra el OOM killer; **no** agranda la RAM para el modelo — ver `ARCHITECTURE.md` › *Memoria y swap*). Idempotente.
  ```bash
  sudo bash infrastructure/setup-swap.sh          # 32G y swappiness=10 por defecto
  sudo SIZE_GB=16 bash infrastructure/setup-swap.sh   # tamaño personalizado
  ```
