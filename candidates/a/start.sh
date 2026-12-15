#!/bin/sh
# Starts OpenSearch in Docker (data in the work directory) and the A service; removes the
# container when stopped. Heap per protocol section 9: 6 GB at M, 12 GB at L (2 GB at S).
set -eu
data=$1 listen=$2 work=$3
name=dp-a-opensearch
image=opensearchproject/opensearch:3.10.1
case "$(sed -n 's/.*"scale": *"\([SML]\)".*/\1/p' "$data/manifest.json")" in
  L) heap=12g ;;
  M) heap=6g ;;
  *) heap=2g ;;
esac
docker rm -f "$name" >/dev/null 2>&1 || true
mkdir -p "$work/opensearch"
docker run -d --name "$name" -p 127.0.0.1:19201:9200 \
  -e discovery.type=single-node -e DISABLE_SECURITY_PLUGIN=true -e DISABLE_INSTALL_DEMO_CONFIG=true \
  -e "OPENSEARCH_JAVA_OPTS=-Xms$heap -Xmx$heap" \
  -v "$work/opensearch:/usr/share/opensearch/data" "$image" >/dev/null
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; }
trap 'cleanup; exit 0' INT TERM
trap cleanup EXIT
bin/a --data "$data" --listen "$listen" --opensearch http://127.0.0.1:19201 &
wait $!
