# Nexo Recommender EP3 · Vistas, decisiones y riesgos

**Equipo:** 2 · **Curso:** ITY1102 · **Responsable de esta parte:** Esteban Gamboa
**Alcance:** C4 nivel 2, capítulo 6 (tiempo de ejecución), capítulo 7 (despliegue),
capítulos 9 y 11 (decisiones ADR, riesgos y deuda técnica).
Los diagramas están en `docs/arquitectura/*.mmd` (Mermaid) y su versión en imagen en `docs/arquitectura/img-*.png`.

---

## 5.1 C4 Nivel 2 · Contenedores

![C4 nivel 2](arquitectura/img-02-contenedores.png)

Fuente: [`arquitectura/02-contenedores.mmd`](arquitectura/02-contenedores.mmd). Incluye los 11 servicios de `docker-compose.yml`:

| Contenedor | Tecnología | Responsabilidad | Puerto (interno) | Límites |
|---|---|---|---|---|
| `edge` | Caddy 2.10 | Único con puertos publicados. TLS Let's Encrypt para `sslip.io`, origen de CloudFront, exige `X-Origin-Verify`, pone `X-Real-IP`, corta cuerpos > 2 MB | 80, 443 (publicados) | 0,10 CPU · 64 MB |
| `gateway` | Nginx 1.27 | `X-API-Key` (401), rate limiting 10 r/s (429), 1 MB (413), balanceo round-robin, health checks pasivos | 8080 | 0,5 CPU · 64 MB |
| `front` | Python 3.12 + FastAPI | Panel: 4 a 8 productos, lista de reserva, texto del LLM, dashboard | 8000 | 0,25 CPU · 256 MB |
| `dominio`, `dominio2` | Python 3.11 + FastAPI | Predicción (SageMaker con corte de 200 ms y reserva), recomendaciones, RN2 | 8000 | 0,5 CPU · 256 MB c/u |
| `ia` | FastAPI + PyTorch CPU | Modelo local de reserva | 8000 | 0,25 CPU · 256 MB |
| `campanas` | Python 3.12 + FastAPI | Encola campañas, `GET /api/health`, `GET /api/metricas` | 8090 | 0,25 CPU · 256 MB |
| `campanas-worker` | Python 3.12 (misma imagen) | Consume la cola, anonimiza, llama al LLM, modo degradado, exporta a S3 | — | 0,25 CPU · 256 MB |
| `rabbitmq` | RabbitMQ 3.13 | Cola durable `campanas` + DLQ `campanas.dlq` | 5672, 15672 | 0,25 CPU · 256 MB |
| `db` | PostgreSQL 15 | Catálogo, transacciones, clickstream, predicciones, campañas, recomendaciones entregadas | 5432 | 1,0 CPU · 256 MB |
| `carga` | Python + pandas (one-shot) | Carga los CSV tratados en PostgreSQL | — | 0,25 CPU · 128 MB |

Sistemas externos: CloudFront (entrada pública), SageMaker serverless (modelo principal), API de NVIDIA (LLM), S3 (campañas) y CloudWatch Logs.

---

## 6. Vista de tiempo de ejecución

### 6.1 Flujo de entrenamiento

![Entrenamiento](arquitectura/img-06-entrenamiento.png)

1. Desde AWS CloudShell se ejecuta `sagemaker/desplegar.py` (credenciales del Learner Lab, rol `LabRole`).
2. `datos/preparar.py` genera los CSV tratados. Se entrenan **6 variables** (vistas y clics en la categoría, frecuencia de compra, ticket promedio, edad, `acepta_marketing`); se excluyen `num_compras_categoria`, `total_gastado_categoria` y `dias_ultima_compra` porque la etiqueta sale de esas mismas compras (fuga de etiqueta: daban ROC-AUC 1,000).
3. Los CSV `train/` y `validation/` se suben a S3 y se lanza un *training job* con el XGBoost integrado (1.7-1, `ml.m5.large`, `binary:logistic`, métrica `aucpr`).
4. El artefacto `model.tar.gz` queda en S3; se crea el modelo, la configuración **serverless** (2.048 MB, concurrencia 10) y el endpoint `nexo-recomendacion`.
5. Tres invocaciones de prueba (la primera mide el cold start). Resultado de validación: PR-AUC 0,967 contra 0,798 del azar.
6. Se escribe `ENDPOINT_MODELO=nexo-recomendacion` en el `.env` del servidor y se reinician las réplicas del dominio. **No hace falta reconstruir imágenes** para cambiar de modelo.

