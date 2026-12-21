import random
import threading
import time
import unicodedata
from typing import Any, Callable, Dict, Optional

from .models import (
    CONTROL_TIMEOUT,
    EVENT_RECOVERY_REQUIRED,
    EVENT_VERIFICATION_CONFIRMED,
    EVENT_VERIFICATION_DEFERRED,
    EVENT_VERIFICATION_HEAD_404,
    EVENT_VERIFICATION_METADATA_CHECK,
    EVENT_VERIFICATION_RECOVERED,
    EVENT_VERIFICATION_REMOTE_MISMATCH,
    EVENT_VERIFICATION_RETRY_SCHEDULED,
    EVENT_VERIFICATION_STARTED,
    EVENT_VERIFICATION_SUSPICIOUS_LENGTH,
    STATE_PENDING_VERIFICATION,
    STATE_VERIFYING,
    VERIFY_INITIAL_DELAY_SECONDS,
    VERIFY_MAX_ATTEMPTS,
    VERIFY_MAX_DELAY_SECONDS,
    VERIFY_TIMEOUT_SECONDS,
    IntegrityVerificationError,
    RecoveryRequiredError,
    UploadCancelledError,
    UploadPausedError,
    UploadProtocolError,
    clean_etag,
    is_single_md5_etag,
    sanitize_headers_for_log,
)
from .transport import (
    GLOBAL_CONGESTION,
    CongestionController,
    build_item_metadata_url,
    build_s3_headers,
    build_s3_url,
    parse_retry_after,
    parse_s3_error_details,
    sleep_with_cancel,
)


def _normalize_remote_name(name: str) -> str:
    return unicodedata.normalize("NFC", (name or "").lstrip("/"))


def _extract_metadata_files(data: Any) -> Optional[list]:
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("files"), list):
        return data["files"]
    if isinstance(data.get("result"), list):
        return data["result"]
    return None


