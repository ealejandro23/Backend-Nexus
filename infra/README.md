# Infraestructura EP3 - Nexo Recommender

Esta carpeta contiene todo lo necesario para desplegar la parte de
**Esteban Gamboa**: EC2, bucket S3, cola RabbitMQ, worker del LLM y pipeline.

## 1. Arquitectura de despliegue

```
Internet
   │ 80/443
   ▼
┌──────────────────────────────────────────────────────────────┐
│ EC2 t3.medium (us-east-1) + Elastic IP                       │
│ LabInstanceProfile                                           │
│                                                              │
│  ┌──────────────┐    ┌──────────────┐    ┌────────────────┐  │
│  │ edge (Caddy) │───►│ gateway:8080 │───►│ front / ia /   │  │
│  │ TLS 80/443   │    └──────────────┘    │ dominio x2     │  │
│  │              │───►┌──────────────┐    └────────────────┘  │
│  │              │    │ campanas:8090│───► PostgreSQL        │
│  └──────────────┘    └──────┬───────┘                        │
│                             │ publica job                    │
│                      ┌──────▼───────┐                        │
│                      │ RabbitMQ     │                        │
│                      │ cola campanas│                        │
│                      └──────┬───────┘                        │
│                             │ consume                        │
│                      ┌──────▼───────┐   ┌─────────────────┐  │
│                      │ worker LLM   │──►│ NVIDIA API      │  │
│                      │ (misma img)  │   └─────────────────┘  │
│                      └──────┬───────┘                        │
│                             │ invoca                         │
│                      ┌──────▼───────┐   ┌─────────────────┐  │
│                      │ SageMaker    │   │ S3 (campañas)   │  │
│                      │ endpoint     │   └─────────────────┘  │
│                      └──────────────┘                        │
└──────────────────────────────────────────────────────────────┘
```

## 2. Crear la infraestructura

### Opción A: CloudFormation (recomendado)

1. En AWS Academy, abrir **CloudFormation** en `us-east-1`.
2. Crear stack con el archivo `infra/cloudformation.yaml`.
3. Parámetros:
   - `KeyName`: par de llaves existente en la cuenta.
   - `AllowedSSHCIDR`: tu IP pública con `/32` (por ejemplo `200.1.2.3/32`).
   - `InstanceType`: `t3.medium`.
   - `BucketName`: nombre único global, por ejemplo `nexo-ep3-campanas-equipo2`.
4. Crear el stack y esperar `CREATE_COMPLETE`.
5. Anotar los outputs: `PublicIP`, `InstanceId`, `BucketName`, `HealthURL`.

El stack crea:
- Security group con **80 y 443 abiertos** a Internet y **22 sólo desde tu IP**.
- Instancia **t3.medium** con `LabInstanceProfile` y disco gp3 cifrado de 30 GB.
- **IP elástica** asociada a la instancia.
- Bucket S3 con versionado, cifrado AES256, bloqueo de acceso público y
  lifecycle de 365 días.

### Opción B: Consola (si CloudFormation no está permitido)

1. **EC2 → Launch instance**:
   - AMI Amazon Linux 2023, tipo `t3.medium`, región `us-east-1`.
   - Key pair propio.
   - **IAM instance profile: `LabInstanceProfile`**.
   - Security group: 80 y 443 `0.0.0.0/0`; 22 `MiIP/32`.
   - Disco gp3 30 GB cifrado.
2. **Elastic IP → Allocate → Associate** con la instancia.
3. **S3 → Create bucket** en `us-east-1`, bloquear acceso público, cifrado AES256.
4. Ejecutar `infra/bootstrap.sh` en la instancia (o pegarlo como User data).

## 3. Configurar el servidor

```bash
# En la instancia (Amazon Linux 2023)
sudo dnf install -y docker git awscli
sudo systemctl enable --now docker
sudo usermod -aG docker ec2-user
# Volver a entrar por SSH para aplicar el grupo docker
```

El bucket S3 y el endpoint de SageMaker se configuran en `.env`:

