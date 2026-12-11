#!/usr/bin/env bash
# =============================================================================
# Crea o actualiza la distribución CloudFront con Caddy como origen.
# Ejecutar en AWS CloudShell (us-east-1) o con la AWS CLI configurada:
#
#   ORIGIN_DOMAIN=3-215-113-161.sslip.io \
#   ORIGIN_VERIFY_SECRET=<mismo valor que en el .env del servidor> \
#   ./infra/cloudfront.sh
#
# Requisito: Caddy ya tiene el certificado de ORIGIN_DOMAIN
# (curl -sI https://$ORIGIN_DOMAIN/healthz responde 200).
# =============================================================================
set -euo pipefail

STACK="${STACK:-nexo-ep3-cdn}"
REGION="${AWS_REGION:-us-east-1}"
ORIGIN_DOMAIN="${ORIGIN_DOMAIN:?Define ORIGIN_DOMAIN (ej. 3-215-113-161.sslip.io)}"
ORIGIN_VERIFY_SECRET="${ORIGIN_VERIFY_SECRET:?Define ORIGIN_VERIFY_SECRET (openssl rand -hex 24)}"
PRICE_CLASS="${PRICE_CLASS:-PriceClass_All}"
DIR="$(cd "$(dirname "$0")" && pwd)"

echo "==> Verificando que el origen tenga certificado válido"
if ! curl -fsS --max-time 10 "https://$ORIGIN_DOMAIN/healthz" >/dev/null; then
  echo "ERROR: https://$ORIGIN_DOMAIN/healthz no responde con un certificado válido." >&2
  echo "       CloudFront rechaza orígenes sin certificado público (502)." >&2
  exit 1
fi

echo "==> Desplegando stack $STACK"
aws cloudformation deploy \
  --region "$REGION" \
  --stack-name "$STACK" \
  --template-file "$DIR/cloudfront.yaml" \
  --parameter-overrides \
    "OriginDomain=$ORIGIN_DOMAIN" \
    "OriginVerifySecret=$ORIGIN_VERIFY_SECRET" \
    "PriceClass=$PRICE_CLASS" \
  --no-fail-on-empty-changeset

DOMINIO_CF="$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='DistributionDomain'].OutputValue" --output text)"

echo "==> Esperando a que la distribución quede Deployed (5 a 15 minutos)"
ID="$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='DistributionId'].OutputValue" --output text)"
aws cloudfront wait distribution-deployed --id "$ID"

echo "==> Prueba"
curl -fsS "https://$DOMINIO_CF/api/health" | head -c 400; echo
echo
echo "URL pública:   https://$DOMINIO_CF"
echo "Agrega CLOUDFRONT_DOMAIN=$DOMINIO_CF en las variables del repositorio (smoke test del pipeline)."
