import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import internetarchive as ia

from .consolidation import (
    complete_multipart_upload,
    initiate_multipart_upload,
    upload_multipart_part,
    upload_single_put,
)
from .models import (
    EVENT_MULTIPART_COMPLETION_CONFIRMED,
    MULTIPART_PART_SIZE_BYTES,
    MULTIPART_THRESHOLD_BYTES,
    STATE_COMPLETED,
    STATE_FAILED,
    STATE_FINALIZED,
    STATE_FINALIZING,
    STATE_PARTS_COMPLETED,
    STATE_PENDING,
    STATE_PENDING_VERIFICATION,
    STATE_RECOVERY_REQUIRED,
    STATE_RETRYING_VERIFICATION,
    STATE_UPLOADED,
    STATE_UPLOADING,
    STATE_VERIFIED,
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
    compute_file_md5,
    default_state_dir,
    load_job_state,
    save_job_state_atomic,
    state_file_path,
)
from .transport import CongestionController
from .verification import verify_remote_file_integrity


def create_initial_state(
    job_id: str,
    identifier: str,
    files_spec: List[Dict[str, str]],
    metadata: Dict[str, Any],
    queue_derive: bool,
    multipart_threshold: int,
    part_size: int,
) -> Dict[str, Any]:
    files_state: List[Dict[str, Any]] = []
    for spec in files_spec:
        local_path = spec["path"]
        remote_name = spec.get("remote_name") or os.path.basename(local_path)
        size = os.path.getsize(local_path) if os.path.isfile(local_path) else 0
        files_state.append({
            "identifier": identifier,
            "object_key": remote_name,
            "local_file_path": local_path,
            "local_file_size": size,
            "local_md5": "",
            # Aliases legados preservados para compatibilidade retroativa
            "path": local_path,
            "name": remote_name,
            "size": size,
            "md5": "",
            "content_md5_b64": "",
            "mode": "multipart" if size >= multipart_threshold else "single",
            "upload_id": "",
            "completed_parts": {},
            "consolidation_dispatched": False,
            "consolidation_completed": False,
            "multipart_completion_confirmed": False,
            "consolidation_confirmed_at": 0.0,
            "server_confirmed": False,
            "verification_status": STATE_PENDING,
            "verification_attempts": 0,
            "last_verification_error": "",
            "last_remote_content_length": None,
            "last_remote_md5": "",
            "last_verification_timestamp": 0.0,
            "remote_size": 0,
            "remote_md5": "",
            "verify_method": "",
            "state": STATE_PENDING,
        })
    return {
        "job_id": job_id,
        "identifier": identifier,
        "metadata": metadata,
        "queue_derive": queue_derive,
        "multipart_threshold": multipart_threshold,
        "part_size": part_size,
        "job_status": STATE_PENDING,
        "created_at": time.time(),
        "updated_at": time.time(),
        "files": files_state,
    }


def _normalize_file_state(f_state: Dict[str, Any], identifier: str) -> None:
    # Garante compatibilidade com estados persistidos em versões anteriores (v2.5–v2.8).
    if "local_file_path" not in f_state and "path" in f_state:
        f_state["local_file_path"] = f_state["path"]
    if "path" not in f_state and "local_file_path" in f_state:
        f_state["path"] = f_state["local_file_path"]
    if "object_key" not in f_state and "name" in f_state:
        f_state["object_key"] = f_state["name"]
    if "name" not in f_state and "object_key" in f_state:
        f_state["name"] = f_state["object_key"]
    if "local_file_size" not in f_state and "size" in f_state:
        f_state["local_file_size"] = f_state["size"]
    if "local_md5" not in f_state and "md5" in f_state:
        f_state["local_md5"] = f_state["md5"]
    if "identifier" not in f_state:
        f_state["identifier"] = identifier
    if "multipart_completion_confirmed" not in f_state:
        f_state["multipart_completion_confirmed"] = bool(f_state.get("consolidation_completed"))
    if "verification_status" not in f_state:
        if f_state.get("server_confirmed") or f_state.get("state") in (STATE_COMPLETED, STATE_VERIFIED):
            f_state["verification_status"] = STATE_VERIFIED
        else:
            f_state["verification_status"] = STATE_PENDING
    f_state.setdefault("verification_attempts", 0)
    f_state.setdefault("last_verification_error", "")
    f_state.setdefault("last_remote_content_length", None)
    f_state.setdefault("last_remote_md5", f_state.get("remote_md5", ""))
    f_state.setdefault("last_verification_timestamp", 0.0)
    f_state.setdefault("consolidation_confirmed_at", 0.0)


