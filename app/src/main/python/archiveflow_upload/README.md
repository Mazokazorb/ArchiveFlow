# archiveflow_upload — Motor Modular de Upload Resiliente

Pacote Python (compatível com Android / Chaquopy e `internetarchive 5.5.1`) responsável pelo ciclo completo de upload multipart para o Internet Archive S3 (`s3.us.archive.org`).

## Módulos

- **`models.py`** ([README_models.md](README_models.md)): constantes, máquina de 8 estados (`UPLOADING`, `PARTS_COMPLETED`, `FINALIZING`, `VERIFYING`, `RETRYING_VERIFICATION`, `COMPLETED`, `FAILED`, `RECOVERY_REQUIRED`), exceções tipadas e persistência atômica em JSON.
- **`transport.py`** ([README_transport.md](README_transport.md)): construção/validação de URLs, `CongestionController` (503 SlowDown + Circuit Breaker), tratamento específico de `403`, `404`, `429`, `503` e `5xx`, redirecionamentos seguros e logs estruturados.
- **`consolidation.py`** ([README_consolidation.md](README_consolidation.md)): descoberta de sessões existentes (`GET ?uploads`), inicialização deduplicada, envio de partes e consolidação (`CompleteMultipartUpload`).
- **`verification.py`** ([README_verification.md](README_verification.md)): verificação de integridade com backoff exponencial via Metadata API (`/metadata/<id>/files`) e `HeadObject` auxiliar no mesmo endpoint/caminho.
- **`recovery.py`** ([README_recovery.md](README_recovery.md)): orquestração da máquina de estados, retomada após reinicialização e proteção contra reenvio integral de arquivos já consolidados.