def verify_remote_file_integrity(
    session: Any,
    identifier: str,
    remote_name: str,
    expected_size: int,
    expected_md5: str,
    cancel_event: threading.Event,
    on_log: Callable[[str], None],
    max_polls: Optional[int] = None,
    poll_interval: Optional[float] = None,
    verify_timeout_s: float = VERIFY_TIMEOUT_SECONDS,
    initial_delay_s: float = VERIFY_INITIAL_DELAY_SECONDS,
    max_delay_s: float = VERIFY_MAX_DELAY_SECONDS,
    max_attempts: int = VERIFY_MAX_ATTEMPTS,
    pause_event: Optional[threading.Event] = None,
    state_dir: Optional[str] = None,
    congestion_ctrl: Optional[CongestionController] = None,
    on_stage_change: Optional[Callable[[str, str], None]] = None,
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    is_multipart: bool = True,
    job_id: str = "",
    consolidation_confirmed_at: Optional[float] = None,
) -> Dict[str, Any]:
    # Classifica respostas HTTP e metadados independentes antes de comparar.
    # Nunca declara corrupção por HTTP 404 isolado ou Content-Length suspeito (ex.: 1 byte).
    ctrl = congestion_ctrl or GLOBAL_CONGESTION
    norm_target = _normalize_remote_name(remote_name)
    meta_url = build_item_metadata_url(session, identifier)
    s3_url = build_s3_url(session, identifier, remote_name, action="object")
    s3_headers = build_s3_headers(session=session, metadata=None, queue_derive=False)

    start_wall = time.time()
    ref_ts = consolidation_confirmed_at or start_wall
    deadline = time.monotonic() + max(0.0, verify_timeout_s)
    attempt_limit = max_polls if max_polls is not None else max_attempts

    attempt = 0
    saw_transient_or_suspicious = False
    last_http_status = 0
    last_detail = ""
    last_s3_length: Optional[int] = None
    last_s3_etag = ""
    last_meta_size: Optional[int] = None
    last_meta_md5 = ""

    def emit_obs(
        event_name: str,
        endpoint: str,
        http_status: int,
        reason: str,
        content_length: Optional[int] = None,
        etag: str = "",
        remote_md5: str = "",
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        elapsed = max(0.0, time.time() - ref_ts)
        payload: Dict[str, Any] = {
            "event": event_name,
            "job_id": job_id,
            "identifier": identifier,
            "object_key": remote_name,
            "endpoint": endpoint,
            "http_status": http_status,
            "content_length": content_length,
            "etag": etag,
            "remote_md5": remote_md5,
            "local_size": expected_size,
            "attempt": attempt,
            "elapsed_since_consolidation_s": round(elapsed, 2),
            "reason": reason,
        }
        if extra:
            payload.update(extra)
        if on_event is not None:
            on_event(payload)
        on_log(
            f"[{event_name}] job={job_id or 'N/A'} | file={remote_name} | id={identifier} | "
            f"endpoint={endpoint} | http={http_status} | cl={content_length} | etag={etag or 'N/A'} | "
            f"md5={remote_md5 or 'N/A'} | local_size={expected_size} | tent={attempt} | "
            f"t={elapsed:.1f}s | {reason}"
        )

    emit_obs(
        EVENT_VERIFICATION_STARTED,
        s3_url,
        0,
        "Iniciando verificação independente de integridade (S3 HeadObject + Metadata IA).",
    )

    while True:
        if cancel_event.is_set():
            raise UploadCancelledError("Upload cancelado pelo usuário.")
        if pause_event is not None and pause_event.is_set():
            raise UploadPausedError("Upload pausado pelo usuário.")

        attempt += 1
        stage = STATE_VERIFYING if attempt == 1 else STATE_PENDING_VERIFICATION
        if attempt > 1 and on_stage_change is not None:
            on_stage_change(
                STATE_PENDING_VERIFICATION,
                f"Aguardando propagação/reconciliação #{attempt} de {remote_name}...",
            )

        s3_divergent_this_round = False
        s3_confirmed_size_only = False
        meta_divergent_this_round = False
        meta_found_this_round = False

        # 1) Consulta S3 HeadObject e classifica resposta antes de comparar
        try:
            ctrl.wait_if_needed(state_dir, cancel_event, pause_event)
            with ctrl._in_flight_gate:
                head_resp = session.head(s3_url, headers=s3_headers, timeout=CONTROL_TIMEOUT, allow_redirects=True)
            h_status = getattr(head_resp, "status_code", 0)
            last_http_status = h_status or last_http_status
            h_headers = getattr(head_resp, "headers", {}) or {}
            safe_h_headers = sanitize_headers_for_log(h_headers)

            if h_status == 403:
                code, msg, req_id = parse_s3_error_details(getattr(head_resp, "text", "") or "")
                raise UploadProtocolError(
                    f"HeadObject rejeitado com HTTP 403 ({code or 'AccessDenied'}): {msg}",
                    response=head_resp,
                    code=code or "AccessDenied",
                    request_id=req_id,
                    status_code=403,
                    endpoint=s3_url,
                    stage=stage,
                )
            elif h_status == 404:
                saw_transient_or_suspicious = True
                last_detail = "HeadObject retornou HTTP 404 (objeto ainda em propagação)"
                emit_obs(
                    EVENT_VERIFICATION_HEAD_404,
                    s3_url,
                    404,
                    "Objeto não visível no S3 HEAD; mantendo PENDING_VERIFICATION.",
                )
            elif h_status == 503:
                saw_transient_or_suspicious = True
                code, msg, req_id = parse_s3_error_details(getattr(head_resp, "text", "") or "")
                ra = parse_retry_after(h_headers)
                ctrl.record_congestion(state_dir, 503, code or "SlowDown", req_id, msg, retry_after_s=ra)
                last_detail = f"HeadObject HTTP 503 ({code or 'SlowDown'})"
                on_log(f"{last_detail} | endpoint={s3_url} | headers={safe_h_headers}")
            elif h_status == 429 or h_status >= 500:
                saw_transient_or_suspicious = True
                last_detail = f"HeadObject HTTP {h_status} (indisponibilidade temporária)"
                on_log(f"{last_detail} | endpoint={s3_url}")
            elif h_status == 200:
                ctrl.record_success(state_dir)
                cl_raw = h_headers.get("Content-Length") or h_headers.get("content-length")
                head_etag = clean_etag(h_headers.get("ETag") or h_headers.get("etag") or "")
                last_s3_etag = head_etag
                if cl_raw is not None:
                    head_size = int(cl_raw)
                    last_s3_length = head_size
                    if head_size == 1 and expected_size > 1:
                        # Classificação obrigatória de resposta suspeita (ex.: Content-Length: 1)
                        saw_transient_or_suspicious = True
                        s3_divergent_this_round = True
                        last_detail = (
                            f"Resposta suspeita do S3: Content-Length=1 (esperado={expected_size}); "
                            f"headers={safe_h_headers}"
                        )
                        emit_obs(
                            EVENT_VERIFICATION_SUSPICIOUS_LENGTH,
                            s3_url,
                            200,
                            f"Content-Length=1 classificado como resposta suspeita (headers={safe_h_headers}).",
                            content_length=head_size,
                            etag=head_etag,
                        )
                    elif head_size != expected_size:
                        saw_transient_or_suspicious = True
                        s3_divergent_this_round = True
                        last_detail = f"S3 Content-Length divergente ({head_size} != {expected_size}); aguardando reconciliação via Metadata IA."
                        emit_obs(
                            EVENT_VERIFICATION_REMOTE_MISMATCH,
                            s3_url,
                            200,
                            last_detail,
                            content_length=head_size,
                            etag=head_etag,
                        )
                    else:
                        s3_confirmed_size_only = True
                        if not is_multipart and is_single_md5_etag(head_etag):
                            if expected_md5 and head_etag.lower() != expected_md5.lower():
                                raise IntegrityVerificationError(
                                    f"ETag/MD5 divergente no S3 para {remote_name}: local={expected_md5}, remoto={head_etag}.",
                                    status_code=200,
                                    endpoint=s3_url,
                                    identifier=identifier,
                                    object_key=remote_name,
                                )
                            ev_name = EVENT_VERIFICATION_RECOVERED if saw_transient_or_suspicious else EVENT_VERIFICATION_CONFIRMED
                            emit_obs(
                                ev_name,
                                s3_url,
                                200,
                                "Objeto único confirmado via S3 HeadObject (tamanho + MD5).",
                                content_length=head_size,
                                etag=head_etag,
                                remote_md5=head_etag.lower(),
                            )
                            return {
                                "verified": True,
                                "method": "s3_head",
                                "remote_size": head_size,
                                "remote_md5": head_etag.lower(),
                                "attempts": attempt,
                            }
                        last_detail = f"HeadObject confirmou size={head_size} (ETag={head_etag or 'N/A'}); validando MD5 na Metadata IA."
        except (UploadCancelledError, UploadPausedError, IntegrityVerificationError):
            raise
        except UploadProtocolError as exc:
            if exc.status_code == 403:
                raise
            saw_transient_or_suspicious = True
            last_detail = str(exc)
        except Exception as exc:
            saw_transient_or_suspicious = True
            last_detail = f"HeadObject erro de rede: {type(exc).__name__}: {exc}"
            on_log(f"{last_detail} | endpoint={s3_url}")

        # 2) Consulta independente: Internet Archive Metadata API (https://archive.org/metadata/{identifier})
        try:
            ctrl.wait_if_needed(state_dir, cancel_event, pause_event)
            with ctrl._in_flight_gate:
                resp = session.get(meta_url, timeout=CONTROL_TIMEOUT)
            status = getattr(resp, "status_code", 0)
            last_http_status = status or last_http_status
            resp_headers = getattr(resp, "headers", {}) or {}

            if status == 403:
                code, msg, req_id = parse_s3_error_details(getattr(resp, "text", "") or "")
                raise UploadProtocolError(
                    f"Metadata IA rejeitada com HTTP 403 ({code or 'AccessDenied'}): {msg}",
                    response=resp,
                    code=code or "AccessDenied",
                    request_id=req_id,
                    status_code=403,
                    endpoint=meta_url,
                    stage=stage,
                )
            elif status == 503:
                saw_transient_or_suspicious = True
                code, msg, req_id = parse_s3_error_details(getattr(resp, "text", "") or "")
                ra = parse_retry_after(resp_headers)
                ctrl.record_congestion(state_dir, 503, code or "SlowDown", req_id, msg, retry_after_s=ra)
                last_detail = f"Metadata IA HTTP 503 ({code or 'SlowDown'})"
            elif status == 429 or status == 404 or status >= 500:
                saw_transient_or_suspicious = True
                last_detail = f"Metadata IA HTTP {status} (indexação/disponibilidade pendente)"
                emit_obs(EVENT_VERIFICATION_METADATA_CHECK, meta_url, status, last_detail)
            elif status == 200:
                ctrl.record_success(state_dir)
                data = resp.json()
                files_list = _extract_metadata_files(data)
                if isinstance(files_list, list):
                    matched_entry = None
                    for entry in files_list:
                        if _normalize_remote_name(str(entry.get("name", ""))) == norm_target:
                            matched_entry = entry
                            break
                    if matched_entry is not None:
                        meta_found_this_round = True
                        remote_size = int(matched_entry.get("size") or -1)
                        remote_md5 = str(matched_entry.get("md5") or "").strip().lower()
                        last_meta_size = remote_size
                        last_meta_md5 = remote_md5

                        emit_obs(
                            EVENT_VERIFICATION_METADATA_CHECK,
                            meta_url,
                            200,
                            f"Metadata IA listou {remote_name} (size={remote_size}, md5={remote_md5 or 'pendente'}).",
                            content_length=remote_size,
                            remote_md5=remote_md5,
                        )

                        # Divergência de MD5 na Metadata IA é definitiva
                        if remote_md5 and expected_md5 and remote_md5 != expected_md5.lower():
                            emit_obs(
                                EVENT_VERIFICATION_REMOTE_MISMATCH,
                                meta_url,
                                200,
                                f"MD5 divergente na Metadata IA: local={expected_md5}, remoto={remote_md5}.",
                                content_length=remote_size,
                                remote_md5=remote_md5,
                            )
                            raise IntegrityVerificationError(
                                f"MD5 divergente em {remote_name}: local={expected_md5}, remoto={remote_md5} [endpoint={meta_url}].",
                                status_code=200,
                                endpoint=meta_url,
                                identifier=identifier,
                                object_key=remote_name,
                            )

                        if remote_size != expected_size:
                            meta_divergent_this_round = True
                            last_detail = (
                                f"Metadata IA reportou size={remote_size} != local={expected_size} "
                                f"(S3 size={last_s3_length})."
                            )
                            emit_obs(
                                EVENT_VERIFICATION_REMOTE_MISMATCH,
                                meta_url,
                                200,
                                last_detail,
                                content_length=remote_size,
                                remote_md5=remote_md5,
                            )
                            # Se AMBOS S3 HEAD e Metadata IA confirmam tamanho divergente -> falha real
                            if s3_divergent_this_round:
                                raise IntegrityVerificationError(
                                    f"Divergência real confirmada por S3 (size={last_s3_length}) e Metadata IA "
                                    f"(size={remote_size}) para {remote_name} (esperado={expected_size}).",
                                    status_code=200,
                                    endpoint=meta_url,
                                    identifier=identifier,
                                    object_key=remote_name,
                                )
                        elif not expected_md5 or remote_md5 == expected_md5.lower():
                            # Tamanho e MD5 confirmados pela Metadata IA!
                            ev_name = EVENT_VERIFICATION_RECOVERED if saw_transient_or_suspicious else EVENT_VERIFICATION_CONFIRMED
                            emit_obs(
                                ev_name,
                                meta_url,
                                200,
                                "Integridade confirmada via Metadata IA (tamanho + MD5).",
                                content_length=remote_size,
                                etag=last_s3_etag,
                                remote_md5=remote_md5,
                            )
                            return {
                                "verified": True,
                                "method": "metadata_api",
                                "remote_size": remote_size,
                                "remote_md5": remote_md5,
                                "attempts": attempt,
                                "recovered": saw_transient_or_suspicious,
                            }
                        else:
                            last_detail = f"Metadata IA confirmou size={remote_size}, aguardando MD5 remoto."
                    else:
                        saw_transient_or_suspicious = True
                        last_detail = f"Arquivo {remote_name} ainda não listado em {meta_url}."
                        emit_obs(EVENT_VERIFICATION_METADATA_CHECK, meta_url, 200, last_detail)
                else:
                    saw_transient_or_suspicious = True
                    last_detail = "Metadata IA ainda sem lista de arquivos."
        except (UploadCancelledError, UploadPausedError, IntegrityVerificationError):
            raise
        except UploadProtocolError as exc:
            if exc.status_code == 403:
                raise
            saw_transient_or_suspicious = True
            last_detail = str(exc)
        except Exception as exc:
            saw_transient_or_suspicious = True
            last_detail = f"Metadata IA erro de rede: {type(exc).__name__}: {exc}"
            on_log(f"{last_detail} | endpoint={meta_url}")

        # 3) Verifica orçamento de tentativas e tempo antes de agendar próxima tentativa
        if attempt_limit is not None and attempt >= attempt_limit:
            break
        remaining_budget = deadline - time.monotonic()
        if remaining_budget <= 0:
            break

        if poll_interval is not None:
            wait_s = min(float(poll_interval), remaining_budget)
        else:
            cap = min(max_delay_s, initial_delay_s * (2 ** min(attempt - 1, 6)))
            wait_s = min(random.uniform(cap * 0.6, cap), remaining_budget)

        if wait_s > 0:
            emit_obs(
                EVENT_VERIFICATION_RETRY_SCHEDULED,
                meta_url,
                last_http_status,
                f"Próxima verificação agendada em {wait_s:.1f}s (PENDING_VERIFICATION).",
                content_length=last_meta_size if last_meta_size is not None else last_s3_length,
                etag=last_s3_etag,
                remote_md5=last_meta_md5,
            )
            sleep_with_cancel(wait_s, cancel_event, pause_event)

    # Esgotou janela operacional: NUNCA declarar FAILED por 404/propagação/resposta suspeita isolada!
    emit_obs(
        EVENT_VERIFICATION_DEFERRED,
        meta_url,
        last_http_status,
        f"Janela de verificação esgotada; preservando estado para recuperação ({last_detail}).",
        content_length=last_meta_size if last_meta_size is not None else last_s3_length,
        etag=last_s3_etag,
        remote_md5=last_meta_md5,
    )
    emit_obs(
        EVENT_RECOVERY_REQUIRED,
        meta_url,
        last_http_status,
        "Transicionando para RECOVERY_REQUIRED / PENDING_VERIFICATION sem descartar partes.",
        content_length=last_meta_size if last_meta_size is not None else last_s3_length,
        etag=last_s3_etag,
        remote_md5=last_meta_md5,
    )
    raise RecoveryRequiredError(
        f"Verificação adiada para {remote_name} (S3={last_s3_length}, Metadata={last_meta_size}): {last_detail or 'tempo limite atingido'}.",
        status_code=last_http_status,
        endpoint=meta_url,
        identifier=identifier,
        stage=STATE_PENDING_VERIFICATION,
        verification_status=STATE_PENDING_VERIFICATION,
    )
