#!/usr/bin/env bash
# Imprime, separados por espacio, los rangos IP con los que CloudFront se
# conecta a los orígenes (servicio CLOUDFRONT_ORIGIN_FACING de AWS).
# Caddy confía en X-Forwarded-For sólo si la conexión viene de estos rangos.
# Uso: CLOUDFRONT_IPS="$(./infra/cloudfront-ips.sh)"
set -euo pipefail
curl -fsSL https://ip-ranges.amazonaws.com/ip-ranges.json | python3 -c '
import json, sys
d = json.load(sys.stdin)
v4 = [p["ip_prefix"] for p in d["prefixes"] if p["service"] == "CLOUDFRONT_ORIGIN_FACING"]
v6 = [p["ipv6_prefix"] for p in d.get("ipv6_prefixes", []) if p["service"] == "CLOUDFRONT_ORIGIN_FACING"]
rangos = sorted(set(v4)) + sorted(set(v6))
if not rangos:
    sys.exit("No se encontraron rangos CLOUDFRONT_ORIGIN_FACING")
print(" ".join(rangos))
'