def compute_already_confirmed_bytes(state: Dict[str, Any]) -> Tuple[int, int]:
    confirmed = 0
    transmitted = 0
    for f in state.get("files", []):
        if f.get("server_confirmed") or f.get("state") in (STATE_COMPLETED, STATE_VERIFIED):
            sz = int(f.get("local_file_size") or f.get("size") or 0)
            confirmed += sz
            transmitted += sz
        else:
            for p_info in (f.get("completed_parts") or {}).values():
                p_sz = int(p_info.get("size") or 0)
                confirmed += p_sz
                transmitted += p_sz
    return confirmed, transmitted


def run_resumable_upload(
    config_path: str,
    job_id: str,
    identifier: str,
    files_spec: List[Dict[str, str]],
    metadata: Dict[str, Any],
    queue_derive: bool,
    cancel_event: threading.Event,
    emit_cb: Callable[[Dict[str, Any]], None],
    session: Any = None,
    state_dir: Optional[str] = None,
    multipart_threshold: int = MULTIPART_THRESHOLD_BYTES,
    part_size: int = MULTIPART_PART_SIZE_BYTES,
    is_resume: bool = False,
    pause_event: Optional[threading.Event] = None,
    congestion_ctrl: Optional[CongestionController] = None,
    verify_timeout_s: float = VERIFY_TIMEOUT_SECONDS,
    verify_initial_delay_s: float = VERIFY_INITIAL_DELAY_SECONDS,
    verify_max_delay_s: float = VERIFY_MAX_DELAY_SECONDS,
    verify_max_attempts: int = VERIFY_MAX_ATTEMPTS,
) -> Dict[str, Any]:
    resolved_state_dir = state_dir or default_state_dir(config_path)
    s_path = state_file_path(resolved_state_dir, job_id)

    if is_resume:
        state = load_job_state(s_path)
        if state is None:
            raise FileNotFoundError(f"Estado local de upload não encontrado para job {job_id}.")
        identifier = state["identifier"]
        metadata = state.get("metadata") or {}
        queue_derive = bool(state.get("queue_derive", True))
        part_size = int(state.get("part_size") or part_size)
        multipart_threshold = int(state.get("multipart_threshold") or multipart_threshold)
    else:
        state = create_initial_state(
            job_id=job_id,
            identifier=identifier,
            files_spec=files_spec,
            metadata=metadata,
            queue_derive=queue_derive,
            multipart_threshold=multipart_threshold,
            part_size=part_size,
        )
        save_job_state_atomic(s_path, state)

    files_list = state["files"]
    for fs in files_list:
        _normalize_file_state(fs, identifier)

    total_files = len(files_list)
    total_bytes = sum(max(0, int(f.get("local_file_size") or f.get("size") or 0)) for f in files_list)
    confirmed_init, transmitted_init = compute_already_confirmed_bytes(state)

    tracker: Dict[str, Any] = {
        "bytes_sent": transmitted_init,
        "confirmed_bytes": confirmed_init,
        "total_bytes": total_bytes,
        "ema_speed": 0.0,
        "last_sample_time": time.monotonic(),
        "last_sample_bytes": transmitted_init,
        "current_file": "",
        "file_index": 0,
        "total_files": total_files,
        "phase": "PREPARING",
    }

    def emit(status: str, phase: str, message: str = "", cooldown_seconds: int = 0) -> None:
        tracker["phase"] = phase
        sent = min(tracker["bytes_sent"], total_bytes) if total_bytes > 0 else 0
        confirmed = min(tracker["confirmed_bytes"], total_bytes) if total_bytes > 0 else 0
        pct = (sent / total_bytes * 100.0) if total_bytes > 0 else 0.0
        speed = tracker["ema_speed"] if status == STATE_UPLOADING else 0.0
        remaining = max(0, total_bytes - sent)
        eta = int(remaining / speed) if (status == STATE_UPLOADING and speed > 100) else -1
        emit_cb({
            "job_id": job_id,
            "identifier": identifier,
            "status": status,
            "phase": phase,
            "bytes_sent": sent,
            "confirmed_bytes": confirmed,
            "total_bytes": total_bytes,
            "percent": round(pct, 2),
            "speed_bps": int(speed),
            "eta_seconds": eta,
            "cooldown_seconds": cooldown_seconds,
            "current_file": tracker["current_file"],
            "file_index": tracker["file_index"],
            "total_files": total_files,
            "resumable": True,
            "message": message,
        })

    def on_cooldown_tick(rem_s: int, circuit_open: bool, msg: str) -> None:
        phase = "CIRCUIT_OPEN" if circuit_open else "CONGESTION_COOLDOWN"
        emit("COOLDOWN", phase, msg, cooldown_seconds=rem_s)

    state["job_status"] = "ACTIVE"
    save_job_state_atomic(s_path, state)

    if session is None:
        emit("PREPARING", "SESSION", f"Iniciando sessão (internetarchive {getattr(ia, '__version__', '?')})...")
        session = ia.get_session(config_file=config_path)

    for idx, f_state in enumerate(files_list, start=1):
        if cancel_event.is_set():
            raise UploadCancelledError("Upload cancelado pelo usuário.")

        local_path = f_state["local_file_path"]
        remote_name = f_state["object_key"]
        tracker["current_file"] = remote_name
        tracker["file_index"] = idx

        if f_state.get("server_confirmed") or f_state.get("state") in (STATE_COMPLETED, STATE_VERIFIED):
            emit(STATE_UPLOADING, "RESUMING", f"Pulando {remote_name} ({idx}/{total_files}) — já verificado no servidor.")
            continue

        already_finalized = bool(
            f_state.get("multipart_completion_confirmed")
            or f_state.get("consolidation_completed")
            or f_state.get("state") in (
                STATE_FINALIZING,
                STATE_FINALIZED,
                STATE_VERIFYING,
                STATE_PENDING_VERIFICATION,
                STATE_RETRYING_VERIFICATION,
                STATE_RECOVERY_REQUIRED,
            )
        )
        parts_already_uploaded = already_finalized or f_state.get("state") in (STATE_UPLOADED, STATE_PARTS_COMPLETED)

        local_md5 = f_state.get("local_md5") or f_state.get("md5") or ""
        actual_size = int(f_state.get("local_file_size") or f_state.get("size") or 0)
        content_md5_b64 = f_state.get("content_md5_b64") or ""

        if os.path.isfile(local_path):
            emit("PREPARING", "HASHING_LOCAL", f"Verificando MD5 local de {remote_name} ({idx}/{total_files})...")
            computed_md5, computed_size, computed_b64 = compute_file_md5(local_path, cancel_event)
            if local_md5 and (local_md5 != computed_md5 or actual_size != computed_size):
                if already_finalized:
                    raise IntegrityVerificationError(
                        f"Arquivo local {remote_name} foi modificado após consolidação; não é seguro retomar.",
                        identifier=identifier,
                        object_key=remote_name,
                    )
                f_state["upload_id"] = ""
                f_state["completed_parts"] = {}
                f_state["consolidation_dispatched"] = False
                f_state["consolidation_completed"] = False
                f_state["multipart_completion_confirmed"] = False
                f_state["server_confirmed"] = False
                f_state["verification_status"] = STATE_PENDING
                f_state["state"] = STATE_UPLOADING
                emit("PREPARING", "HASHING_LOCAL", f"Arquivo {remote_name} foi alterado localmente; reiniciando estado desse arquivo.")
            local_md5 = computed_md5
            actual_size = computed_size
            content_md5_b64 = computed_b64
            f_state["local_md5"] = local_md5
            f_state["md5"] = local_md5
            f_state["local_file_size"] = actual_size
            f_state["size"] = actual_size
            f_state["content_md5_b64"] = content_md5_b64
            f_state["mode"] = "multipart" if actual_size >= multipart_threshold else "single"
            save_job_state_atomic(s_path, state)
        elif not already_finalized:
            raise FileNotFoundError(f"Arquivo local não encontrado para envio/retomada: {local_path}")

        is_first = idx == 1
        is_last = idx == total_files
        item_metadata = metadata if (is_first and bool(metadata)) else None

        # Se retomando estado finalizado/ambíguo, reconcilia primeiro no remoto antes de qualquer ação
        if already_finalized and is_resume:
            f_state["verification_status"] = STATE_VERIFYING
            f_state["state"] = STATE_VERIFYING
            save_job_state_atomic(s_path, state)

        if f_state["mode"] == "multipart":
            total_parts = max(1, (actual_size + part_size - 1) // part_size)

            if not parts_already_uploaded:
                upload_id = f_state.get("upload_id") or ""
                if not upload_id:
                    emit(STATE_UPLOADING, "MULTIPART_INIT", f"Iniciando multipart S3 para {remote_name} ({total_parts} partes)...")
                    upload_id = initiate_multipart_upload(
                        session=session,
                        identifier=identifier,
                        remote_name=remote_name,
                        metadata=item_metadata,
                        queue_derive=(queue_derive and is_last),
                        file_size=actual_size,
                        cancel_event=cancel_event,
                        on_log=lambda msg: emit(STATE_UPLOADING, "MULTIPART_INIT", msg),
                        state_dir=resolved_state_dir,
                        pause_event=pause_event,
                        on_cooldown_tick=on_cooldown_tick,
                        congestion_ctrl=congestion_ctrl,
                        auto_make_bucket=bool(item_metadata),
                    )
                    f_state["upload_id"] = upload_id
                    f_state["state"] = STATE_UPLOADING
                    save_job_state_atomic(s_path, state)
                else:
                    done_parts = len(f_state.get("completed_parts") or {})
                    emit(STATE_UPLOADING, "MULTIPART_RESUME", f"Retomando multipart de {remote_name}: {done_parts}/{total_parts} partes já enviadas.")

                def _upload_all_parts() -> None:
                    nonlocal upload_id
                    completed = f_state.setdefault("completed_parts", {})
                    with open(local_path, "rb") as fh:
                        for part_num in range(1, total_parts + 1):
                            if cancel_event.is_set():
                                raise UploadCancelledError("Upload cancelado pelo usuário.")
                            p_key = str(part_num)
                            if p_key in completed and completed[p_key].get("etag"):
                                continue
                            offset = (part_num - 1) * part_size
                            fh.seek(offset)
                            chunk = fh.read(part_size)
                            emit(
                                STATE_UPLOADING,
                                "UPLOADING_PART",
                                f"Enviando {remote_name} • parte {part_num}/{total_parts} ({len(chunk)} bytes)...",
                            )
                            etag = upload_multipart_part(
                                session=session,
                                identifier=identifier,
                                remote_name=remote_name,
                                upload_id=upload_id,
                                part_number=part_num,
                                part_bytes=chunk,
                                tracker=tracker,
                                cancel_event=cancel_event,
                                on_update=lambda: emit(STATE_UPLOADING, "UPLOADING_PART", f"Enviando {remote_name} • parte {part_num}/{total_parts}..."),
                                on_log=lambda msg: emit(STATE_UPLOADING, "UPLOADING_PART", msg),
                                state_dir=resolved_state_dir,
                                pause_event=pause_event,
                                on_cooldown_tick=on_cooldown_tick,
                                congestion_ctrl=congestion_ctrl,
                            )
                            completed[p_key] = {"etag": etag, "size": len(chunk)}
                            save_job_state_atomic(s_path, state)
                            emit(
                                STATE_UPLOADING,
                                "UPLOADING_PART",
                                f"Parte {part_num}/{total_parts} de {remote_name} confirmada (ETag={etag[:12]}...).",
                            )

                try:
                    _upload_all_parts()
                except UploadProtocolError as exc:
                    if exc.code == "NoSuchUpload":
                        emit(STATE_UPLOADING, "MULTIPART_INIT", f"Sessão multipart expirada para {remote_name}; reiniciando multipart...")
                        f_state["upload_id"] = ""
                        f_state["completed_parts"] = {}
                        save_job_state_atomic(s_path, state)
                        tracker["confirmed_bytes"], tracker["bytes_sent"] = compute_already_confirmed_bytes(state)
                        upload_id = initiate_multipart_upload(
                            session=session,
                            identifier=identifier,
                            remote_name=remote_name,
                            metadata=item_metadata,
                            queue_derive=(queue_derive and is_last),
                            file_size=actual_size,
                            cancel_event=cancel_event,
                            on_log=lambda msg: emit(STATE_UPLOADING, "MULTIPART_INIT", msg),
                            state_dir=resolved_state_dir,
                            pause_event=pause_event,
                            on_cooldown_tick=on_cooldown_tick,
                            congestion_ctrl=congestion_ctrl,
                            auto_make_bucket=bool(item_metadata),
                        )
                        f_state["upload_id"] = upload_id
                        save_job_state_atomic(s_path, state)
                        _upload_all_parts()
                    else:
                        f_state["state"] = STATE_FAILED
                        state["job_status"] = STATE_FAILED
                        save_job_state_atomic(s_path, state)
                        raise

                f_state["state"] = STATE_UPLOADED
                save_job_state_atomic(s_path, state)
                emit(STATE_UPLOADED, STATE_UPLOADED, f"Todas as {total_parts} partes de {remote_name} enviadas com sucesso.")

            # Consolidação (apenas se ainda não confirmada)
            if not f_state.get("multipart_completion_confirmed"):
                parts_pairs = [(int(k), v["etag"]) for k, v in (f_state.get("completed_parts") or {}).items()]
                if not parts_pairs:
                    f_state["state"] = STATE_RECOVERY_REQUIRED
                    state["job_status"] = STATE_RECOVERY_REQUIRED
                    save_job_state_atomic(s_path, state)
                    raise RecoveryRequiredError(
                        f"Estado sem partes registradas para consolidação de {remote_name}.",
                        identifier=identifier,
                        stage=STATE_RECOVERY_REQUIRED,
                    )
                f_state["state"] = STATE_FINALIZING
                f_state["consolidation_dispatched"] = True
                save_job_state_atomic(s_path, state)
                emit(STATE_FINALIZING, STATE_FINALIZING, f"Consolidando {len(parts_pairs)} partes de {remote_name} no servidor...")

                try:
                    complete_multipart_upload(
                        session=session,
                        identifier=identifier,
                        remote_name=remote_name,
                        upload_id=f_state.get("upload_id") or "",
                        parts=parts_pairs,
                        cancel_event=cancel_event,
                        on_log=lambda msg: emit(STATE_FINALIZING, STATE_FINALIZING, msg),
                        state_dir=resolved_state_dir,
                        pause_event=pause_event,
                        on_cooldown_tick=on_cooldown_tick,
                        congestion_ctrl=congestion_ctrl,
                        auto_make_bucket=bool(item_metadata),
                    )
                    now_ts = time.time()
                    f_state["multipart_completion_confirmed"] = True
                    f_state["consolidation_completed"] = True
                    f_state["consolidation_confirmed_at"] = now_ts
                    f_state["state"] = STATE_FINALIZED
                    save_job_state_atomic(s_path, state)
                    emit(
                        STATE_FINALIZED,
                        EVENT_MULTIPART_COMPLETION_CONFIRMED,
                        f"[{EVENT_MULTIPART_COMPLETION_CONFIRMED}] job={job_id} | file={remote_name} | id={identifier} | "
                        f"Consolidação de {len(parts_pairs)} partes confirmada pelo servidor.",
                    )
                except UploadProtocolError as exc:
                    # CompleteMultipartUpload ambíguo / NoSuchUpload após envio: reconciliar remoto antes de condenar!
                    if exc.code == "NoSuchUpload" and f_state.get("consolidation_dispatched"):
                        f_state["multipart_completion_confirmed"] = True
                        f_state["consolidation_completed"] = True
                        f_state["consolidation_confirmed_at"] = time.time()
                        f_state["state"] = STATE_FINALIZED
                        save_job_state_atomic(s_path, state)
                        emit(
                            STATE_FINALIZED,
                            STATE_FINALIZED,
                            f"Sessão {remote_name} já finalizada no gateway S3; iniciando reconciliação remota...",
                        )
                    else:
                        f_state["state"] = STATE_RECOVERY_REQUIRED
                        f_state["last_verification_error"] = str(exc)
                        state["job_status"] = STATE_RECOVERY_REQUIRED
                        save_job_state_atomic(s_path, state)
                        raise RecoveryRequiredError(
                            f"Consolidação ambígua para {remote_name} (ETags preservados para reconciliação): {exc}",
                            status_code=exc.status_code,
                            endpoint=exc.endpoint,
                            identifier=identifier,
                            stage=STATE_FINALIZING,
                        ) from exc
        else:
            if not parts_already_uploaded:
                emit(STATE_UPLOADING, "UPLOADING_SINGLE", f"Enviando {remote_name} ({actual_size} bytes)...")
                upload_single_put(
                    session=session,
                    identifier=identifier,
                    remote_name=remote_name,
                    local_path=local_path,
                    file_size=actual_size,
                    content_md5_b64=content_md5_b64,
                    metadata=item_metadata,
                    queue_derive=(queue_derive and is_last),
                    tracker=tracker,
                    cancel_event=cancel_event,
                    on_update=lambda: emit(STATE_UPLOADING, "UPLOADING_SINGLE", f"Enviando {remote_name}..."),
                    on_log=lambda msg: emit(STATE_UPLOADING, "UPLOADING_SINGLE", msg),
                    state_dir=resolved_state_dir,
                    pause_event=pause_event,
                    on_cooldown_tick=on_cooldown_tick,
                    congestion_ctrl=congestion_ctrl,
                    auto_make_bucket=bool(item_metadata),
                )
                f_state["multipart_completion_confirmed"] = True
                f_state["consolidation_completed"] = True
                f_state["consolidation_confirmed_at"] = time.time()
                f_state["state"] = STATE_FINALIZED
                save_job_state_atomic(s_path, state)

        # Etapa independente de verificação (nunca converte indisponibilidade temporária em FAILED)
        f_state["state"] = STATE_VERIFYING
        f_state["verification_status"] = STATE_VERIFYING
        save_job_state_atomic(s_path, state)
        emit(STATE_VERIFYING, STATE_VERIFYING, f"Validando integridade remota (tamanho + MD5) de {remote_name}...")

        def _on_verify_stage(new_stage: str, msg: str) -> None:
            f_state["state"] = new_stage
            f_state["verification_status"] = new_stage
            f_state["last_verification_timestamp"] = time.time()
            save_job_state_atomic(s_path, state)
            emit(new_stage, new_stage, msg)

        def _on_verify_event(ev: Dict[str, Any]) -> None:
            f_state["verification_attempts"] = int(ev.get("attempt") or f_state.get("verification_attempts") or 0)
            f_state["last_verification_timestamp"] = time.time()
            if ev.get("content_length") is not None:
                f_state["last_remote_content_length"] = ev.get("content_length")
            if ev.get("remote_md5"):
                f_state["last_remote_md5"] = ev.get("remote_md5")
            if ev.get("event") in ("VERIFICATION_HEAD_404", "VERIFICATION_SUSPICIOUS_LENGTH", "VERIFICATION_REMOTE_MISMATCH"):
                f_state["last_verification_error"] = str(ev.get("reason") or "")
            save_job_state_atomic(s_path, state)

        try:
            verification = verify_remote_file_integrity(
                session=session,
                identifier=identifier,
                remote_name=remote_name,
                expected_size=actual_size,
                expected_md5=local_md5,
                cancel_event=cancel_event,
                on_log=lambda msg: emit(
                    f_state.get("verification_status") or STATE_VERIFYING,
                    f_state.get("verification_status") or STATE_VERIFYING,
                    msg,
                ),
                verify_timeout_s=verify_timeout_s,
                initial_delay_s=verify_initial_delay_s,
                max_delay_s=verify_max_delay_s,
                max_attempts=verify_max_attempts,
                pause_event=pause_event,
                state_dir=resolved_state_dir,
                congestion_ctrl=congestion_ctrl,
                on_stage_change=_on_verify_stage,
                on_event=_on_verify_event,
                is_multipart=(f_state["mode"] == "multipart"),
                job_id=job_id,
                consolidation_confirmed_at=f_state.get("consolidation_confirmed_at") or None,
            )
        except RecoveryRequiredError as exc:
            f_state["state"] = STATE_RECOVERY_REQUIRED
            f_state["verification_status"] = exc.verification_status or STATE_PENDING_VERIFICATION
            f_state["last_verification_error"] = str(exc)
            f_state["last_verification_timestamp"] = time.time()
            state["job_status"] = STATE_RECOVERY_REQUIRED
            save_job_state_atomic(s_path, state)
            emit(STATE_RECOVERY_REQUIRED, STATE_RECOVERY_REQUIRED, str(exc))
            raise
        except IntegrityVerificationError as exc:
            f_state["state"] = STATE_FAILED
            f_state["verification_status"] = STATE_FAILED
            f_state["last_verification_error"] = str(exc)
            f_state["last_verification_timestamp"] = time.time()
            state["job_status"] = STATE_FAILED
            save_job_state_atomic(s_path, state)
            raise
        except UploadProtocolError as exc:
            if exc.status_code == 403:
                f_state["state"] = STATE_FAILED
                f_state["verification_status"] = STATE_FAILED
                f_state["last_verification_error"] = str(exc)
                state["job_status"] = STATE_FAILED
                save_job_state_atomic(s_path, state)
                raise
            f_state["state"] = STATE_RECOVERY_REQUIRED
            f_state["verification_status"] = STATE_PENDING_VERIFICATION
            f_state["last_verification_error"] = str(exc)
            state["job_status"] = STATE_RECOVERY_REQUIRED
            save_job_state_atomic(s_path, state)
            raise RecoveryRequiredError(
                f"Erro transitório durante verificação de {remote_name} (partes preservadas): {exc}",
                status_code=exc.status_code,
                endpoint=exc.endpoint,
                identifier=identifier,
                stage=STATE_RECOVERY_REQUIRED,
            ) from exc

        f_state["server_confirmed"] = True
        f_state["remote_size"] = verification["remote_size"]
        f_state["remote_md5"] = verification.get("remote_md5", "")
        f_state["last_remote_content_length"] = verification["remote_size"]
        f_state["last_remote_md5"] = verification.get("remote_md5", "")
        f_state["verify_method"] = verification.get("method", "")
        f_state["verification_status"] = STATE_VERIFIED
        f_state["last_verification_error"] = ""
        f_state["last_verification_timestamp"] = time.time()
        f_state["state"] = STATE_VERIFIED
        save_job_state_atomic(s_path, state)

        tracker["confirmed_bytes"], tracker["bytes_sent"] = compute_already_confirmed_bytes(state)
        emit(
            STATE_VERIFYING,
            STATE_VERIFIED,
            f"Integridade verificada: {remote_name} ({actual_size} bytes, método={verification['method']}).",
        )

    if not all(f.get("server_confirmed") for f in files_list):
        raise IntegrityVerificationError("Nem todos os arquivos tiveram confirmação remota do servidor.")

    state["job_status"] = STATE_COMPLETED
    save_job_state_atomic(s_path, state)
    emit(STATE_COMPLETED, STATE_VERIFIED, f"Item publicado e verificado em archive.org/details/{identifier}")
    return {
        "ok": True,
        "url": f"https://archive.org/details/{identifier}",
        "state_path": s_path,
        "confirmed_files": len(files_list),
    }
