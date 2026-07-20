# infrastructure/

Configuración de infraestructura y despliegue.

**Estado:** el MVP se despliega con `docker-compose.yml` (en la raíz del repo). Este directorio queda para configuraciones futuras (K3s, multi-nodo, o retomar OpenShip). Ver `ARCHITECTURE.md` › *Infraestructura y despliegue*.

## Scripts

- **`setup-swap.sh`** — configura un swapfile en el NVMe de la Jetson (red de seguridad contra el OOM killer; **no** agranda la RAM para el modelo — ver `ARCHITECTURE.md` › *Memoria y swap*). Idempotente.
  ```bash
  sudo bash infrastructure/setup-swap.sh          # 32G y swappiness=10 por defecto
  sudo SIZE_GB=16 bash infrastructure/setup-swap.sh   # tamaño personalizado
  ```

- **`shanalotte-backend.service` + `setup-backend-service.sh`** — auto-arranque del backend como servicio systemd (arranca solo al bootear, se reinicia si falla).
  ```bash
  sudo bash infrastructure/setup-backend-service.sh
  # luego: sudo systemctl {status|restart|stop} shanalotte-backend
  #        journalctl -u shanalotte-backend -f
  ```

## Acceso desde el teléfono con Tailscale

[Tailscale](https://tailscale.com) crea una VPN de malla privada: tu teléfono llega a la Jetson por una IP fija sin abrir puertos a internet.

```bash
# En la Jetson (una sola vez):
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up          # abre un link para autenticarte (login con tu cuenta)
tailscale ip -4            # muestra la IP (ej. 100.x.y.z)
```

En el teléfono: instala la app de Tailscale, inicia sesión con **la misma cuenta**, y abre
`http://<ip-tailscale-de-la-jetson>:8000`. Shana responde desde tu Jetson, sin exponer nada a internet.

> El backend debe escuchar en `0.0.0.0` (el servicio systemd ya lo hace).
