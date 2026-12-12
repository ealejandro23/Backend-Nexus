# Nexo · Documentación arquitectónica arc42 · EFT

**Caso 1 · Nexus Retail · Equipo 2** · ITY1102 Arquitectura de Sistemas de Inteligencia Artificial · Sección 001D
**Integrantes:** Francisca Alarcón · Esteban Gamboa · Benjamín Trujillo · 13-12-2026

## Mapa del documento

| Apartado del instrumento | Capítulo arc42 | Dónde | IE |
|---|---|---|---|
| 1.1 Introducción y objetivos | 1 · Introducción y metas | Cap. 1 | IE1, IE2 |
| 1.1 c Restricciones | 2 · Restricciones | Cap. 2 | IE1 |
| 1.2 Contexto y alcance | 3 · Contexto y alcance (C4 nivel 1) | Cap. 3 | IE9 |
| 1.3 Estrategia de solución | 4 · Estrategia de solución | Cap. 4 | IE11, IE2 |
| 1.4 Bloques de construcción | 5 · Vista de bloques (C4 niveles 2, 3 y 4) | Cap. 5 | IE9 |
| 1.5 a Flujos | 6 · Vista de ejecución | Cap. 6 | IE17 |
| 1.5 b, c Infraestructura y CI/CD | 7 · Vista de despliegue | Cap. 7 | IE13, IE7 |
| 1.6 Recursos y conceptos | 8 · Conceptos transversales | Cap. 8 | IE4, IE9, IE15 |
| 1.7 a Decisiones | 9 · Decisiones (ADR) | Cap. 9 | IE11 |
| 1.7 b Calidad | 10 · Requisitos de calidad | Cap. 10 | IE2 |
| 1.8 Integración y resultados | 8.4 SageMaker y 8.5 integración | Cap. 8 | IE19, IE21 |
| 1.9 a Riesgos | 11 · Riesgos y deuda técnica | Cap. 11 | IE23 |
| — | 12 · Glosario | Cap. 12 | — |
| Informe de testing | Anexo E | Anexo E | IE23 |
| Informe de mejora empresarial | Anexo F | Anexo F | IE2, IE18 |
| 1.9 b Referencias | Anexo A | Anexo A | — |

---

## 1. Introducción y metas

**El caso.** Nexus Retail vende tecnología en una tienda Shopify Plus. Hoy todos los clientes ven la misma vitrina de más vendidos y reciben las mismas campañas, y la conversión es de **1,5 %**. La meta de la empresa es **3,5 % en 12 meses**, con un ticket de 2,0 productos por pedido.

**Objetivos del sistema de IA (Nexo).**

| # | Objetivo | Cómo se mide |
|---|---|---|
| O1 | Mostrar a cada cliente entre 4 y 8 productos con probabilidad de compra (RF1) | Recomendaciones entregadas y proporción con lista de reserva (`/api/metricas`) |
| O2 | Responder rápido para no afectar la tienda (RNF1: p95 < 200 ms en `POST /api/predict`) | p50/p95 medidos en el servicio y por HTTPS (anexo E) |
| O3 | Redactar la campaña de cada cliente con un LLM, sin que el LLM decida ni reciba datos personales (RNF7) | Campañas entregadas y en modo degradado |
| O4 | Seguir funcionando cuando falla una pieza (RNF3) | Proporción de respuestas con reserva y modo degradado |

**Coherencia con los objetivos de la empresa.** O1 ataca directamente la conversión: recomendaciones por cliente en vez de una vitrina única. O3 reduce el trabajo manual de marketing. O2 y O4 protegen la experiencia de compra, porque una tienda lenta o caída pierde más ventas de las que la recomendación gana.

**Interesados.**

| Interesado | Qué espera |
|---|---|
| Equipo de marketing | Listas y campañas por cliente, con control humano antes de enviar |
| Gerencia de e-commerce | Subir la conversión y ver el impacto en el dashboard y en `/metricas` |
| Clientes de la tienda | Recomendaciones útiles, sin uso de su historial si no dieron consentimiento (RN2) |
| Equipo de TI | Un sistema que se despliega solo, se monitorea y se puede explicar |

---

## 2. Restricciones

