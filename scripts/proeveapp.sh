#!/bin/bash
# En prøvekopi af appen på denne computer, med opdigtede varer og en bruger i hver
# rolle, så også det, kun en administrator kan, bliver prøvet på en rigtig skærm.
#
#   scripts/proeveapp.sh          start (eller begynd forfra)
#   scripts/proeveapp.sh stop     stop, og slet alt i den
#
# Den rører ikke driften: egen database i hukommelsen, kun nåelig fra computeren
# selv, og intet opslag på nettet. Adgangskoderne laves nye, hver gang den starter.
# `app/` læses fra mappen, så en ændret side ses ved at genindlæse; en ændring i
# Python kræver en ny start.
#
# Findes læserens image (PROEVE_OCR, ellers allergiscan-ocr:local), er den rigtige læser med.
# Ellers læser reserven billederne, og den er så dårlig, at den ikke siger noget om appen.
set -euo pipefail
cd "$(dirname "$0")/.."
NAVN=allergiscan-proeve PORT="${PROEVE_PORT:-8431}" IMAGE="${PROEVE_IMAGE:-allergiscan:proeve}"
OCR="${PROEVE_OCR:-allergiscan-ocr:local}" OCR_ADR=http://127.0.0.1:9

docker rm -f "$NAVN-ocr" "$NAVN" >/dev/null 2>&1 || true
[ "${1:-start}" = stop ] && { echo "Prøvekopien er stoppet, og alt i den er slettet."; exit; }
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "Bygger første gang; det tager et par minutter …"
  docker build -q -t "$IMAGE" . >/dev/null
fi
if docker image inspect "$OCR" >/dev/null 2>&1; then OCR_ADR=http://127.0.0.1:8001; else echo "Uden den rigtige læser ($OCR findes ikke): billeder læses dårligt."; fi
docker run -d --rm --name "$NAVN" -p "127.0.0.1:$PORT:8000" --tmpfs /data \
  -v "$PWD/app:/app/app:ro" -v "$PWD/data:/app/data:ro" -v "$PWD/CHANGELOG.md:/app/CHANGELOG.md:ro" \
  -v "$PWD/scripts/proevedata.py:/proevedata.py:ro" -w /app \
  -e PYTHONPATH=/app -e DATA_DIR=/data -e RULES_PATH=/app/data/allergens.yaml -e TILLAD_SQLITE=1 -e COOKIE_SECURE=0 \
  -e CHECK_PWNED_PASSWORDS=0 -e FLERE_FAMILIER="${FLERE_FAMILIER:-0}" -e OFF_BASE_URL=http://127.0.0.1:9 -e OCR_URL="$OCR_ADR" \
  "$IMAGE" uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log >/dev/null
for _ in $(seq 60); do curl -sf "http://127.0.0.1:$PORT/healthz" >/dev/null && break; sleep 0.5; done
if [ "$OCR_ADR" != http://127.0.0.1:9 ]; then
  # Samme net som prøvekopien og ingen port ud: kun den kan nå læseren.
  docker run -d --rm --name "$NAVN-ocr" --network "container:$NAVN" -e OMP_NUM_THREADS=4 \
    -v "$PWD/ocr_service:/app/ocr_service:ro" "$OCR" uvicorn ocr_service.main:app --host 127.0.0.1 --port 8001 --no-access-log >/dev/null
  for _ in $(seq 120); do docker exec "$NAVN-ocr" python -c "import urllib.request as u,sys; sys.exit(b'true' not in u.urlopen('http://127.0.0.1:8001/klar').read())" 2>/dev/null && break; sleep 0.5; done
fi
docker exec "$NAVN" python -W ignore /proevedata.py "http://127.0.0.1:$PORT"