```env
AWS_REGION=us-east-1
S3_BUCKET=nexo-ep3-campanas-equipo2
SAGEMAKER_ENDPOINT_NAME=nexo-propension-ep3
NVIDIA_API_KEY=nvapi-...
```

En AWS Academy **no** se configuran credenciales: `LabInstanceProfile` las
entrega automáticamente al SDK (boto3).

## 4. Desplegar

Desde tu computador, en la raíz del repositorio:

```bash
export EC2_HOST=54.1.2.3
export DOMAIN=3-85-10-20.sslip.io   # IP elástica con guiones + .sslip.io
export SSH_KEY=~/.ssh/nexo.pem
export DB_PASSWORD='...'
export RABBITMQ_PASSWORD='...'
export NVIDIA_API_KEY='nvapi-...'
export ANONYMIZATION_SALT="$(openssl rand -hex 24)"
export API_KEY="$(openssl rand -hex 24)"   # X-API-Key del gateway; compartirla por privado
export SAGEMAKER_ENDPOINT_NAME=nexo-propension-ep3
export S3_BUCKET=nexo-ep3-campanas-equipo2

./infra/deploy.sh
```

En Windows:

```powershell
$env:EC2_HOST="54.1.2.3"
$env:DOMAIN="3-85-10-20.sslip.io"
$env:SSH_KEY="$HOME\.ssh\nexo.pem"
$env:DB_PASSWORD="..."
$env:RABBITMQ_PASSWORD="..."
$env:NVIDIA_API_KEY="nvapi-..."
$env:ANONYMIZATION_SALT="..."
$env:API_KEY="..."   # X-API-Key del gateway (mínimo 16 caracteres)
$env:SAGEMAKER_ENDPOINT_NAME="nexo-propension-ep3"
$env:S3_BUCKET="nexo-ep3-campanas-equipo2"

.\infra\deploy.ps1
```

El script:
1. Genera `.env` desde `.env.example` (sin versionarlo).
2. Copia **sólo** `docker-compose.yml` y `.env` a `/opt/nexo` con permisos `600`.
3. Hace `docker compose pull` de las imágenes `:ep3` desde GHCR.
4. Levanta los servicios con `docker compose up -d`.

> El servidor **no necesita clonar el repositorio**. El compose usa únicamente
> imágenes publicadas; el código sólo se clona si se va a desarrollar o
> reconstruir imágenes. Como los paquetes son públicos, el `pull` funciona sin
> `GHCR_PAT`; la variable existe sólo como respaldo si algún paquete vuelve a
> quedar privado.
>
> El dominio debe resolver a la IP elástica y el puerto 80 debe estar abierto:
> Let's Encrypt valida por HTTP antes de emitir el certificado. Los volúmenes
> `caddy-data` y `caddy-config` conservan el certificado entre reinicios.

## 5. CloudFront delante de Caddy

CloudFront no acepta una IP como origen: necesita un nombre DNS con un
certificado público válido. Por eso el origen es `<ip-con-guiones>.sslip.io`
(sslip.io resuelve el nombre a la IP elástica) y Caddy obtiene el certificado
de Let's Encrypt para ese nombre.

```
Navegador ──HTTPS──► CloudFront (dxxxx.cloudfront.net)
                         │  HTTPS, SNI y Host = 3-215-113-161.sslip.io
                         │  + cabecera X-Origin-Verify: <secreto>
                         ▼
                     Caddy :443 (certificado Let's Encrypt de sslip.io)
                         │  403 si falta X-Origin-Verify
                         │  X-Real-IP = IP del visitante (X-Forwarded-For de CloudFront)
                         ▼
                     gateway :8080 / campanas :8090
```

1. Verificar que Caddy ya tiene el certificado:
   `curl -sI https://3-215-113-161.sslip.io/healthz` → `200`.
2. Generar el secreto y crear la distribución (CloudShell, `us-east-1`):
   ```bash
   export ORIGIN_DOMAIN=3-215-113-161.sslip.io
   export ORIGIN_VERIFY_SECRET="$(openssl rand -hex 24)"   # guardarlo
   ./infra/cloudfront.sh            # 5 a 15 min; imprime https://dxxxx.cloudfront.net
   ```
