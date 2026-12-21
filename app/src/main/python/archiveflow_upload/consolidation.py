import threading
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Tuple

from .models import (
    CONTROL_TIMEOUT,
    MULTIPART_PART_TIMEOUT,
    SINGLE_PUT_TIMEOUT,
    STATE_FINALIZING,
    STATE_UPLOADING,
    UploadProtocolError,
    clean_etag,
)
from .transport import (
    CongestionController,
    ProgressBytesIO,
    build_s3_headers,
    build_s3_url,
    execute_with_retry,
    parse_s3_error,
    send_put_with_safe_redirects,
)


def find_existing_multipart_upload(
    session: Any,
    identifier: str,
    remote_name: str,
    cancel_event: threading.Event,
    on_log: Callable[[str], None],
    state_dir: Optional[str] = None,
    pause_event: Optional[threading.Event] = None,
    congestion_ctrl: Optional[CongestionController] = None,
) -> str:
    # Consulta sessões multipart ativas (?uploads) antes de repetir InitiateMultipartUpload.
    url = build_s3_url(session, identifier, "", action="list_uploads")
    headers = build_s3_headers(session=session, metadata=None, queue_derive=False)
    norm_target = remote_name.lstrip("/")
    try:
        resp = execute_with_retry(
            f"ListMultipartUploads({identifier})",
            lambda: session.get(url, headers=headers, timeout=CONTROL_TIMEOUT, allow_redirects=True),
            cancel_event,
            on_log,
            max_retries=2,
            state_dir=state_dir,
            pause_event=pause_event,
            congestion_ctrl=congestion_ctrl,
            endpoint=url,
            identifier=identifier,
            stage=STATE_UPLOADING,
        )
        root = ET.fromstring((resp.text or "").strip())
        for upload_elem in root.iter():
            if not upload_elem.tag.endswith("Upload"):
                continue
            key_val = ""
            uid_val = ""
            for child in upload_elem:
                if child.tag.endswith("Key") and child.text:
                    key_val = child.text.strip().lstrip("/")
                elif child.tag.endswith("UploadId") and child.text:
                    uid_val = child.text.strip()
            if key_val == norm_target and uid_val:
                return uid_val
    except Exception as exc:
        on_log(f"Aviso ao consultar sessões multipart existentes em {url}: {exc}")
    return ""


def initiate_multipart_upload(
    session: Any,
    identifier: str,
    remote_name: str,
    metadata: Optional[Dict[str, Any]],
    queue_derive: bool,
    file_size: int,
    cancel_event: threading.Event,
    on_log: Callable[[str], None],
    state_dir: Optional[str] = None,
    pause_event: Optional[threading.Event] = None,
    on_cooldown_tick: Optional[Callable[[int, bool, str], None]] = None,
    congestion_ctrl: Optional[CongestionController] = None,
    auto_make_bucket: bool = False,
) -> str:
    existing_uid = find_existing_multipart_upload(
        session=session,
        identifier=identifier,
        remote_name=remote_name,
        cancel_event=cancel_event,
        on_log=on_log,
        state_dir=state_dir,
        pause_event=pause_event,
        congestion_ctrl=congestion_ctrl,
    )
    if existing_uid:
        on_log(f"Sessão multipart existente reaproveitada para {remote_name} (UploadId={existing_uid[:12]}...).")
        return existing_uid

    url = build_s3_url(session, identifier, remote_name, action="init")
    headers = build_s3_headers(
        session=session,
        metadata=metadata,
        queue_derive=queue_derive,
        size_hint=file_size,
        auto_make_bucket=(auto_make_bucket or bool(metadata)),
    )

    checked_after_error = False

    def _call():
        nonlocal checked_after_error
        if checked_after_error:
            found = find_existing_multipart_upload(
                session=session,
                identifier=identifier,
                remote_name=remote_name,
                cancel_event=cancel_event,
                on_log=on_log,
                state_dir=state_dir,
                pause_event=pause_event,
                congestion_ctrl=congestion_ctrl,
            )
            if found:
                class _AdoptedResp:
                    status_code = 200
                    headers = {}
                    text = f"<InitiateMultipartUploadResult><UploadId>{found}</UploadId></InitiateMultipartUploadResult>"

                on_log(f"Sessão multipart recuperada após perda de resposta ({found[:12]}...).")
                return _AdoptedResp()
        checked_after_error = True
        return session.post(url, headers=headers, timeout=CONTROL_TIMEOUT, allow_redirects=True)

    resp = execute_with_retry(
        f"InitiateMultipartUpload({remote_name})",
        _call,
        cancel_event,
        on_log,
        state_dir=state_dir,
        pause_event=pause_event,
        on_cooldown_tick=on_cooldown_tick,
        congestion_ctrl=congestion_ctrl,
        endpoint=url,
        identifier=identifier,
        stage=STATE_UPLOADING,
    )
    code, msg = parse_s3_error(resp.text or "")
    if code:
        raise UploadProtocolError(
            f"Erro S3 ao iniciar multipart ({code}): {msg}",
            response=resp,
            code=code,
            endpoint=url,
            stage=STATE_UPLOADING,
        )
    try:
        root = ET.fromstring((resp.text or "").strip())
    except Exception as exc:
        raise UploadProtocolError(
            f"Resposta XML inválida ao iniciar multipart: {exc}",
            response=resp,
            endpoint=url,
            stage=STATE_UPLOADING,
        ) from exc

    upload_id = ""
    for elem in root.iter():
        if elem.tag.endswith("UploadId") and elem.text:
            upload_id = elem.text.strip()
            break
    if not upload_id:
        raise UploadProtocolError(
            "Servidor S3 não retornou UploadId ao iniciar multipart.",
            response=resp,
            endpoint=url,
            stage=STATE_UPLOADING,
        )
    return upload_id


