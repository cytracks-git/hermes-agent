#!/usr/bin/env bash
# Teste do gate_publicacao.sh em Docker (bash:5, --network none, read-only). Sem push real:
# o "comando de publicacao" so grava um marcador em /tmp do container.
#
# Casos: scanner rc=0 publica; scanner rc=1 (achado), rc=2 (erro), scanner ausente,
# diretorio ausente e uso errado NAO publicam.
# Controle negativo: GATE=legado roda o padrao original (`set -eu` + `scanner && echo OK`;
# publica). O teste TEM de reprovar o legado (rc != 0), senao nao distingue nada.
#
# Uso: teste_gate_docker.sh            -> testa gate_publicacao.sh (espera rc=0)
#      GATE=legado teste_gate_docker.sh -> controle negativo (espera rc=1)
set -euo pipefail
AQUI="$(cd "$(dirname "$0")" && pwd)"
GATE="${GATE:-novo}"
IMG="${IMG:-bash:5}"

docker run --rm --network none --read-only --tmpfs /tmp:rw,exec,size=16m --user 1000:1000 \
  -e GATE="$GATE" -v "$AQUI/gate_publicacao.sh:/gate.sh:ro" "$IMG" bash -c '
set -u
mkdir -p /tmp/bin /tmp/alvo
for r in 0 1 2; do printf "#!/bin/sh\nexit %s\n" "$r" > /tmp/bin/scan$r; chmod +x /tmp/bin/scan$r; done
cat > /tmp/legado.sh <<"EOF"
#!/usr/bin/env bash
set -eu
"$GATE_SCANNER" dir "$1" --no-banner --redact && echo GITLEAKS_OK
shift 2; "$@"
EOF
chmod +x /tmp/legado.sh
if [ "$GATE" = legado ]; then G=/tmp/legado.sh; else G=/gate.sh; fi
export PATH=/tmp/bin:$PATH
falhas=0
caso() { # nome scanner alvo espera_publicar [args extras ate --]
  nome=$1 sc=$2 alvo=$3 espera=$4; rm -f /tmp/publicado
  GATE_SCANNER=$sc bash "$G" "$alvo" -- touch /tmp/publicado >/dev/null 2>&1; rc=$?
  if [ -e /tmp/publicado ]; then pub=sim; else pub=nao; fi
  if [ "$pub" = "$espera" ]; then v=OK; else v=FALHOU; falhas=$((falhas+1)); fi
  echo "$v caso=$nome rc=$rc publicou=$pub esperado=$espera"
}
caso scanner_limpo        scan0         /tmp/alvo     sim
caso scanner_achado       scan1         /tmp/alvo     nao
caso scanner_erro         scan2         /tmp/alvo     nao
caso scanner_ausente      nao-existe    /tmp/alvo     nao
caso diretorio_ausente    scan0         /tmp/sem-dir  nao
rm -f /tmp/publicado
GATE_SCANNER=scan0 bash "$G" /tmp/alvo touch /tmp/publicado >/dev/null 2>&1
if [ -e /tmp/publicado ]; then echo "FALHOU caso=uso_sem_separador publicou=sim esperado=nao"; falhas=$((falhas+1)); else echo "OK caso=uso_sem_separador publicou=nao esperado=nao"; fi
echo "gate=$GATE falhas=$falhas"
[ "$falhas" -eq 0 ]
'
