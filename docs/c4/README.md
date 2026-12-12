# Modelo C4 de Nexo (EFT)

`arquitectura.drawio` tiene 5 páginas, con la notación de la Guía de C4 del curso (colores oficiales, tipo y tecnología en cada caja, verbo y protocolo en cada flecha, título con nivel, alcance, fecha y versión, y leyenda):

| Página | Contenido |
|---|---|
| Nivel 1 - Contexto | Nexo como una caja, sus usuarios (marketing, gerencia de e-commerce) y los sistemas externos (API de NVIDIA, datos de Nexus Retail) |
| Nivel 2 - Contenedores | Los 11 servicios de `docker-compose.yml` (sin la carga one-shot), el endpoint de SageMaker, S3 y la entrada HTTPS (API Gateway, plan B de CloudFront) |
| Nivel 3 - Componentes | El interior del microservicio de dominio e IA (`dominio`), que invoca SageMaker con reserva |
| Nivel 4 - Código | El núcleo del motor de predicción con reserva (`dominio/app.py`) |
| Despliegue | AWS us-east-1, EC2 t3.medium con Docker Compose, límites de cada contenedor, servicios gestionados, GitHub Actions y costos |

Trazabilidad: los nombres son los mismos en todos los niveles; en el despliegue se agrega el nombre del servicio de Compose entre paréntesis. Para exportar: Archivo → Exportar como → PNG, al 200 %, con "Incluir una copia de mi diagrama".