def upload_multipart_part(
    session: Any,
    identifier: str,
    remote_name: str,
    upload_id: str,
    part_number: int,
    part_bytes: bytes,
    tracker: Dict[str, Any],
    cancel_event: threading.Event,
    on_update: Callable[[], None],
    on_log: Callable[[str], None],
    state_dir: Optional[str] = None,
    pause_event: Optional[threading.Event] = None,
    on_cooldown_tick: Optional[Callable[[int, bool, str], None]] = None,
    congestion_ctrl: Optional[CongestionController] = None,
) -> str:
    url = build_s3_url(session, identifier, remote_name, action="part", part_number=part_number, upload_id=upload_id)
    headers = build_s3_headers(session=session, metadata=None, queue_derive=False)
    headers["Content-Length"] = str(len(part_bytes))

    buf = ProgressBytesIO(part_bytes, tracker, cancel_event, on_update)

    def _call():
        return send_put_with_safe_redirects(session, url, buf, headers, MULTIPART_PART_TIMEOUT)

    resp = execute_with_retry(
        f"UploadPart({remote_name}#{part_number})",
        _call,
        cancel_event,
        on_log,
        on_before_retry=buf.rollback,
        state_dir=state_dir,
        pause_event=pause_event,
        on_cooldown_tick=on_cooldown_tick,
        congestion_ctrl=congestion_ctrl,
        endpoint=url,
        identifier=identifier,
        stage=STATE_UPLOADING,
    )
    code, msg = parse_s3_error(resp.text or "")
    if code:
        buf.rollback()
        raise UploadProtocolError(
            f"Erro S3 na parte {part_number} ({code}): {msg}",
            response=resp,
            code=code,
            endpoint=url,
            stage=STATE_UPLOADING,
        )
    etag = clean_etag(resp.headers.get("ETag") or resp.headers.get("etag") or "")
    if not etag:
        buf.rollback()
        raise UploadProtocolError(
            f"Servidor S3 não retornou ETag na parte {part_number}.",
            response=resp,
            endpoint=url,
            stage=STATE_UPLOADING,
        )
    buf.commit()
    return etag


def abort_multipart_upload(
    session: Any,
    identifier: str,
    remote_name: str,
    upload_id: str,
    cancel_event: threading.Event,
    on_log: Callable[[str], None],
) -> bool:
    url = build_s3_url(session, identifier, remote_name, action="abort", upload_id=upload_id)
    headers = build_s3_headers(session=session, metadata=None, queue_derive=False)
    resp = execute_with_retry(
        f"AbortMultipartUpload({remote_name})",
        lambda: session.delete(url, headers=headers, timeout=CONTROL_TIMEOUT, allow_redirects=True),
        cancel_event,
        on_log,
        max_retries=2,
        endpoint=url,
        identifier=identifier,
        stage=STATE_FINALIZING,
    )
    return getattr(resp, "status_code", 0) in (200, 204)


