#!/usr/bin/env bash
# Runs the installed `ontodraft` command with Docker, as a new user would.
# ONTODRAFT_IMAGE picks the image. Uses its own settings folder and port, and
# refuses to run where the launcher already has data, because it deletes its own.
set -euo pipefail
port=8652
export XDG_CONFIG_HOME; XDG_CONFIG_HOME=$(mktemp -d)
if [ -n "$(docker volume ls -q --filter label=com.docker.compose.project=ontodraft-app)" ]; then
  echo "ontodraft-app already has data on this machine; not touching it" >&2; exit 1
fi
finish() {
  code=$?
  [ $code = 0 ] || ontodraft logs || true
  ids=$(docker ps -aq --filter label=com.docker.compose.project=ontodraft-app)
  [ -z "$ids" ] || docker rm -f $ids >/dev/null
  docker volume rm ontodraft-app_postgres_data ontodraft-app_uploads >/dev/null || true
  docker network rm ontodraft-app_default >/dev/null || true
  rm -r "$XDG_CONFIG_HOME"
  exit $code
}
trap finish EXIT
api=http://localhost:$port/api

# Data from 4.1.0, the first version people could install, survives the upgrade.
ONTODRAFT_IMAGE=ghcr.io/semanticdatacharter/ontodraft:4.1.0 ontodraft up --port $port
old=$(curl -sf -X POST $api/ontologies -H 'Content-Type: application/json' \
  -d '{"name": "Old", "namespace_uri": "https://example.org/old#"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])')
for name in Pump Valve; do
  curl -sf -X POST "$api/ontologies/$old/classes" -H 'Content-Type: application/json' \
    -d "{\"uri\": \"https://example.org/old#$name\", \"label\": \"$name\"}" >/dev/null
done

ontodraft up --port $port
curl -sf -X DELETE "$api/ontologies/$old/classes/https%3A%2F%2Fexample.org%2Fold%23Valve" >/dev/null
turtle=$(curl -sf "$api/ontologies/$old/export?format=ttl")
[[ $turtle == *'rdfs:label "Pump"'* && $turtle == *'owl:deprecated true'* ]]
page=$(curl -sf "http://localhost:$port/ontologies/new")
[[ $page == *'<div id="root">'* ]]
id=$(curl -sf -X POST $api/ontologies -H 'Content-Type: application/json' \
  -d '{"name": "Pumps", "namespace_uri": "https://example.org/pumps#"}' \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])')
curl -sf -X POST "$api/ontologies/$id/classes" -H 'Content-Type: application/json' \
  -d '{"uri": "https://example.org/pumps#Pump", "label": "Pump"}' >/dev/null

# A document reaches the volume that the worker reads. Without a key it is not drafted from.
echo 'A pump moves water.' > "$XDG_CONFIG_HOME/pumps.txt"
curl -sf -F "files=@$XDG_CONFIG_HOME/pumps.txt;type=text/plain" "$api/ontologies/$id/documents" >/dev/null

# A new key reaches the server and the worker when `ontodraft up` runs again.
sed -i 's/^ONTODRAFT_LLM_API_KEY=$/ONTODRAFT_LLM_API_KEY=not-a-real-key/' "$(ontodraft settings)"
ontodraft up --port $port
for service in server worker; do
  container=$(docker ps -q --filter label=com.docker.compose.project=ontodraft-app \
    --filter label=com.docker.compose.service=$service)
  [[ $(docker exec "$container" printenv ONTODRAFT_LLM_API_KEY) == not-a-real-key ]]
done

# Stopping keeps the ontologies.
ontodraft down
ontodraft up --port $port
turtle=$(curl -sf "$api/ontologies/$id/export?format=ttl")
[[ $turtle == *'rdfs:label "Pump"'* ]]

# The worker is listening.
worker=$(docker ps -q --filter label=com.docker.compose.project=ontodraft-app \
  --filter label=com.docker.compose.service=worker)
answer=$(docker exec "$worker" celery -A app.tasks inspect ping --timeout 20)
[[ $answer == *pong* ]]
echo "The installed command works."
