# Módulo `transport.py`

Camada de transporte HTTP, controle de congestionamento e tratamento de códigos de status.

## Responsabilidades

- **Consistência de URL**: `build_s3_url` e `build_metadata_url` normalizam esquema (`https:://` -> `https://`) e garantem que `CompleteMultipartUpload` e `HeadObject` utilizem o mesmo endpoint, bucket/identificador e caminho URL-encoded.
- **Tratamento específico de HTTP**:
  - `403`: falha imediata de autorização/assinatura (`UploadProtocolError`), sem rajadas de retry.
  - `404`: retentado com backoff apenas quando explicitamente permitido (ex.: propagação em `VERIFYING` / `RETRYING_VERIFICATION`).
  - `429`: respeita `Retry-After` e aplica backoff exponencial com jitter.
  - `503 SlowDown`: aciona `CongestionController` (cooldown global persistido em `congestion_state.json` + Circuit Breaker após 3 falhas consecutivas).
  - `5xx`: backoff exponencial com jitter e log completo (`HTTP status`, `endpoint`, `identifier`, `stage`).
