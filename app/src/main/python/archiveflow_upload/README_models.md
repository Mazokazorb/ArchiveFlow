# Módulo `models.py`

Define os contratos de dados, constantes operacionais, eventos de observabilidade e persistência atômica.

## Estados da Máquina de Upload (v2.9.0)

Separação explícita entre transferência, finalização e verificação:

- `PENDING`: aguardando execução.
- `UPLOADING`: transmissão das partes ou PUT único.
- `UPLOADED` (alias legado `PARTS_COMPLETED`): todas as partes confirmadas com ETag.
- `FINALIZING`: solicitação de `CompleteMultipartUpload` em andamento.
- `FINALIZED`: servidor confirmou a conclusão do multipart (`multipart_completion_confirmed=True`).
- `VERIFYING`: verificações de integridade em andamento.
- `PENDING_VERIFICATION` (alias legado `RETRYING_VERIFICATION`): objeto possivelmente finalizado, aguardando propagação/reconciliação.
- `VERIFIED` (job `COMPLETED`): integridade confirmada (tamanho + MD5).
- `FAILED`: falha definitiva comprovada por reconciliação independente ou erro `403`.
- `RECOVERY_REQUIRED`: estado remoto ambíguo ou janela de verificação esgotada; partes e `upload_id` preservados para reconciliação posterior.
