#!/usr/bin/env bash
# Gate fail-closed de publicacao de evidencia: varre segredos ANTES de qualquer commit/push.
#
# Uso: gate_publicacao.sh <diretorio-a-varrer> -- <comando de publicacao...>
#
# O comando de publicacao so roda se o scanner sair rc=0. Qualquer outro caso
# (achado, erro do scanner, scanner ausente, diretorio ausente, uso errado) sai
# com rc != 0 SEM executar a publicacao.
#
# Substitui o padrao do publicar.sh original (`set -eu` + `gitleaks dir ... && echo OK`):
# em bash, falha do lado esquerdo de `&&` nao dispara `set -e`, entao aquele script
# seguia para o push mesmo com o scan falho.
#
# GATE_SCANNER permite trocar o binario (o teste em Docker usa um scanner de mentira).
set -euo pipefail

SCANNER="${GATE_SCANNER:-gitleaks}"

falha() { echo "GATE_BLOQUEADO: $1" >&2 || true; exit "${2:-3}"; }

[ "$#" -ge 3 ] && [ "$2" = "--" ] || falha "uso: $0 <dir> -- <comando...>" 64
ALVO="$1"; shift 2

[ -d "$ALVO" ] || falha "diretorio inexistente: $ALVO" 66
command -v "$SCANNER" >/dev/null 2>&1 || falha "scanner ausente: $SCANNER" 69

rc=0
"$SCANNER" dir "$ALVO" --no-banner --redact || rc=$?
if [ "$rc" -ne 0 ]; then
  falha "scanner saiu rc=$rc em $ALVO; publicacao NAO executada" 1
fi

echo "GATE_SCAN_OK: $ALVO" >&2 || true
exec "$@"
