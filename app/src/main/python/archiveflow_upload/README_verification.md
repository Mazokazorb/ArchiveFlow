# Módulo `verification.py`

Verifica a integridade real do objeto final no Internet Archive após a consolidação, separando conclusão da transferência e validação de integridade.

## Classificação de Respostas e Reconciliação

1. **HTTP 404**: tratado como `PENDING_VERIFICATION` com backoff exponencial + jitter (`2s → 4s → 8s → 16s → ... máx 60s`), nunca como corrupção.
2. **`Content-Length: 1` ou tamanho divergente isolado no S3 HEAD**: classificado como resposta suspeita (`VERIFICATION_SUSPICIOUS_LENGTH`), registrando cabeçalhos HTTP sanitizados (sem credenciais) e repetindo a consulta + reconciliando via Metadata API independente (`https://archive.org/metadata/{identifier}`).
3. **Metadata API independente**: valida nome exato, `size`, `md5` (quando disponível) e presença nos metadados do item. Divergência real só declara `FAILED` após reconciliação independente.
4. **ETags multipart**: nunca são aceitos como equivalentes ao MD5 completo do arquivo.
5. **Esgotamento de janela**: suspende a verificação como `PENDING_VERIFICATION` / `RECOVERY_REQUIRED` (`VERIFICATION_DEFERRED` + `RECOVERY_REQUIRED`) sem descartar partes nem declarar `FAILED`.