### 6.2 Flujo de predicción

![Predicción](arquitectura/img-07-prediccion.png)

| Paso | Componente | Qué pasa | Si falla |
|---|---|---|---|
| 1–3 | CloudFront → Caddy | Caddy valida `X-Origin-Verify` y toma la IP real de `X-Forwarded-For` (sólo si viene de rangos de CloudFront) | 403 si se entra directo al origen |
| 4–5 | gateway | Clave, rate limiting, tamaño | 401 / 429 / 413 en JSON |
| 6 | gateway → dominio | Round-robin entre 2 réplicas; una réplica caída sale 10 s del balanceo y se reintenta en la otra | 503 JSON si ninguna responde |
| 7–9 | dominio → SageMaker | `invoke_endpoint` con corte de **200 ms** y 1 intento | Cold start / throttling → **reserva** (`ia`) |
| 10 | dominio → PostgreSQL | Guarda `origen`, `tiempo_ms`, `version_modelo` (los usa `GET /api/metricas`) | 503 |
| 11 | Respuesta | `{probabilidad_compra, origen, latencia_ms, motivo_reserva}` | — |

Medido en AWS: en frío la primera petición sale por `reserva` mientras SageMaker enciende el contenedor; en caliente, `origen: sagemaker` en ~40 ms.

### 6.3 Flujo de la cola (campaña con LLM)

![Campaña con cola](arquitectura/img-08-campana-cola.png)

- La API **no espera al LLM**: publica el job en RabbitMQ (mensaje persistente) y responde `202` con `job_id` en milisegundos.
- El worker toma un job a la vez (`prefetch 1`, ACK manual): perfil y predicciones de PostgreSQL → **anonimización** (hash SHA-256 con sal, edad por rango, sin PII) → NVIDIA (timeout 20 s) → `INSERT` en `campanas` → export a S3 → ACK.
- El front consulta `GET /api/predicciones/{job_id}` cada 2 s, hasta 30 s, a través de su propio servidor: la `X-API-Key` nunca llega al navegador.

### 6.4 Camino de falla

![Camino de falla](arquitectura/img-09-camino-falla.png)

| Falla | Detección | Respuesta del sistema | Qué ve el usuario |
|---|---|---|---|
| LLM con 429 / 5xx / timeout | Respuesta HTTP o timeout de 20 s | Hasta 3 reintentos con backoff exponencial (respeta `Retry-After`), tope 30 s | Espera; si se agota, modo degradado |
| LLM con 401 / 403 | Código HTTP | **Sin reintento** (no gasta cuota) → campaña de respaldo `degradado=true` | Aviso "Modo degradado"; recomendaciones visibles |
| Worker lanza excepción | `except` en `_on_message` | Reencola con `x-retry+1`; al 3.er fallo va a `campanas.dlq` | Mensaje no llega a tiempo → modo degradado |
| RabbitMQ caído | `publish` falla | La API procesa el job **en línea** (`procesado_en_linea`) | Igual recibe la campaña |
| SageMaker sin respuesta en 200 ms | `ReadTimeoutError` | Reserva local (`ia`), `origen: reserva` | Predicción normal, chip "Modelo de respaldo" |
| SageMaker **y** reserva caídos | Error de ambos | `503 {"detail": ...}` | Lista de reserva (más vendidos) |
| Recomendador personalizado falla o < 4 productos | 503 / lista corta | Lista de reserva en memoria del front (5 min) | Aviso "Lista de reserva" |

Todo queda medido en `GET /api/metricas`: `modo_degradado.activo` y `componentes`, `errores.sagemaker_fallas_con_reserva`, `errores.campanas_degradadas`, `errores.jobs_en_dlq` y `recomendaciones.proporcion_lista_reserva`.