| Tipo | Restricción | Consecuencia en el diseño |
|---|---|---|
| Técnica | AWS Academy Learner Lab: solo `us-east-1`, rol `LabRole`, sin crear roles IAM, sesiones de 4 horas que apagan la EC2 | Todo usa `LabInstanceProfile`; la EC2 se enciende antes de cada demo |
| Técnica | El Learner Lab **rechaza CloudFront** (`AccessDenied` en `cloudfront:CreateDistribution`) | HTTPS público por API Gateway HTTP API (plan B del enunciado, ADR-07) |
| Técnica | La red de Duoc bloquea `sslip.io` | Se entra por la URL de API Gateway; Caddy con `sslip.io` queda como origen |
| Organizacional | Equipo de 3 personas, gitflow `feat/` → `dev` → `main`, un semestre | Servicios pequeños, un repositorio por pieza, pipeline por repositorio |
| Normativa | Ley 19.628 de protección de datos; RN2: perfilar exige consentimiento | Solo se personaliza con `acepta_marketing = 1`; al LLM va un seudónimo (`u_<hash>`) |
| Presupuesto | Crédito del Learner Lab de cada integrante, sin recarga | Endpoint serverless (sin costo en reposo), EC2 detenida fuera de uso |

---

## 3. Contexto y alcance

![Figura 1 · C4 nivel 1 · Contexto](../c4/png/nivel1-contexto.png)

Nexo es una caja para sus usuarios. El **equipo de marketing** consulta recomendaciones y pide campañas; la **gerencia de e-commerce** revisa el dashboard y las métricas. Nexo usa dos sistemas externos: la **API de NVIDIA**, que redacta el texto de la campaña, y los **datos de Nexus Retail** (productos, clientes, transacciones y clickstream), que se cargan y se usan para entrenar. AWS no aparece aquí: es dónde corre el sistema, y se muestra en el capítulo 7.

**Interfaces externas.**

| Interfaz | Dirección | Protocolo |
|---|---|---|
| `https://5irb8nh556.execute-api.us-east-1.amazonaws.com` (front, `/docs`, `/api/...`) | Usuarios → Nexo | HTTPS, `X-API-Key` en `/api/...` |
| API de NVIDIA (`integrate.api.nvidia.com`) | Nexo → NVIDIA | HTTPS/JSON |
| CSV del caso | Datos → Nexo | Carga con `carga/cargar.py` y `datos/preparar.py` |

**Flujo general de datos.** Los CSV se limpian y se cargan en PostgreSQL. Con ellos se entrena el modelo en SageMaker. En línea, cada predicción lee las variables del cliente en PostgreSQL, invoca el endpoint y guarda el resultado. Las campañas pasan por RabbitMQ al worker, que anonimiza y llama al LLM.

---

## 4. Estrategia de solución

**Arquitectura elegida.** Microservicios en contenedores con Docker Compose sobre una EC2, detrás de un borde TLS (Caddy) y un API gateway (Nginx). El modelo propio corre en un **endpoint serverless de SageMaker** y el LLM se llama de forma **asíncrona** por una cola.

**Tecnologías.** Python 3.11/3.12 con FastAPI · Nginx 1.27 · Caddy 2.10 · PostgreSQL 15 · RabbitMQ 3.13 · XGBoost 1.7-1 en SageMaker · PyTorch (modelo local de reserva) · GitHub Actions + GHCR · CloudWatch.

**Patrones.** API gateway · cola y worker · fallback (reserva) · modo degradado · réplicas con balanceo round-robin · pool de conexiones · health checks. Su efectividad medida está en el capítulo 9.

**Cumplimiento de los principios de diseño.**

| Principio | Grado | Evidencia medida | Alternativa descartada y su impacto |
|---|---|---|---|
| Escalabilidad | Alto | 2 réplicas del dominio; endpoint con concurrencia 10; **15,5 req/s con 0 errores** en 3 minutos por HTTPS; p95 en el servicio de 70,5 ms | ECS con autoescalado: más elástico, pero el Learner Lab lo limita y cuesta más; para el volumen del caso, Compose alcanza |
| Flexibilidad | Alto | Versión de imagen por servicio (`GATEWAY_IMAGE_TAG`, `FRONT_IMAGE_TAG`, `BACKEND_IMAGE_TAG`); configuración por `.env` (`TIMEOUT_MODELO_MS`, `RATE_LIMIT`, `ENDPOINT_MODELO`) | Un monolito: un solo despliegue, pero un cambio en el front obliga a redesplegar todo |
| Seguridad | Alto | 401 sin clave, 429 sobre 10 r/s, 413 sobre 1 MB, 422 en entrada inválida; HTTPS de punta a punta; seudonimización antes del LLM | Autenticación en cada servicio: más código repetido y más superficie de error |
| Observabilidad | Alto | CloudWatch (logs por `id`, dashboard `proyecto-ep3`, alarmas), `GET /api/metricas` y vista `/metricas` | Solo logs de Docker: sin métricas del endpoint ni historial |
| Confiabilidad | Alto | Si SageMaker no responde en 200 ms, responde la reserva: **3,2 %** de las predicciones en la ventana medida, sin errores para el cliente; LLM caído → texto genérico | Esperar siempre a SageMaker: el cold start (~6 s) haría fallar el RNF1 |

