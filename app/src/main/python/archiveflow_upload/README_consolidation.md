# Módulo `consolidation.py`

Gerencia o protocolo S3 Multipart do Internet Archive.

## Responsabilidades

- **`find_existing_multipart_upload`**: consulta `GET /<id>?uploads` para localizar sessões abertas antes de iniciar uma nova ou após perda de resposta do `POST ?uploads`.
- **`initiate_multipart_upload`**: evita sessões duplicadas reaproveitando `UploadId` existente.
- **`upload_multipart_part`**: envia partes de 8 MB com `ProgressBytesIO` e rollback em caso de redirect `307` ou falha de rede.
- **`complete_multipart_upload`**: envia `<CompleteMultipartUpload>` para o mesmo endpoint/chave usado em `HeadObject`.
