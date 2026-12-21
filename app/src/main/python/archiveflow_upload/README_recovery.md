# Módulo `recovery.py`

Orquestra a máquina de estados e garante recuperação idempotente após interrupções, falhas de rede ou respostas ambíguas.

## Garantias de Recuperação (v2.9.0)

- **Persistência completa antes e depois de cada etapa crítica**: persiste `identifier`, `object_key`, `local_file_path`, `local_file_size`, `local_md5`, `upload_id`, `completed_parts`, `multipart_completion_confirmed`, `verification_status`, `verification_attempts`, `last_verification_error`, `last_remote_content_length`, `last_remote_md5` e `last_verification_timestamp`.
- **Reconciliação antes de qualquer novo multipart**: na retomada, verifica se existe upload finalizado (`FINALIZED`, `VERIFYING`, `PENDING_VERIFICATION`, `RECOVERY_REQUIRED`) e reconcilia via S3 + Metadata IA antes de iniciar qualquer nova transferência.
- **Preservação absoluta de progresso**: nunca descarta `completed_parts` / ETags de uma operação não reconciliada nem retransmite um arquivo cujo multipart já foi confirmado.
