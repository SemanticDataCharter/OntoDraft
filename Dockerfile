# The image that `ontodraft up` runs: the API, the worker and the built web page.
# For development, docker-compose.yml builds backend/ and frontend/ instead.
FROM --platform=$BUILDPLATFORM node:22-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 ontodraft
WORKDIR /srv/ontodraft
COPY LICENSE NOTICE ./
COPY backend/pyproject.toml backend/shapes.ttl ./
COPY backend/app/ ./app/
# Older pip trusts a certificate authority compromised in October 2026.
RUN python -m pip install --no-cache-dir "pip @ https://files.pythonhosted.org/packages/3f/06/3e4420302363fbb71be3c7f35ce042f54bfca330e3e66b3a2e3c4cca579f/pip-26.2.2-py3-none-any.whl#sha256=fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70" \
    && pip install --no-cache-dir . && pip uninstall -y ontodraft-server
COPY --from=ui /ui/dist ./ui
RUN mkdir uploads && chown ontodraft uploads
USER ontodraft
ENV ONTODRAFT_UI_DIR=/srv/ontodraft/ui PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