3. Volver a desplegar con el mismo secreto, para que Caddy lo exija y confíe
   en los rangos de CloudFront (el script los descarga de `ip-ranges.json`):
   ```bash
   export ORIGIN_VERIFY_SECRET=...   # el mismo del paso 2
   ./infra/deploy.sh
   ```
4. Probar:
   ```bash
   curl -s https://dxxxx.cloudfront.net/api/health                 # 200, pasa por CloudFront
   curl -s https://3-215-113-161.sslip.io/api/health                # 403, acceso directo bloqueado
   curl -s -H "X-API-Key: $API_KEY" https://dxxxx.cloudfront.net/api/metricas
   ```
5. (Opcional) Cerrar el 443 a todo lo que no sea CloudFront: actualizar el stack
   de la EC2 con `HttpsSoloDesdeCloudFront=true`. El 80 sigue abierto para que
   Let's Encrypt renueve el certificado.

Decisiones de la distribución (`infra/cloudfront.yaml`):

| Ajuste | Valor | Por qué |
|---|---|---|
| Caché | `CachingDisabled` | La API y el front son dinámicos; cachear mostraría datos de otro cliente |
| Cabeceras al origen | `X-API-Key`, `Content-Type`, `Accept`, `Accept-Language`, `Origin`, `Referer` + query strings y cookies | El gateway necesita la clave; **Host no se reenvía** (Caddy sirve el sitio sslip.io) |
| Errores 4xx/5xx | `ErrorCachingMinTTL: 0` | Por defecto CloudFront guarda 10 s un 503; el modo degradado se vería más tiempo del real |
| Protocolo al origen | `https-only`, TLS 1.2 | El tráfico CloudFront→EC2 también va cifrado |
| `OriginReadTimeout` | 60 s | Igual que Caddy para `/api/campanas` |
| Clase de precio | `PriceClass_All` | Incluye el borde de Santiago (SCL), cerca de los clientes |

## 6. Despliegue automático (pipeline)

En cada push a `main` el pipeline corre **test → build → deploy → smoke test**.
El primer despliegue se hace a mano con `deploy.sh` (crea el `.env` del
servidor); después el pipeline sólo copia `docker-compose.yml`, cambia
`BACKEND_IMAGE_TAG=sha-<commit>` en el `.env` y hace `docker compose pull/up`
(sin tocar la carga one-shot). Si el smoke test falla, vuelve a la versión anterior.

Configurar en GitHub → *Settings → Secrets and variables → Actions*:

| Tipo | Nombre | Valor |
|---|---|---|
| Secreto | `EC2_HOST` | IP elástica |
| Secreto | `EC2_SSH_KEY` | Contenido del `.pem` |
| Secreto | `API_KEY` | (opcional) X-API-Key, para probar `/api/metricas` |
| Secreto | `GHCR_PAT` | PAT con `write:packages` (ya existía) |
| Variable | `DEPLOY_ENABLED` | `true` (poner `false` cuando el lab de AWS está apagado: así `main` queda en verde sin intentar desplegar) |
| Variable | `ORIGIN_DOMAIN` | `3-215-113-161.sslip.io` |
| Variable | `CLOUDFRONT_DOMAIN` | `dxxxx.cloudfront.net` (si está, el smoke test pasa por CloudFront) |

El security group debe permitir SSH desde los runners de GitHub. En AWS Academy
lo más simple es abrir el 22 con llave (no contraseña) mientras dure la
evaluación, o ejecutar el deploy desde un runner propio.

## 7. Verificar

El dominio se calcula con la IP elástica: cambia los puntos por guiones y agrega
`.sslip.io` (por ejemplo, `3.85.10.20` → `3-85-10-20.sslip.io`). Caddy emite el
certificado la primera vez; puede tardar unos segundos.

