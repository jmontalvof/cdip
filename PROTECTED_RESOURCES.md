# Recursos protegidos (ajenos a CDIP)

El host es **compartido**. CDIP solo puede crear, modificar o eliminar recursos con prefijo `cdip-`
dentro del proyecto Compose `cdip`. Todo lo demás es de solo lectura y únicamente se inventaría.

## Inventario de la auditoría inicial (2026-12-02)

Host: 16 vCPU, 62 GiB RAM (~53 GiB disponibles), disco `/` de 581 GB (194 GB usados, 387 GB libres),
load average 8,6–13,6. Docker 29.5.2, Compose v5.1.4 y k3s en el mismo host.

| Plataforma / propietario | Recursos (prefijo o nombre) | Puertos host |
|---|---|---|
| **ARIS** | contenedores `aris-*` (core-hub, m01, m98, m99, nats, edge-gw, edge-sim, postgres); redes `aris-bus`, `aris-data`, `aris-edgesim`, `aris-ingress`; `/opt/aris`, `/opt/aris-data` | 127.0.0.1:19000, 19001, 19022, 19042, 19043 |
| **CDR** | contenedores `cdr-*` (core, m01–m24, m01-frontend, inference, ~38 `cdr-lab-*`); redes `cdr-*-net`; volúmenes `cdr-*`; `/opt/cdr` | 127.0.0.1:18000–18024, 18110 |
| **COP** | No se identificó ningún recurso con el nombre COP (contenedores, redes, volúmenes, `/opt`, namespaces k3s). Se trata como protegido cualquier recurso que aparezca con prefijo `cop`. | — |
| Langfuse (ajeno) | `langfuse-*` (web, worker, postgres, redis, clickhouse, minio); red `langfuse_net` | 127.0.0.1:3100 |
| Jenkins | `jenkins` | 0.0.0.0:8080, 50000 |
| Open WebUI | `open-webui` | 0.0.0.0:3000 |
| PostgreSQL ajeno | `postgres` | 127.0.0.1:5432 |
| MCP / langserver | `mcp-server-test`, `langserver-router*`, `awesome_panini` | 0.0.0.0:8001, (8002) |
| k3s | 27 namespaces (argo, argocd, keycloak, kubeflow, monitoring, n8n, wazuh, traefik…) | 6443, 10250, 10010, 10248–10259 |
| Otras redes | `ai-services`, `ia-network`, `compose_default`, `bridge`, `host`, `none` | — |
| Otros directorios | `/opt/compose`, `/opt/containerd`, `/opt/data`, `/opt/ia-platform` | — |

Totales en la referencia: **86 contenedores, 40 redes y 70 volúmenes ajenos.**

## Recursos asignados a CDIP

| Tipo | Valor |
|---|---|
| Proyecto Compose | `cdip` |
| Contenedores, redes y volúmenes | prefijo `cdip-` (fase 3: `cdip-core`, `cdip-m01`, `cdip-m02`, `cdip-m03`, `cdip-m03-db`, redes `cdip-net` y `cdip-m03-internal`, volúmenes `cdip-m03-blobs` y `cdip-m03-db-data`; efímeros de prueba `cdip-m01-e2e-*`, `cdip-m02-e2e-*`, `cdip-m03-e2e-*` y el entorno aislado `cdip-m03-test-*`, que se elimina al terminar) |
| Imágenes | `cdip-core:0.1.0`, `cdip-m01:0.1.0`, `cdip-m02:0.1.0`, `cdip-m03:0.1.0`, `cdip-m03-test:0.1.0`, `cdip-m01-e2e:0.1.0` y `cdip-m02-e2e:0.1.0` (pruebas, comparten capas con la imagen base Playwright); imágenes base descargadas: `node:24-slim` (ya existía), `postgres:16-alpine` (fijada por digest, descargada de forma anónima), `mcr.microsoft.com/playwright/python:v1.65.3-noble`. Las imágenes Playwright `v1.49.1` y `<none>` preexistentes son ajenas y no se tocan |
| Puertos host | `127.0.0.1:17000–17099` (en uso: 17000 M00, 17001 M01, 17002 M02; M03 no publica puertos) |
| Directorio | `/opt/cdip` |

## Controles

1. **Estáticos** (`tests/platform/test_protected_resources.py`): nombres `cdip-*`, puertos en loopback dentro del rango,
   sin redes o volúmenes externos, sin `docker.sock`, sin red `host`, sin comandos destructivos globales en
   el repositorio y sin rutas de otros proyectos.
2. **Instantáneas persistentes** en `reports/local/snapshots/` (fuera de Git) antes y después de cada fase.
3. **En tiempo de ejecución** (`scripts/protected_resources_check.sh`): instantánea de solo lectura de los contenedores
   ajenos (nombre, id, estado, `StartedAt`, `RestartCount`), redes y volúmenes, y comparación posterior.
   Detecta cualquier parada, reinicio, recreación o borrado.
4. **Configuración** (`assert_owned_resource_name`): rechaza nombres con prefijos ajenos
   (`aris`, `cdr`, `cop`, `ccd`, `langfuse`, `jenkins`, `open-webui`, `mcp-`, `langserver`).

## Servicios ajenos que NO deben reutilizarse sin autorización

`aris-postgres`, `postgres`, `langfuse-*` (incluidos su MinIO y su Redis) y `cdr-inference` (Ollama).
CDIP desplegará sus propias instancias `cdip-*` cuando corresponda.