---

## 5. Vista de bloques

### 5.1 Nivel 2 · Contenedores

![Figura 2 · C4 nivel 2 · Contenedores](../c4/png/nivel2-contenedores.png)

Todo lo que corre: los servicios de `docker-compose.yml` (borde, gateway, front, dominio ×2, modelo de respaldo, campañas, worker, cola y base de datos), el endpoint de SageMaker, el bucket S3 y la entrada HTTPS por API Gateway. La carga de datos (`carga`) es un contenedor que se ejecuta una vez y termina.

### 5.2 Nivel 3 · Componentes del microservicio de dominio e IA

![Figura 3 · C4 nivel 3 · Componentes](../c4/png/nivel3-componentes.png)

En nuestro sistema, el contenedor que hace de "microservicio de IA" es `dominio`: calcula las variables, invoca SageMaker y aplica la reserva. El contenedor `ia` es el modelo local de respaldo.

### 5.3 Nivel 4 · Código del motor de predicción con reserva

![Figura 4 · C4 nivel 4 · Código](../c4/png/nivel4-codigo.png)

Solo el núcleo del componente "Motor de predicción con reserva" (`dominio/app.py`): `predecir_modelo` invoca `_invocar_sagemaker` con `read_timeout` de 0,2 s y un solo intento; si falla, llama al modelo local. Devuelve el origen (`sagemaker` o `reserva`), la latencia y el motivo.

**Trazabilidad entre niveles.** Los nombres son los mismos en los cuatro niveles y en el despliegue: «Microservicio de dominio e IA (dominio)», «Modelo de respaldo (ia)», «Endpoint nexo-recomendacion», «Base de datos (db)». Los `.drawio` están en `docs/c4/` y `docs/bpmn/` (repositorio Backend-Nexus).

---

## 6. Vista de ejecución

### 6.1 Entrenamiento

![Figura 5 · Flujo de entrenamiento](../arquitectura/img-06-entrenamiento.png)

`datos/preparar.py` perfila, limpia e integra los CSV (13.883 registros cliente-categoría). `sagemaker/desplegar.py`, ejecutado en CloudShell, separa 11.106 de entrenamiento y 2.777 de validación (estratificado, semilla 42), los sube a S3, entrena con el XGBoost integrado de SageMaker y crea o actualiza el endpoint serverless.

### 6.2 Predicción (síncrona) y su camino de falla

![Figura 6 · Flujo de predicción](../arquitectura/img-07-prediccion.png)

1. El cliente llama a `POST /api/predict` con `X-API-Key`. El gateway valida la clave (401), el límite (429) y el tamaño (413).
2. El dominio valida la entrada (422), calcula las 6 variables en PostgreSQL e invoca el endpoint con un **timeout de 200 ms**.
3. **Camino de falla:** si SageMaker no responde a tiempo (cold start, throttling o error), el dominio usa el modelo local y responde `origen: "reserva"` con el motivo. El cliente nunca recibe un error.
4. Se guarda la predicción con su origen y su latencia, y se registra un log con su `id` en CloudWatch.

![Figura 7 · Camino de falla](../arquitectura/img-09-camino-falla.png)

### 6.3 Consumo de APIs: campaña (asíncrona)

![Figura 8 · Campaña por la cola](../arquitectura/img-08-campana-cola.png)

`POST /api/campanas/{usuario}` responde **202** con un `job_id`. El worker toma el job de RabbitMQ, seudonimiza al cliente, llama al LLM con timeout y reintentos, y guarda el texto. El front consulta `GET /api/predicciones/{job_id}` hasta que llega. Si el LLM falla, la campaña queda con `degradado: true` y un texto genérico, y el front lo informa.

---

## 7. Vista de despliegue

![Figura 9 · Diagrama de despliegue con dimensionamiento](../c4/png/despliegue.png)

**Orquestación, entrada y balanceo.**

