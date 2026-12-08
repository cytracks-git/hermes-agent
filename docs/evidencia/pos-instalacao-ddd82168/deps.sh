#!/usr/bin/env bash
# Camada de deps (PyPI publico, versoes exatas do pyproject ddd82168) num diretorio do scratch.
# Unico passo com rede; o replay roda depois com --network none.
set -u
P=/Users/farantes/.hermes/cache/scratch/pr25-janela/pos
mkdir -p "$P/deps"
docker run --rm --user 1000:1000 -e HOME=/tmp -v "$P/deps:/deps" python:3.12 \
  pip install --no-cache-dir --target /deps \
  pyyaml==6.0.3 ruamel.yaml==0.18.17 python-dotenv==1.2.2 rich==14.3.3 tenacity==9.1.4 \
  "httpx[socks]==0.28.1" requests==2.33.0 jinja2==3.1.6 certifi==2026.5.20 fire==0.7.1 2>&1 | tail -3