def complete_multipart_upload(
    session: Any,
    identifier: str,
    remote_name: str,
    upload_id: str,
    parts: List[Tuple[int, str]],
    cancel_event: threading.Event,
    on_log: Callable[[str], None],
    state_dir: Optional[str] = None,
    pause_event: Optional[threading.Event] = None,
    on_cooldown_tick: Optional[Callable[[int, bool, str], None]] = None,
    congestion_ctrl: Optional[CongestionController] = None,
    auto_make_bucket: bool = False,
) -> str:
    url = build_s3_url(session, identifier, remote_name, action="complete", upload_id=upload_id)

    xml_parts = ["<CompleteMultipartUpload>"]
    for part_num, etag in sorted(parts, key=lambda x: x[0]):
        clean = clean_etag(etag)
        xml_parts.append(f'<Part><PartNumber>{part_num}</PartNumber><ETag>"{clean}"</ETag></Part>')
    xml_parts.append("</CompleteMultipartUpload>")
    payload = "".join(xml_parts).encode("utf-8")

    headers = build_s3_headers(session=session, metadata=None, queue_derive=False, auto_make_bucket=auto_make_bucket)
    headers["Content-Type"] = "application/xml"
    headers["Content-Length"] = str(len(payload))

    on_log(f"Consolidando {len(parts)} partes em {url} (id={identifier}, stage={STATE_FINALIZING})...")

    def _call():
        return session.post(url, data=payload, headers=headers, timeout=CONTROL_TIMEOUT, allow_redirects=True)

    resp = execute_with_retry(
        f"CompleteMultipartUpload({remote_name})",
        _call,
        cancel_event,
        on_log,
        state_dir=state_dir,
        pause_event=pause_event,
        on_cooldown_tick=on_cooldown_tick,
        congestion_ctrl=congestion_ctrl,
        endpoint=url,
        identifier=identifier,
        stage=STATE_FINALIZING,
    )
    code, msg = parse_s3_error(resp.text or "")
    if code:
        raise UploadProtocolError(
            f"Erro S3 ao concluir multipart ({code}): {msg}",
            response=resp,
            code=code,
            endpoint=url,
            stage=STATE_FINALIZING,
        )
    etag = clean_etag(resp.headers.get("ETag") or resp.headers.get("etag") or "")
    if not etag and resp.text:
        try:
            root = ET.fromstring(resp.text.strip())
            for elem in root.iter():
                if elem.tag.endswith("ETag") and elem.text:
                    etag = clean_etag(elem.text)
                    break
        except Exception:
            pass
    return etag


def upload_single_put(
    session: Any,
    identifier: str,
    remote_name: str,
    local_path: str,
    file_size: int,
    content_md5_b64: str,
    metadata: Optional[Dict[str, Any]],
    queue_derive: bool,
    tracker: Dict[str, Any],
    cancel_event: threading.Event,
    on_update: Callable[[], None],
    on_log: Callable[[str], None],
    state_dir: Optional[str] = None,
    pause_event: Optional[threading.Event] = None,
    on_cooldown_tick: Optional[Callable[[int, bool, str], None]] = None,
    congestion_ctrl: Optional[CongestionController] = None,
    auto_make_bucket: bool = False,
) -> str:
    url = build_s3_url(session, identifier, remote_name, action="object")
    with open(local_path, "rb") as fh:
        raw_bytes = fh.read()
    headers = build_s3_headers(
        session=session,
        metadata=metadata,
        queue_derive=queue_derive,
        size_hint=file_size,
        content_md5_b64=content_md5_b64,
        auto_make_bucket=(auto_make_bucket or bool(metadata)),
    )
    headers["Content-Length"] = str(len(raw_bytes))

    buf = ProgressBytesIO(raw_bytes, tracker, cancel_event, on_update)

    def _call():
        return send_put_with_safe_redirects(session, url, buf, headers, SINGLE_PUT_TIMEOUT)

    resp = execute_with_retry(
        f"SinglePut({remote_name})",
        _call,
        cancel_event,
        on_log,
        on_before_retry=buf.rollback,
        state_dir=state_dir,
        pause_event=pause_event,
        on_cooldown_tick=on_cooldown_tick,
        congestion_ctrl=congestion_ctrl,
        endpoint=url,
        identifier=identifier,
        stage=STATE_UPLOADING,
    )
    buf.commit()
    return clean_etag(resp.headers.get("ETag") or resp.headers.get("etag") or "")