| Herramienta | Rol | Por qué |
|---|---|---|
| Docker Compose | Orquestación en la EC2: límites de CPU y memoria, health checks, `restart: unless-stopped`, red interna | Suficiente para una EC2; sin el costo ni la complejidad de ECS o Kubernetes |
| API Gateway HTTP API | Entrada HTTPS pública (plan B de CloudFront) | El Learner Lab rechaza CloudFront y la red de Duoc bloquea `sslip.io` |
| Caddy | Borde TLS en la EC2 (Let's Encrypt sobre `sslip.io`), HTTP → 308, cuerpo máximo de 2 MB | Cifra el tramo API Gateway → EC2 |
| Nginx (gateway) | Clave, rate limiting, tamaño, rutas y **balanceo round-robin** entre `dominio` y `dominio2`, con reintento en la otra réplica | Un solo punto de control de seguridad |

**Diferencia con el diseño de EP2.** En EP2 el gateway publicaba el puerto 8080 y no había borde TLS, endpoint ni cola. Hoy la entrada es HTTPS (API Gateway → Caddy), el modelo está en SageMaker y las campañas van por RabbitMQ.

**Estrategia de disponibilidad.** Dos réplicas del dominio con health check pasivo (`max_fails=1`, `fail_timeout=10s`); health checks de Docker en cada contenedor; reserva cuando SageMaker no responde; modo degradado cuando el LLM falla; alarmas de CloudWatch. El punto único de falla es la EC2 (capítulo 11).

**Pipeline CI/CD (los tres repositorios).**

| Etapa | Qué hace |
|---|---|
| test | Pruebas automatizadas (anexo E). Si una falla, no se publica nada |
| build | Construye y publica la imagen en GHCR con tag `sha-<commit>` (y `:eft` con el tag `eft`) |
| deploy | Se conecta por SSH a la EC2, cambia solo la versión de su servicio en el `.env` y hace `docker compose pull` + `up -d`. Después ejecuta un smoke test por la URL HTTPS: `/api/health` 200, predicción 401/200 y `/api/metricas` 401/200 |

**Despliegue y reentrenamiento del modelo.** El modelo se entrena y despliega con `sagemaker/desplegar.py` desde CloudShell. Al reentrenar, `update_endpoint` cambia la configuración sin cortar el servicio: el endpoint sigue respondiendo con el modelo anterior hasta quedar `InService`.

---

## 8. Conceptos transversales

### 8.1 Recursos según el modelo: CPU, no GPU

El modelo es un XGBoost con 6 variables y 200 árboles de profundidad 3. Se entrena en minutos en una `ml.m5.large` (CPU) y en el endpoint responde en milisegundos (~40 ms de extremo a extremo en el dominio). Una GPU no reduce esa latencia, porque el tiempo lo dominan la red y la carga del contenedor, y cuesta varias veces más. Se necesitaría GPU si el caso pasara a un modelo profundo (por ejemplo, embeddings de imágenes de productos) o a millones de predicciones por minuto.

### 8.2 Dimensionamiento y costos (us-east-1)

| Servicio | Configuración | Cálculo | USD/mes |
|---|---|---|---|
| EC2 | t3.medium, 2 vCPU, 4 GiB | 730 h × 0,0416 | 30,37 |
| IPv4 pública (IP elástica) | 1 | 730 h × 0,005 | 3,65 |
| Disco gp3 | 30 GB | 30 × 0,08 | 2,40 |
| SageMaker serverless | 2048 MB, concurrencia 10 | 1.000.000 inv. × 0,06 s × 2 GB × 0,00002 | 2,40 |
| API Gateway HTTP API | 1.000.000 solicitudes | 1 × 1,00 | 1,00 |
| S3 | < 1 GB | | < 0,10 |
| CloudWatch Logs | ~2 GB | | ~1,00 |
| **Total** | | | **≈ 41** |

Memoria: la suma de los límites de los contenedores es 2,1 GiB + ~0,5 GiB del sistema operativo = 2,6 GiB de 3,7 GiB (70 %). CPU: los límites suman 3,6 de 2 vCPU (sobresuscripción aceptada y medida con Locust).

### 8.3 Seguridad

- **HTTPS de punta a punta:** API Gateway (certificado de AWS) → Caddy (Let's Encrypt).
- **Autenticación:** `X-API-Key` en el gateway; la clave viene de `API_KEY` en el `.env` del servidor (modo 600). Si falta o tiene menos de 16 caracteres, el gateway **no arranca**. La clave no se reenvía a los servicios internos.
- **Rate limiting:** 10 r/s por IP con ráfaga de 20 → 429 con `Retry-After`.
- **Validación y tamaño:** 422 en entrada inválida; 413 sobre 1 MB en el gateway y sobre 2 MB en Caddy.
- **Secretos fuera del repositorio:** `.env` en el servidor; secretos de GitHub (`EC2_SSH_KEY`, `API_KEY`); sin access keys gracias al rol de la EC2.
- **Anonimización:** el worker envía al LLM un seudónimo (`u_<hash>` con sal) y solo categorías y productos (RNF7).

### 8.4 Despliegue en SageMaker

| Ítem | Valor |
|---|---|
| Endpoint | `nexo-recomendacion`, serverless, 2048 MB, concurrencia máxima 10 |
| Modelo | XGBoost integrado 1.7-1, `binary:logistic`; PR-AUC de validación 0,967 (línea base 0,798) |
| Cold start medido | Tras 11 minutos sin uso, la 1.ª petición salió por reserva (timeout de 200 ms); luego 148 ms, 124 ms y ~45 ms en caliente |
| Escalabilidad | Concurrencia 10: en la prueba de carga (15,5 req/s), **96,7 %** de las predicciones salió por SageMaker y 3,2 % por la reserva |
| Costo | ~USD 2,40/mes a 1.000.000 de invocaciones, contra USD 40,88/mes de un endpoint en tiempo real `ml.t2.medium` (17 veces más). Bedrock no aplica: sirve modelos fundacionales, no nuestro XGBoost |

### 8.5 Integración de servicios

Rutas (documentadas en `/docs`): `POST /api/predict`, `GET /api/predicciones/{id}`, `POST /api/campanas/{usuario}`, `GET /api/health` y `GET /api/metricas`. El flujo síncrono es gateway → dominio → SageMaker (o reserva) → PostgreSQL. El flujo asíncrono es campañas → RabbitMQ → worker → NVIDIA → PostgreSQL. Los datos en tránsito van cifrados (HTTPS) hasta la EC2; dentro de la red de Docker viajan por la red interna.

### 8.6 Monitoreo y observabilidad

- **CloudWatch:** métricas del endpoint (`Invocations`, `ModelLatency`, `ModelSetupTime`, errores 4XX/5XX), logs de los contenedores en `/ity1102/proyecto` (cada predicción buscable por `id`), dashboard `proyecto-ep3` y alarmas (5XX del endpoint y CPU > 80 %).
- **Vista `/metricas` del front**, alimentada por `GET /api/metricas`: predicciones por hora de las últimas 24 horas, disponibilidad de la base de datos, SageMaker, la cola y el LLM, latencia p50/p95 contra el requisito, tasas de reserva y modo degradado, versión del modelo y las métricas del caso.

---

## 9. Decisiones de arquitectura (ADR)

| ADR | Contexto | Decisión | Alternativas | Consecuencias |
|---|---|---|---|---|
| 01 | Un solo servidor del Learner Lab y un equipo pequeño | Docker Compose en una EC2 t3.medium | ECS/EKS | Simple y barato; la EC2 es un punto único de falla |
| 02 | Seguridad repetida en cada servicio | API gateway Nginx con clave, rate limit y tamaño | Validar en cada microservicio | Un solo punto de control; el gateway pasa a ser crítico (health check y reinicio) |
| 03 | El LLM tarda segundos y puede fallar | Cola RabbitMQ + worker; respuesta 202 con `job_id` | Llamada síncrona al LLM | La predicción no espera al LLM; hay que consultar el resultado |
| 04 | El cold start serverless dura segundos y el RNF1 pide p95 < 200 ms | Timeout de 200 ms y reserva con el modelo local | Esperar siempre a SageMaker; endpoint en tiempo real | Nunca un error por el cold start; 3,2 % de respuestas por la reserva |
| 05 | Volumen bajo y presupuesto limitado | Endpoint **serverless** 2048 MB, concurrencia 10 | Tiempo real `ml.t2.medium` (USD 40,88/mes) | ~USD 2,40/mes, pero con cold start |
| 06 | La etiqueta salía de una variable de entrada (AUC 1,0) | Reentrenar con 6 variables sin fuga | Mantener las 9 variables | Métrica honesta (PR-AUC 0,967 vs. 0,798) |
| 07 | El Learner Lab rechaza CloudFront y Duoc bloquea `sslip.io` | API Gateway HTTP API delante de Caddy | Solo `sslip.io`; HTTP por IP | HTTPS accesible desde Duoc; el rate limit ve la IP de API Gateway (capítulo 11) |
| 08 | El despliegue era manual | Pipeline con etapa deploy por SSH y smoke test por HTTPS | Despliegue manual con `deploy.sh` | Cada push a `main` queda desplegado y verificado; el puerto 22 abierto pasa a ser deuda |

---

## 10. Requisitos de calidad

| Atributo | Requisito | Valor medido | ¿Cumple? |
|---|---|---|---|
| Latencia (RNF1) | p95 < 200 ms en `POST /api/predict` | **p95 70,5 ms** medido en el servicio (2.785 predicciones); p95 320 ms medido desde Chile por HTTPS | Sí en el servicio; desde Chile el exceso es la red Chile–us-east-1 |
| Disponibilidad | El sistema responde aunque falle una pieza | 0 errores en 2.779 peticiones; reserva 3,2 %; LLM caído → modo degradado | Sí |
| Escalabilidad | Soportar la carga sin errores | 15,5 req/s con 20 usuarios, 0 % de errores | Sí |
| Seguridad | Clave, límites y HTTPS | 401, 429, 413 y 422 verificados en el pipeline y por HTTPS | Sí |

---

## 11. Riesgos y deuda técnica

| Riesgo o deuda | Impacto | Mitigación |
|---|---|---|
| La EC2 es un punto único de falla | Si se cae, se cae todo | `restart: unless-stopped`, alarmas; en producción: dos instancias en zonas distintas detrás de un balanceador |
| Sesión del Learner Lab de 4 horas | La EC2 se apaga y el pipeline no puede desplegar | Iniciar el lab 30 minutos antes; `DEPLOY_ENABLED=false` cuando está apagado |
| **Deuda:** puerto 22 abierto a `0.0.0.0/0` para que GitHub Actions despliegue | Superficie de ataque por SSH | Solo se entra con la llave; alternativa: SSM Run Command o un runner propio |
| **Deuda:** CloudFront no disponible (plan B con API Gateway) | Detrás de API Gateway, el rate limit ve la IP de API Gateway y no la del cliente | Configurar el throttling de API Gateway por clave o usar CloudFront en una cuenta sin restricciones |
| Los contadores del front viven en memoria | Se reinician al redesplegar el front | Las métricas persistentes salen de `/api/metricas` (PostgreSQL) |
| Datos sintéticos con inconsistencias (comunas en otra región, 2.607 transacciones sin precio) | Cifras de negocio aproximadas | Las sumas excluyen los `NaN`; las regiones se normalizan |

**Lo que falló en EP3 y cómo se resolvió:** `POST /api/predict` no invocaba SageMaker (resuelto el 21-11); el modelo tenía fuga de etiqueta (reentrenado); el p95 era de 5,3 s (optimizaciones del anexo E); el despliegue era manual (pipeline con deploy).

---

## 12. Glosario

| Término | Significado |
|---|---|
| Propensión | Probabilidad de que un cliente compre en una categoría |
| Lista de reserva | Más vendidos con stock que se muestran si no hay personalización (sin consentimiento, sin historial o falla del recomendador) |
| Reserva (fallback) | Modelo local que responde si SageMaker no lo hace en 200 ms |
| Modo degradado | El sistema sigue funcionando sin el LLM y lo informa |
| Cold start | Tiempo que tarda el endpoint serverless en encender un contenedor después de un rato sin uso |
| p50 / p95 / p99 | Latencia bajo la cual queda el 50, 95 o 99 % de las peticiones |
| Rate limiting | Límite de peticiones por IP (429 al superarlo) |
| RN2 | Regla de negocio: perfilar exige consentimiento explícito |

---

## Anexo A · Referencias

Amazon Web Services. (2026). *Serverless inference*. Amazon SageMaker Developer Guide. https://docs.aws.amazon.com/sagemaker/latest/dg/serverless-endpoints.html

Amazon Web Services. (2026). *HTTP APIs*. Amazon API Gateway Developer Guide. https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api.html

Brown, S. (2018). *The C4 model for visualising software architecture*. https://c4model.com

Chen, T., & Guestrin, C. (2016). XGBoost: A scalable tree boosting system. En *Proceedings of the 22nd ACM SIGKDD International Conference on Knowledge Discovery and Data Mining* (pp. 785–794). https://doi.org/10.1145/2939672.2939785

Object Management Group. (2011). *Business Process Model and Notation (BPMN) version 2.0*. https://www.omg.org/spec/BPMN/2.0

Starke, G., & Hruschka, P. (2023). *arc42: Plantilla para documentación de arquitectura*. https://arc42.org

---

## Anexo B · Declaración de uso de IA generativa

Usamos Claude (Anthropic, 2026) como asistente para escribir y revisar código, configuración, pruebas, diagramas y este documento. Partimos de la guía y la plantilla del curso (`ity1102-guia-proyecto`): los scripts de SageMaker (`sagemaker/desplegar.py`, `probar.py`, `borrar.py`) y de CloudWatch (`sagemaker/cloudwatch.py`) están adaptados de esa guía. Lo que decidimos y construimos nosotros: la arquitectura con borde Caddy y gateway Nginx, la reserva de 200 ms, la corrección de la fuga de etiqueta, las optimizaciones medidas con Locust, el pipeline con deploy, el plan B de API Gateway, la regla RN2 y las vistas del front. Revisamos cada pieza y podemos explicarla y cambiarla.

Cita: Anthropic. (2026). *Claude* [Modelo de lenguaje grande]. https://claude.ai

Firman: Francisca Alarcón · Esteban Gamboa · Benjamín Trujillo

---

## Anexo C · Repositorios y sistema

| | |
|---|---|
| Front (HTTPS) | https://5irb8nh556.execute-api.us-east-1.amazonaws.com |
| Documentación de la API | https://5irb8nh556.execute-api.us-east-1.amazonaws.com/docs |
| Salud | https://5irb8nh556.execute-api.us-east-1.amazonaws.com/api/health |
| Métricas | https://5irb8nh556.execute-api.us-east-1.amazonaws.com/api/metricas (con clave) · vista: `/metricas` |
| Clave de API de prueba | {{API_KEY}} |
| Endpoint de SageMaker | `nexo-recomendacion` (us-east-1) |
| Repositorios (tag `eft`) | github.com/FranAlarcon24/gateway-nexus · github.com/ealejandro23/Frontend-Nexus · github.com/ealejandro23/Backend-Nexus |
| Último workflow en verde | GitHub → Actions de cada repositorio (build, test y deploy) |

| Integrante | GitHub | Piezas | Pull requests |
|---|---|---|---|
| Francisca Alarcón | FranAlarcon24 | Gateway (clave, rate limiting, rutas, tests), front (recomendador, dashboard, vista de métricas), SageMaker en el dominio, corrección del modelo, optimizaciones, pipelines con deploy, plan B de HTTPS, C4 y BPMN | gateway-nexus #16–#43; Frontend-Nexus #9–#29; Backend-Nexus #8–#27 |
| Esteban Gamboa | ealejandro23 | Infraestructura y compose, borde Caddy, campañas + worker LLM con RabbitMQ, anonimización, `GET /api/metricas`, pipeline del backend | Backend-Nexus #6, #7, #22; gateway-nexus #38–#40; Frontend-Nexus #25, #26 |
| Benjamín Trujillo | zbenja19 | Cuenta AWS, EC2, IP elástica, security group | [completar con sus PR] |

---

## Anexo D · Retroalimentación aplicada

Al 13-12-2026 el equipo no recibió la retroalimentación de EP3 con las tres prioridades (se consultó al docente). Declaramos las tres prioridades que identificamos nosotros a partir del enunciado de EP3 y de lo que falló:

| # | Prioridad | Qué cambió | Dónde |
|---|---|---|---|
| 1 | `POST /api/predict` debía invocar SageMaker (hito de EP3) y el modelo tenía fuga de etiqueta | Dominio con endpoint serverless y reserva de 200 ms; modelo reentrenado con 6 variables (PR-AUC 0,967 vs. 0,798) | Backend-Nexus #11, #13, #14 |
| 2 | Rendimiento: p95 de 5,3 s contra el RNF1 de 200 ms | Índices, más CPU para la base de datos y pool de conexiones: p95 de 70,5 ms en el servicio | Backend-Nexus #10, #16 |
| 3 | Despliegue manual y sin acceso desde la red de Duoc | Etapa deploy en los tres pipelines y HTTPS por API Gateway | gateway-nexus #41–#43; Frontend-Nexus #27; Backend-Nexus #23, #26 |

---

## Anexo E · Informe de testing

**Pruebas automatizadas** (ejecutadas por el pipeline de cada repositorio; si una falla, no se publica ni se despliega):

| Repositorio | Pruebas | Qué cubren |
|---|---|---|
| gateway-nexus | 18 verificaciones | 401 sin clave y con clave incorrecta (prueba 3), 429 (prueba 4), 413, 404 JSON, `/api/health` pública, arranque sin `API_KEY`, rutas que llegan a su servicio sin la clave |
| Frontend-Nexus | 27 | Productos 4–8, lista de reserva, RN2, LLM listo/pendiente/degradado (prueba 6), `job_id` inválido → 422, clave no expuesta, ficha del cliente, vista de métricas |
| Backend-Nexus | 16+ | Tratamiento de datos, worker y campañas, anonimización (prueba 5), LLM caído → degradado, métricas |
| Smoke del deploy (por HTTPS) | 5 | Prueba 1 (predicción 200 con clave), prueba 3 (401), **prueba 7** (`/api/metricas` 200 con clave y 401 sin ella) y **prueba 8** (las pruebas 1 y 3 contra la URL HTTPS pública) |

**Prueba de carga** (Locust, `POST /api/predict`, 20 usuarios, 3 minutos, desde Chile contra `https://5irb8nh556.execute-api.us-east-1.amazonaws.com`, 12-12-2026):

| Solicitudes | Errores | req/s | p50 | p95 | p99 | RNF1 | ¿Cumple? |
|---|---|---|---|---|---|---|---|
| 2.779 | 0 (0 %) | 15,5 | 220 ms | 320 ms | 490 ms | p95 < 200 ms | En el servicio sí (p95 70,5 ms); desde Chile no, por la red |

**Evolución desde EP3 (optimizaciones aplicadas, antes y después):**

| Medición | p50 | p95 | req/s |
|---|---|---|---|
| EP3 inicial (modelo local, sin índices) | 4.200 ms | 5.300 ms | 3,7 |
| + SageMaker e índices | 2.200 ms | 2.800 ms | 6,1 |
| + PostgreSQL a 1 CPU | 590 ms | 1.200 ms | 12,0 |
| + pool de conexiones y dominio a 0,5 CPU | 210 ms | 380 ms | 15,6 |
| EFT por API Gateway | 220 ms | 320 ms | 15,5 |

**Métricas del modelo contra la línea base** (validación, 2.777 registros):

| Métrica | Modelo | Línea base |
|---|---|---|
| PR-AUC | 0,967 | 0,798 (tasa de positivos) |
| ROC-AUC | 0,915 | 0,500 |
| Precision · Recall · F1 (umbral 0,6) | 0,949 · 0,915 · 0,932 | 0,798 · 1,000 · 0,888 («todos compran») |

**Tres oportunidades de optimización con su costo:**

| # | Optimización | Efecto esperado | Costo |
|---|---|---|---|
| 1 | Precalcular las propensiones de noche (Batch Transform) | La predicción en línea pasa a ser una lectura en milisegundos | ~USD 0,70/mes |
| 2 | Desplegar en `sa-east-1` (São Paulo) | Quita gran parte de los ~150 ms de red desde Chile | ~USD +19/mes en la EC2 (no disponible en el Learner Lab) |
| 3 | Endpoint en tiempo real `ml.t2.medium` | Elimina el cold start | USD 40,88/mes |

---

## Anexo F · Informe de mejora empresarial

**1. El problema.** Todos los clientes ven la misma vitrina y reciben la misma campaña, y la conversión de la tienda es de **1,5 %** (meta: 3,5 % en 12 meses).

**2. AS-IS.**

![Figura 10 · BPMN AS-IS](../bpmn/png/as-is.png)

Puntos de dolor: (1) vitrina igual para todos; (2) correos genéricos redactados a mano; (3) decisión semanal sobre datos de la semana anterior, sin medir qué recomendación vendió.

**3. TO-BE.**

![Figura 11 · BPMN TO-BE](../bpmn/png/to-be.png)

El modelo decide en «Calcular variables y consultar el modelo» (SageMaker). El LLM solo redacta, con el cliente seudonimizado. Si el modelo no responde en 200 ms, responde la reserva; si el LLM falla, se usa un texto genérico. Una persona mantiene el control en C1 (marketing elige a quién pedir la campaña), C2 (marketing aprueba cada texto) y C3 (la gerencia revisa `/metricas`).

**4. Indicadores e impacto.**

| Dolor | Indicador | Antes | Meta |
|---|---|---|---|
| 1 | Conversión de la tienda | 1,5 % | 3,5 % (meta del caso) |
| 2 | Campañas personalizadas por cliente | 0 | 100 % de las pedidas, aprobadas por marketing |
| 3 | Desfase de la decisión | hasta 7 días | en línea (p95 de 70,5 ms en el servicio) |

**Impacto en dinero** (supuestos a la vista; los datos del caso cubren unos 12 meses):

- Pedidos pagados en los datos: 14.705 → **1.225 pedidos/mes**. Ticket promedio por pedido: **CLP 114.172**.
- Con una conversión de 1,5 %, eso equivale a ~81.700 sesiones/mes.
- A la meta de 3,5 %: 2.860 pedidos/mes → **+1.635 pedidos/mes × CLP 114.172 ≈ CLP 186,6 millones/mes** de ingreso adicional.
- **Escenario prudente** (la mitad de la mejora, 2,5 %): **+817 pedidos/mes ≈ CLP 93,3 millones/mes** de ingreso.
- El ingreso no es utilidad: con un margen supuesto de 20 %, el escenario prudente deja **≈ CLP 18,7 millones/mes**, contra un costo de la nube de ≈ USD 41/mes (≈ CLP 39.000).

**5. Riesgos del cambio y cómo se controlan.**

| Riesgo | Control |
|---|---|
| Recomendaciones irrelevantes | Reglas de negocio, solo productos con stock y medición de la proporción de reserva en `/metricas` |
| Texto inadecuado del LLM | El LLM no decide y marketing aprueba cada texto (C2) |
| Uso de datos sin permiso | RN2: solo se personaliza con consentimiento; al LLM va un seudónimo |
| Caída de una pieza | Reserva y modo degradado; alarmas de CloudWatch |