```bash
docker compose logs edge --tail 20   # buscar: certificate obtained successfully

# Health público (DB, SageMaker, cola y LLM por separado)
curl -s https://3-85-10-20.sslip.io/api/health

# HTTP debe redirigir con 308
curl -sI http://3-85-10-20.sslip.io/

# Encolar una campaña
curl -s -X POST https://3-85-10-20.sslip.io/api/campanas/U100000 \
  -H "Content-Type: application/json" \
  -d '{"canal":"email","tono":"cercano"}'

# Consultar el resultado
curl -s https://3-85-10-20.sslip.io/api/campanas/U100000
```

Respuesta esperada de health:

```json
{
  "estado": "ok",
  "checks": {
    "base_datos": {"estado": "ok", "detalle": "PostgreSQL responde", "latencia_ms": 2.1},
    "sagemaker": {"estado": "ok", "detalle": "endpoint ... InService", "latencia_ms": 120.0},
    "cola": {"estado": "ok", "detalle": "0 mensajes en cola", "latencia_ms": 4.3},
    "llm": {"estado": "ok", "detalle": "API de NVIDIA responde", "latencia_ms": 80.0}
  }
}
```

Si el LLM no está disponible, el health queda `degradado` y las campañas se
generan igual con el mensaje de respaldo (`"degradado": true`).

## 8. Costos estimados (us-east-1)

| Recurso | Cálculo | USD/mes |
|---|---|---|
| EC2 t3.medium on-demand | 0,0416 USD/h × 730 h | 30,37 |
| EBS gp3 30 GB | 0,08 USD/GB-mes × 30 | 2,40 |
| Elastic IP asociada | 0,005 USD/h × 730 h | 3,65 |
| S3 (10 GB + requests) | almacenamiento + PUT/GET | 0,50 |
| NVIDIA API (1.000 campañas) | ~1.500 tokens/campaña | 0,30 |
| **Total** | | **~37,22** |

Notas:
- AWS Academy entrega créditos; el costo real puede ser 0 dentro del laboratorio.
- SageMaker se cobra por hora del endpoint si está siempre activo; si se usa
  el modelo local de EP2, el health queda `no_configurado` y no hay costo.
- El bucket lifecycle borra las campañas a los 365 días.

## 9. Troubleshooting

| Síntoma | Causa probable | Solución |
|---|---|---|
| `docker compose pull` falla con `denied` | Imagen privada | `docker login ghcr.io` con un PAT `read:packages` |
| Paquete nuevo en GHCR privado | Los paquetes nuevos nacen privados | GitHub → Packages → `campanas`/`edge` → Package settings → Change visibility → Public |
| `health` con `base_datos: error` | PostgreSQL aún iniciando | Esperar 30 s y reintentar |
| `health` con `cola: error` | RabbitMQ sin memoria | Revisar `docker compose logs rabbitmq` |
| `health` con `llm: no_configurado` | Falta `NVIDIA_API_KEY` | Completar `.env` y `docker compose up -d` |
| `health` con `sagemaker: no_configurado` | Falta endpoint | Configurar `SAGEMAKER_ENDPOINT_NAME` o dejar el fallback local |
| `502` en `/api/campanas` | Worker/API caídos | `docker compose logs campanas campanas-worker` |
| CloudFront responde `502` | El origen no tiene certificado válido o el nombre no coincide | `curl -sI https://<origen>/healthz`; revisar `DOMAIN` y `docker compose logs edge` |
| CloudFront responde `403` con `Acceso directo al origen no permitido` | El secreto del stack y el de `.env` no coinciden | Usar el mismo `ORIGIN_VERIFY_SECRET` en ambos y reiniciar `edge` |
| Todas las peticiones comparten el límite de 10 r/s | `CLOUDFRONT_IPS` vacío: Caddy no confía en `X-Forwarded-For` | Desplegar con `ORIGIN_VERIFY_SECRET` (descarga los rangos) |
| Job `deploy` en *skipped* | `DEPLOY_ENABLED` no es `true` | Es intencional con el lab apagado |
| Certificado no emitido | `DOMAIN` mal escrito, IP elástica no asociada, puerto 80 cerrado o demasiados intentos fallidos | Revisar `docker compose logs edge`, corregir DNS/SG y esperar a que pase el bloqueo de Let's Encrypt |