---

## 7. Vista de despliegue

![Despliegue](arquitectura/img-05-despliegue.png)

### 7.1 Infraestructura

| Elemento | Configuración |
|---|---|
| Región | `us-east-1` (AWS Academy Learner Lab) |
| Cómputo | EC2 `t3.medium` (2 vCPU, 4 GB), Amazon Linux 2023, IP elástica, `LabInstanceProfile` (sin access keys) |
| Security group | 80 abierto (Let's Encrypt y redirección), 443 abierto o **sólo CloudFront** (`HttpsSoloDesdeCloudFront=true`), 22 restringido |
| Entrada pública | CloudFront (`infra/cloudfront.yaml`) → origen `3-215-113-161.sslip.io` por HTTPS |
| Modelo | Endpoint SageMaker serverless `nexo-recomendacion` |
| Logs | CloudWatch Logs `/ity1102/proyecto` (driver `awslogs`) |
| Imágenes | GHCR (`ghcr.io/ealejandro23/*`, `ghcr.io/franalarcon24/gateway`) |

### 7.2 Orquestación con Docker Compose

- Una red bridge `nexo-network`; **sólo `edge` publica puertos** (80/443). El resto usa `expose`.
- `depends_on` con `condition: service_healthy` arma el orden de arranque: `db`/`rabbitmq` → `campanas`, `dominio` → `gateway` → `edge`.
- Cada servicio tiene `healthcheck`, `restart: unless-stopped` y límites de CPU y memoria (tabla 5.1). La suma de límites de CPU (4,1) supera los 2 vCPU a propósito: son techos, no reservas.
- Los secretos viven en `/opt/nexo/.env` (permisos `600`); el repositorio sólo tiene `.env.example`.
- Volúmenes: `db-data`, `rabbitmq-data` y `caddy-data`/`caddy-config` (el certificado sobrevive a reinicios; sin ellos Let's Encrypt limitaría las emisiones).
- `BACKEND_IMAGE_TAG` fija la versión de las imágenes de este repo (`sha-<commit>` en cada despliegue) sin tocar las de gateway/front/ia.

### 7.3 Caddy como origen de CloudFront

| Problema | Solución |
|---|---|
| CloudFront no acepta una IP como origen y exige certificado público | `sslip.io` da un nombre DNS para la IP; Caddy obtiene el certificado de Let's Encrypt para ese nombre |
| Cualquiera podría saltarse CloudFront entrando a la IP | CloudFront envía `X-Origin-Verify: <secreto>`; Caddy responde **403** si falta (`ORIGIN_VERIFY_SECRET`). Opcional: SG del 443 sólo con la lista de prefijos de CloudFront |
| Detrás de CloudFront todas las peticiones tendrían la IP del borde y compartirían el rate limit | Caddy confía en `X-Forwarded-For` **sólo** desde los rangos `CLOUDFRONT_ORIGIN_FACING` (`trusted_proxies`) y envía `X-Real-IP` con la IP real al gateway |
| CloudFront guarda 10 s los errores | `ErrorCachingMinTTL: 0` en 4xx/5xx: el modo degradado no se ve más tiempo del real |
| Contenido dinámico | `CachingDisabled`; se reenvían `X-API-Key`, query strings y cookies; **no** el `Host` |

### 7.4 Gateway

Nginx enruta por prefijo (`/api/predict` → dominio, `/api/campanas`, `/api/predicciones/{id}` y `/api/metricas` → campanas, `/` → front), valida `X-API-Key` (no la reenvía), aplica rate limiting por IP real y balancea las réplicas con `max_fails=1 fail_timeout=10s`, `proxy_next_upstream error timeout` y `resolve` (DNS de Docker cada 5 s).

### 7.5 Pipeline

| Etapa | Job | Cuándo | Qué hace |
|---|---|---|---|
| 1. Test | `test-campanas` | PR, push, tag | 38 tests del worker, la API y `/api/metricas`; las consultas SQL se prueban contra un **PostgreSQL real** (servicio del job) |
| | `test-datos` | PR, push, tag | Tratamiento de datos |
| | `test-infra` | PR, push, tag | `caddy validate`, Caddy real responde 403 sin cabecera y 200 con ella, `docker compose config`, `cfn-lint`, sintaxis de scripts |
| 2. Build | `build` (matriz) | push a `main` y tag `ep3` | `backend`, `campanas`, `edge`, `dominio` en `linux/amd64`, tags `sha-<commit>`, `latest` y `ep3` (desde el commit del tag) |
| 3. Deploy | `deploy` | push a `main` con `DEPLOY_ENABLED=true` | SSH a la EC2: copia `docker-compose.yml`, cambia `BACKEND_IMAGE_TAG=sha-<commit>`, `compose pull` y `up -d` (sin la carga one-shot) |
| 4. Smoke | `deploy` | después del deploy | `/api/health` en `ok`/`degradado` (vía CloudFront si existe), `/api/metricas` sin clave = 401 y con clave = 200; **rollback** automático si falla |

Ninguna etapa avanza si la anterior falla (`needs`). El `.env` del servidor no se genera ni se lee desde el pipeline.

---

## 9. Decisiones de arquitectura (ADR)

Formato: contexto · decisión · alternativas · consecuencias · diferencia con EP2.

### Resumen de cambios respecto de la EP2

| Tema | Diseño EP2 | EP3 implementado | ADR |
|---|---|---|---|
| Modelo | PyTorch en contenedor; recomendaciones **precalculadas** semanalmente en DynamoDB (ADR-1 EP2) | XGBoost en **SageMaker serverless** en línea, corte de 200 ms y reserva local | ADR-01 |
| Cómputo | **Serverless** (Lambda, Fargate, DynamoDB) (ADR-3 EP2) | Una **EC2** con Docker Compose | ADR-02 |
| Campañas / LLM | No existía | Worker asíncrono con RabbitMQ + NVIDIA | ADR-03, ADR-04 |
| Entrada | API Gateway de AWS (objetivo) / Nginx :8080 sin TLS (real EP2) | CloudFront → Caddy (TLS) → Nginx | ADR-05 |
| Seguridad del API | Sin autenticación | `X-API-Key`, rate limiting, 413, origen protegido | ADR-05, ADR-06 |
| CI/CD | Build y re-etiquetado de `:latest` como `:ep2`; sin despliegue | Test → build (tags inmutables) → deploy → smoke + rollback | ADR-07 |
| Observabilidad | CloudWatch p95 (propuesto) | CloudWatch Logs + `GET /api/metricas` desde PostgreSQL | ADR-08 |
| Región | us-east-1 con cifrado y minimización (ADR-2 EP2) | **Se mantiene** + anonimización antes del LLM | ADR-04 |

### ADR-01 · Modelo en SageMaker serverless con reserva local

- **Estado:** aceptada (reemplaza ADR-1 de EP2).
- **Contexto:** la EP3 exige servir el modelo en un servicio administrado. El tráfico es bajo e irregular; un endpoint con instancia fija cobra 24/7. Los endpoints serverless tienen cold start (~1 s).
- **Decisión:** endpoint **serverless** (2.048 MB, concurrencia 10). El dominio lo invoca con corte de **200 ms** y 1 intento; si no responde, usa el modelo local `ia`. La respuesta y la tabla `predicciones` guardan el `origen`.
- **Alternativas:** endpoint en tiempo real `ml.t2.medium` (sin cold start, costo fijo); precalcular propensiones de noche (latencia mínima, datos de hasta 24 h); sólo modelo local (sin servicio administrado).
- **Consecuencias:** (+) costo por invocación, cero en reposo; el cliente nunca recibe error por cold start. (−) dos modelos distintos pueden dar resultados distintos para la misma consulta (ver D2); la primera petición tras inactividad sale por la reserva.
- **Diferencia con EP2:** EP2 proponía recomendaciones precalculadas semanales en DynamoDB. Se pasó a inferencia en línea porque el enunciado pide el endpoint de SageMaker y porque la propensión por categoría depende de la navegación reciente. Las precalculadas quedan como mejora para cumplir el p95 (R3).

### ADR-02 · Cómputo en una EC2 con Docker Compose

- **Estado:** aceptada (reemplaza ADR-3 de EP2).
- **Contexto:** AWS Academy limita servicios y permisos (rol `LabRole`, sin IAM propio), las sesiones duran 4 h, y el sistema ya era un conjunto de contenedores en EP2.
- **Decisión:** una EC2 `t3.medium` con IP elástica ejecuta los 11 contenedores con Docker Compose; las imágenes salen de GHCR.
- **Alternativas:** ECS Fargate (sin servidores, pero más configuración de red y costo por tarea); Lambda + API Gateway (reescritura y cold starts); EKS (excesivo).
- **Consecuencias:** (+) mismo `docker-compose.yml` en local y en AWS, despliegue en minutos, costo fijo bajo (~37 USD/mes). (−) **un solo punto de falla** (R2); escalar es vertical; las réplicas del dominio comparten host.
- **Diferencia con EP2:** EP2 elegía serverless por costo variable; en la práctica el laboratorio y el plazo favorecieron Compose. Fargate queda como siguiente paso natural (las imágenes ya son compatibles).

### ADR-03 · Campañas asíncronas con RabbitMQ y worker

- **Estado:** aceptada (nueva).
- **Contexto:** el LLM tarda de 2 a 20 s y puede fallar (429, 403, EOL con 410). Llamarlo dentro de la petición HTTP bloquearía workers de la API y superaría los timeouts de CloudFront/Caddy.
- **Decisión:** `POST /api/campanas/{usuario}` publica un job persistente y responde `202` con `job_id`; un worker con `prefetch 1` lo procesa; 3 reintentos y luego DLQ; si la cola cae, la API procesa en línea.
- **Alternativas:** llamada síncrona; Amazon SQS (no disponible con todos los permisos en el lab, y no corre en local); Celery + Redis.
- **Consecuencias:** (+) la API responde en milisegundos y aguanta picos; ningún job se pierde. (−) el front hace *polling*; un componente más que operar (RabbitMQ de un solo nodo, R10).
- **Diferencia con EP2:** no existía en EP2.

### ADR-04 · LLM externo (NVIDIA) con anonimización y modo degradado

- **Estado:** aceptada.
- **Contexto:** el texto de las campañas se genera con un LLM externo; los datos del cliente son personales y quedan en us-east-1 (ADR-2 EP2).
- **Decisión:** API de NVIDIA con `nemotron-3.5-lightning-30b-a3b` (razonamiento desactivado). Antes de enviar: hash del usuario con sal, edad por rango, sin nombre, correo, RUT ni dirección. Timeout 20 s, 3 reintentos con backoff, 401/403 sin reintento. Si se agota, campaña de respaldo determinista con `degradado=true`.
- **Alternativas:** Amazon Bedrock (no habilitado en el lab); modelo propio en SageMaker (costo GPU); plantillas sin LLM.
- **Consecuencias:** (+) la campaña siempre sale; el LLM nunca recibe datos identificables. (−) dependencia de un proveedor que ya retiró un modelo (Llama 3.1 → 410) (R5).

### ADR-05 · Borde: CloudFront → Caddy (TLS automático con sslip.io)

- **Estado:** aceptada.
- **Contexto:** se necesita HTTPS con certificado válido sin comprar dominio, y CloudFront como entrada pública. CloudFront no acepta IPs como origen.
- **Decisión:** Caddy en el contenedor `edge` obtiene el certificado de Let's Encrypt para `<ip-con-guiones>.sslip.io` y es el **origen de CloudFront** por HTTPS. CloudFront agrega `X-Origin-Verify`; Caddy rechaza con 403 lo que no la trae y confía en `X-Forwarded-For` sólo desde los rangos de CloudFront. Sin caché (contenido dinámico) y sin caché de errores.
- **Alternativas:** ALB + ACM (requiere dominio propio para el certificado y cuesta ~16 USD/mes); Nginx + certbot (renovación manual); exponer el gateway en :8080 sin TLS (EP2).
- **Consecuencias:** (+) TLS de extremo a extremo, renovación automática, origen protegido, borde de CloudFront en Santiago. (−) depende de sslip.io y de los límites de Let's Encrypt (R7); si cambia la IP elástica hay que actualizar el stack de CloudFront.
- **Diferencia con EP2:** EP2 proponía API Gateway de AWS como entrada; en la práctica publicaba Nginx en el 8080 sin cifrado.

### ADR-06 · Gateway Nginx con clave, rate limiting y balanceo

- **Estado:** aceptada (continúa el patrón API Gateway de EP2).
- **Decisión:** toda la API pasa por Nginx (incluido `/api/campanas`, que antes Caddy enviaba directo sin validar la clave). La clave se genera al arrancar desde `API_KEY` y, si falta, el gateway no arranca (*fail closed*).
- **Consecuencias:** (+) un único lugar para seguridad y límites; probado en CI (401/429/413/rutas). (−) la clave es compartida, no por usuario (R8).

### ADR-07 · Pipeline con despliegue automático e imágenes inmutables

- **Estado:** aceptada (corrige la retroalimentación de EP2).
- **Contexto:** en EP2 `:ep2` se obtenía re-etiquetando `:latest`, que podía venir de otro commit, y no había despliegue.
- **Decisión:** test → build → deploy → smoke test. Las imágenes llevan `sha-<commit>`; el deploy fija ese tag por SSH, deja el `.env` del servidor intacto y vuelve a la versión anterior si el smoke test falla. `:ep3` se construye desde el commit del tag. `DEPLOY_ENABLED` permite dejar `main` en verde con el laboratorio apagado.
- **Alternativas:** AWS CodeDeploy / SSM Run Command (credenciales temporales de Academy que vencen cada 4 h); despliegue manual.
- **Consecuencias:** (+) trazabilidad commit → imagen → despliegue y rollback en segundos. (−) requiere el puerto 22 accesible desde los runners de GitHub (R8).

### ADR-08 · Métricas operativas desde PostgreSQL (`GET /api/metricas`)

- **Estado:** aceptada.
- **Contexto:** los contadores del dashboard vivían en memoria del front y se perdían al reiniciar; CloudWatch no conoce reglas del negocio (lista de reserva, campañas degradadas).
- **Decisión:** el servicio `campanas` calcula las métricas con SQL sobre `predicciones` (con `origen`), `campanas` y `recomendaciones_entregadas` (que reporta el front), más el health de cada dependencia y el estado de la cola/DLQ. Caché de 10 s.
- **Consecuencias:** (+) persistente, un solo endpoint para la defensa y el dashboard; p50/p95 con `percentile_cont`. (−) `tiempo_ms` mide la latencia del modelo en el dominio, no la de punta a punta (D3).

---

## 11. Riesgos y deuda técnica

### 11.1 Riesgos

| ID | Riesgo | Prob. | Impacto | Mitigación actual | Acción pendiente |
|---|---|---|---|---|---|
| R1 | El Learner Lab se apaga (sesiones de 4 h) y la EC2 se detiene | Alta | Alto | IP elástica, `restart: unless-stopped`, `DEPLOY_ENABLED` | Encender el lab y hacer una predicción de calentamiento antes de la demo |
| R2 | **Un solo host**: si la EC2 cae, cae todo | Media | Alto | Réplicas del dominio, health checks | ECS Fargate o un ASG con 2 instancias detrás de un ALB |
| R3 | **p95 < 200 ms no se cumple** (380 ms medido con Locust desde Chile; ~150 ms son red) | Alta | Medio | Índices, pool de conexiones, más CPU a la base | Precalcular propensiones de noche o desplegar en `sa-east-1` |
| R4 | Cold start de SageMaker tras inactividad | Alta | Bajo | Reserva en 200 ms (el cliente no ve error) | *Provisioned concurrency* en horario comercial |
| R5 | El proveedor del LLM cambia o retira modelos, o rechaza la clave (403 en la verificación) | Media | Medio | Modo degradado, validación del modelo en `/api/health` | Proveedor alternativo configurable |
| R6 | Datos personales en us-east-1 (Ley 19.628 y Ley 21.719) | Media | Alto | Minimización, cifrado, anonimización antes del LLM, RN2 | Revisión legal antes de producción real |
| R7 | sslip.io o los límites de Let's Encrypt fallan | Baja | Alto | Volumen `caddy-data` conserva el certificado | Dominio propio + ACM |
| R8 | Secretos y accesos: clave API compartida, `.env` en el servidor, SSH abierto para el pipeline | Media | Alto | `.env` 600, gateway *fail closed*, llave SSH sólo en GitHub Secrets | Secrets Manager, claves por cliente, deploy por SSM |
| R9 | Rate limiting por IP: clientes detrás de un NAT comparten cupo | Media | Bajo | Ráfaga de 20 | Límite por clave |
| R10 | RabbitMQ de un nodo; la DLQ no se reprocesa sola | Baja | Medio | Volumen persistente, DLQ visible en `/api/metricas` | Script de reprocesamiento o Amazon MQ |

### 11.2 Deuda técnica

| ID | Deuda | Por qué existe | Costo de no pagarla | Cómo pagarla |
|---|---|---|---|---|
| D1 | El dominio sobrescribe la probabilidad con reglas fijas (pisos de 0,75/0,85/0,90 si ya compró) | Calibración pobre del modelo de EP2 | Las métricas del modelo no reflejan lo que ve el usuario | Recalibrar (Platt/isotónica) y quitar las reglas |
| D2 | Dos modelos distintos: XGBoost (6 variables) en SageMaker y PyTorch (9 variables, con las de fuga) en la reserva | La reserva viene de EP2 | Resultados distintos según el `origen` | Reentrenar la reserva con las mismas 6 variables (o servir el mismo XGBoost localmente) |
| D3 | `tiempo_ms` es la latencia del modelo, no la de punta a punta | El dominio sólo mide su llamada | El p95 de `/api/metricas` es menor que el de Locust | Medir en el gateway (`$request_time`) y exponerlo |
| D4 | Esquema sin migraciones: tablas creadas por `carga`, `campanas` y `dominio` (`ADD COLUMN IF NOT EXISTS`) | Cada servicio se desarrolló por separado | Cambios de esquema frágiles | Alembic en un único servicio dueño del esquema |
| D5 | Healthcheck del worker deshabilitado | No expone HTTP | Un worker colgado no se reinicia solo | Archivo de latido o `consumidores = 0` como alarma |
| D6 | La imagen `ia` se construye en otro repositorio y se etiqueta a mano | Repositorios separados por integrante | Versión de la reserva no trazable desde este pipeline | Incluirla en la matriz de build |
| D7 | Contadores del dashboard del front en memoria | Primera versión del dashboard | Se pierden al reiniciar | Leer `GET /api/metricas` (ya persistente) |
| D8 | Sin pruebas de punta a punta automatizadas | Tiempo | Regresiones de integración | Locust/pytest contra el entorno tras el smoke test |

---

## Pantallazos

**Pantallazo 4 · Workflow en verde.** GitHub → *Actions* → último run de `CI/CD Pipeline - Backend Nexus EP3` sobre `main`, con los jobs `test-campanas`, `test-datos`, `test-infra`, `Imagen backend/campanas/edge/dominio` y `Desplegar en EC2` en verde (y el resumen del despliegue con la URL y el estado).

**Pantallazo 6 · Modo degradado con el LLM caído.** En el servidor:

```bash
cd /opt/nexo
cp .env .env.bak
sed -i 's/^NVIDIA_API_KEY=.*/NVIDIA_API_KEY=clave-invalida/' .env
docker compose up -d campanas campanas-worker
```

Luego, en el front (por la URL de CloudFront) elegir un cliente y predecir: debe verse el aviso **Modo degradado** con las recomendaciones visibles. Capturar también:

```bash
curl -s -H "X-API-Key: $API_KEY" https://<cloudfront>/api/metricas | jq '.modo_degradado, .errores'
# modo_degradado.activo = true, componentes = ["llm"]
```

Restaurar: `mv .env.bak .env && docker compose up -d campanas campanas-worker`.
