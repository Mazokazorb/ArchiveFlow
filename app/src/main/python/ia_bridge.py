import configparser
import json
import os
import threading
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Set

import internetarchive as ia
import upload_engine

_CANCEL_FLAGS: Dict[str, threading.Event] = {}
_PAUSE_FLAGS: Dict[str, threading.Event] = {}
_CANCEL_LOCK = threading.Lock()


def _get_cancel_event(job_id: str) -> threading.Event:
    with _CANCEL_LOCK:
        ev = _CANCEL_FLAGS.get(job_id)
        if ev is None:
            ev = threading.Event()
            _CANCEL_FLAGS[job_id] = ev
        return ev


def _get_pause_event(job_id: str) -> threading.Event:
    with _CANCEL_LOCK:
        ev = _PAUSE_FLAGS.get(job_id)
        if ev is None:
            ev = threading.Event()
            _PAUSE_FLAGS[job_id] = ev
        return ev


def cancel_job(job_id: str) -> bool:
    with _CANCEL_LOCK:
        ev = _CANCEL_FLAGS.get(job_id)
        if ev is not None:
            ev.set()
            return True
    return False


def pause_job(job_id: str) -> bool:
    with _CANCEL_LOCK:
        ev = _PAUSE_FLAGS.get(job_id)
        if ev is not None:
            ev.set()
            return True
    return False


def clear_job_flag(job_id: str) -> None:
    with _CANCEL_LOCK:
        _CANCEL_FLAGS.pop(job_id, None)
        _PAUSE_FLAGS.pop(job_id, None)


def _resolve_whoami_email(config_path: str, session: Any = None) -> str:
    try:
        sess = session or ia.get_session(config_file=config_path)
        who = sess.whoami()
        if isinstance(who, dict):
            resolved = str(who.get("email") or who.get("screenname") or "").strip()
            if resolved:
                cp = configparser.ConfigParser()
                if os.path.exists(config_path):
                    cp.read(config_path, encoding="utf-8")
                if not cp.has_section("general"):
                    cp.add_section("general")
                cp.set("general", "screenname", resolved)
                with open(config_path, "w", encoding="utf-8") as fh:
                    cp.write(fh)
                return resolved
    except Exception:
        pass
    return ""


def _read_config_info(config_path: str) -> Dict[str, Any]:
    if not os.path.exists(config_path):
        return {"authenticated": False}
    cp = configparser.ConfigParser()
    cp.read(config_path, encoding="utf-8")
    access = cp.get("s3", "access", fallback="").strip()
    secret = cp.get("s3", "secret", fallback="").strip()
    email = cp.get("general", "screenname", fallback="").strip()
    if not email:
        email = cp.get("cookies", "logged-in-user", fallback="").strip()
    if access and secret:
        if not email or "@" not in email:
            resolved = _resolve_whoami_email(config_path)
            if resolved:
                email = resolved
        return {
            "authenticated": True,
            "email": email or "Conta S3",
            "access_key_preview": f"{access[:4]}...{access[-4:]}" if len(access) > 8 else "****",
        }
    return {"authenticated": False}


def check_session(config_path: str) -> str:
    try:
        return json.dumps(_read_config_info(config_path))
    except Exception as exc:
        return json.dumps({"authenticated": False, "error": str(exc)})


def login_with_credentials(config_path: str, email: str, password: str) -> str:
    try:
        os.makedirs(os.path.dirname(config_path), exist_ok=True)
        ia.configure(email.strip(), password, config_file=config_path)
        info = _read_config_info(config_path)
        if not info.get("authenticated"):
            return json.dumps({"ok": False, "error": "Falha ao obter chaves S3 do Archive.org."})
        cp = configparser.ConfigParser()
        cp.read(config_path, encoding="utf-8")
        if not cp.has_section("general"):
            cp.add_section("general")
        cp.set("general", "screenname", email.strip())
        with open(config_path, "w", encoding="utf-8") as fh:
            cp.write(fh)
        info["email"] = email.strip()
        info["ok"] = True
        return json.dumps(info)
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})


def login_with_s3_keys(config_path: str, access_key: str, secret_key: str, email: str = "") -> str:
    try:
        os.makedirs(os.path.dirname(config_path), exist_ok=True)
        cp = configparser.ConfigParser()
        cp["s3"] = {
            "access": access_key.strip(),
            "secret": secret_key.strip(),
        }
        if email.strip():
            cp["general"] = {"screenname": email.strip()}
        with open(config_path, "w", encoding="utf-8") as fh:
            cp.write(fh)

        session = ia.get_session(config_file=config_path)
        if not session.access_key or not session.secret_key:
            return json.dumps({"ok": False, "error": "Chaves S3 inválidas."})
        info = _read_config_info(config_path)
        info["ok"] = True
        return json.dumps(info)
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})


def logout(config_path: str) -> str:
    try:
        if os.path.exists(config_path):
            os.remove(config_path)
        return json.dumps({"ok": True})
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})


def check_identifier_available(config_path: str, identifier: str) -> str:
    try:
        session = ia.get_session(config_file=config_path) if os.path.exists(config_path) else ia.get_session()
        item = session.get_item(identifier.strip())
        return json.dumps({
            "ok": True,
            "exists": bool(item.exists),
            "identifier": identifier.strip(),
        })
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})


def _deleted_cache_path(config_path: str) -> str:
    return os.path.join(os.path.dirname(config_path), "deleted_items.json")


def _load_deleted_set(config_path: str) -> Set[str]:
    path = _deleted_cache_path(config_path)
    if not os.path.exists(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return {str(x) for x in data if x}
    except Exception:
        pass
    return set()


def _save_deleted_set(config_path: str, items: Set[str]) -> None:
    path = _deleted_cache_path(config_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(sorted(items), fh)


def _mark_deleted(config_path: str, identifier: str) -> None:
    deleted = _load_deleted_set(config_path)
    deleted.add(identifier.strip())
    _save_deleted_set(config_path, deleted)


def _unmark_deleted(config_path: str, identifier: str) -> None:
    deleted = _load_deleted_set(config_path)
    ident = identifier.strip()
    if ident in deleted:
        deleted.discard(ident)
        _save_deleted_set(config_path, deleted)


def delete_item(config_path: str, identifier: str) -> str:
    ident = identifier.strip()
    try:
        session = ia.get_session(config_file=config_path)
        item = session.get_item(ident)
        if not item.exists:
            _mark_deleted(config_path, ident)
            return json.dumps({
                "ok": True,
                "identifier": ident,
                "deleted_files": 0,
                "already_gone": True,
            })

        deleted_count = 0
        for f in item.get_files():
            if f.source == "metadata" or f.name.endswith(("_meta.xml", "_files.xml", "_meta.sqlite")):
                continue
            f.delete(cascade_delete=True)
            deleted_count += 1

        _mark_deleted(config_path, ident)
        return json.dumps({
            "ok": True,
            "identifier": ident,
            "deleted_files": deleted_count,
        })
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})


def _extract_identifier(raw_input: str) -> str:
    text = raw_input.strip()
    if text.startswith("http://") or text.startswith("https://"):
        parsed = urllib.parse.urlparse(text)
        parts = [p for p in parsed.path.split("/") if p]
        for marker in ("details", "download", "metadata", "compress"):
            if marker in parts:
                idx = parts.index(marker)
                if idx + 1 < len(parts):
                    return urllib.parse.unquote(parts[idx + 1])
        if parts:
            return urllib.parse.unquote(parts[0])
    return text.strip("/")


def list_item_files(config_path: str, identifier_or_url: str) -> str:
    try:
        identifier = _extract_identifier(identifier_or_url)
        if not identifier:
            return json.dumps({"ok": False, "error": "Identificador ou link inválido."})
        session = ia.get_session(config_file=config_path) if os.path.exists(config_path) else ia.get_session()
        item = session.get_item(identifier)
        if not item.exists:
            return json.dumps({"ok": False, "error": f"Item '{identifier}' não encontrado no Archive.org."})
        title = item.metadata.get("title", identifier)
        if isinstance(title, list) and title:
            title = str(title[0])
        files_out = []
        for f in item.files:
            name = f.get("name", "")
            if not name:
                continue
            try:
                size = int(f.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            files_out.append({
                "name": name,
                "size": size,
                "format": str(f.get("format") or ""),
                "source": str(f.get("source") or ""),
            })
        return json.dumps({
            "ok": True,
            "identifier": identifier,
            "title": str(title),
            "files": files_out,
        })
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})


class _CancelledError(Exception):
    pass


class _ProgressFileWrapper:
    def __init__(self, file_obj, file_size: int, tracker: Dict[str, Any], cancel_event: threading.Event, on_update):
        self._file = file_obj
        self._size = file_size
        self._tracker = tracker
        self._cancel = cancel_event
        self._on_update = on_update

    def __len__(self) -> int:
        return self._size

    def read(self, size: int = -1):
        if self._cancel.is_set():
            raise _CancelledError("Transferência cancelada pelo usuário.")
        chunk = self._file.read(size)
        if chunk:
            now = time.monotonic()
            n = len(chunk)
            self._tracker["bytes_sent"] += n
            dt = now - self._tracker["last_sample_time"]
            if dt >= 0.25:
                delta_bytes = self._tracker["bytes_sent"] - self._tracker["last_sample_bytes"]
                inst_speed = delta_bytes / dt if dt > 0 else 0.0
                prev_speed = self._tracker["ema_speed"]
                ema = inst_speed if prev_speed <= 0 else (0.35 * inst_speed + 0.65 * prev_speed)
                self._tracker["ema_speed"] = ema
                self._tracker["last_sample_time"] = now
                self._tracker["last_sample_bytes"] = self._tracker["bytes_sent"]
                self._on_update()
        return chunk

    def seek(self, offset: int, whence: int = 0):
        pos = self._file.seek(offset, whence)
        if offset == 0 and whence == 0:
            self._tracker["bytes_sent"] = self._tracker["completed_files_bytes"]
            self._tracker["last_sample_bytes"] = self._tracker["completed_files_bytes"]
            self._tracker["last_sample_time"] = time.monotonic()
        return pos

    def tell(self) -> int:
        return self._file.tell()

    def close(self):
        self._file.close()


def _format_exception_details(exc: Exception) -> str:
    parts = [f"Exceção ({type(exc).__name__}): {exc}"]
    resp = getattr(exc, "response", None)
    if resp is not None:
        status = getattr(resp, "status_code", "?")
        body = ""
        try:
            body = (resp.text or "")[:1000].strip()
        except Exception:
            pass
        parts.append(f"HTTP Status: {status}")
        if body:
            parts.append(f"Resposta do servidor: {body}")
    tb = traceback.format_exc().strip()
    if tb:
        parts.append("Traceback:\n" + tb)
    return "\n".join(parts)


def _run_upload_job(
    config_path: str,
    job_id: str,
    identifier: str,
    files_spec: List[Dict[str, str]],
    metadata: Dict[str, Any],
    queue_derive: bool,
    callback: Any,
    is_resume: bool,
) -> str:
    cancel_event = _get_cancel_event(job_id)
    pause_event = _get_pause_event(job_id)
    last_payload: Dict[str, Any] = {
        "job_id": job_id,
        "identifier": identifier,
        "bytes_sent": 0,
        "confirmed_bytes": 0,
        "total_bytes": 0,
        "percent": 0.0,
        "speed_bps": 0,
        "eta_seconds": -1,
        "current_file": "",
        "file_index": 0,
        "total_files": len(files_spec),
        "resumable": True,
    }

    def on_emit(payload: Dict[str, Any]) -> None:
        last_payload.update(payload)
        callback.onProgress(json.dumps(payload))

    try:
        res = upload_engine.run_resumable_upload(
            config_path=config_path,
            job_id=job_id,
            identifier=identifier,
            files_spec=files_spec,
            metadata=metadata,
            queue_derive=queue_derive,
            cancel_event=cancel_event,
            emit_cb=on_emit,
            is_resume=is_resume,
            pause_event=pause_event,
        )
        _unmark_deleted(config_path, last_payload.get("identifier", identifier))
        return json.dumps(res)
    except upload_engine.UploadPausedError as exc:
        s_dir = upload_engine.default_state_dir(config_path)
        s_p = upload_engine.state_file_path(s_dir, job_id)
        st = upload_engine.load_job_state(s_p)
        if st is not None:
            st["job_status"] = "PAUSED"
            upload_engine.save_job_state_atomic(s_p, st)
        last_payload["status"] = "PAUSED"
        last_payload["phase"] = "PAUSED"
        last_payload["speed_bps"] = 0
        last_payload["eta_seconds"] = -1
        last_payload["message"] = str(exc)
        callback.onProgress(json.dumps(last_payload))
        return json.dumps({"ok": False, "paused": True, "error": str(exc)})
    except upload_engine.RecoveryRequiredError as exc:
        last_payload["status"] = "RECOVERY_REQUIRED"
        last_payload["phase"] = "RECOVERY_REQUIRED"
        last_payload["speed_bps"] = 0
        last_payload["eta_seconds"] = -1
        last_payload["message"] = str(exc)
        callback.onProgress(json.dumps(last_payload))
        return json.dumps({"ok": False, "recovery_required": True, "error": str(exc)})
    except (upload_engine.UploadCancelledError, _CancelledError) as exc:
        last_payload["status"] = "CANCELLED"
        last_payload["phase"] = "CANCELLED"
        last_payload["speed_bps"] = 0
        last_payload["eta_seconds"] = -1
        last_payload["message"] = str(exc)
        callback.onProgress(json.dumps(last_payload))
        return json.dumps({"ok": False, "cancelled": True, "error": str(exc)})
    except Exception as exc:
        details = _format_exception_details(exc)
        last_payload["status"] = "FAILED"
        last_payload["phase"] = "FAILED"
        last_payload["speed_bps"] = 0
        last_payload["eta_seconds"] = -1
        last_payload["message"] = details
        callback.onProgress(json.dumps(last_payload))
        return json.dumps({"ok": False, "error": str(exc), "details": details})
    finally:
        clear_job_flag(job_id)


def upload_item(
    config_path: str,
    job_id: str,
    identifier: str,
    files_json: str,
    metadata_json: str,
    queue_derive: bool,
    callback: Any,
) -> str:
    files_spec: List[Dict[str, str]] = json.loads(files_json)
    metadata: Dict[str, Any] = json.loads(metadata_json) if metadata_json else {}
    return _run_upload_job(
        config_path=config_path,
        job_id=job_id,
        identifier=identifier,
        files_spec=files_spec,
        metadata=metadata,
        queue_derive=queue_derive,
        callback=callback,
        is_resume=False,
    )


def resume_upload(config_path: str, job_id: str, callback: Any) -> str:
    return _run_upload_job(
        config_path=config_path,
        job_id=job_id,
        identifier="",
        files_spec=[],
        metadata={},
        queue_derive=True,
        callback=callback,
        is_resume=True,
    )


def list_pending_resumable_jobs(config_path: str) -> str:
    s_dir = upload_engine.default_state_dir(config_path)
    pending: List[str] = []
    if os.path.isdir(s_dir):
        for name in sorted(os.listdir(s_dir)):
            if not name.endswith(".json") or name == "congestion_state.json":
                continue
            full_p = os.path.join(s_dir, name)
            try:
                st = upload_engine.load_job_state(full_p)
                if st and st.get("job_status") in ("ACTIVE", "FINALIZED", "VERIFYING", "PENDING_VERIFICATION", "RECOVERY_REQUIRED"):
                    pending.append(str(st.get("job_id") or name[:-5]))
            except Exception:
                continue
    return json.dumps({"jobs": pending})


def download_item_files(
    config_path: str,
    job_id: str,
    identifier: str,
    files_json: str,
    staging_dir: str,
    callback: Any,
) -> str:
    cancel_event = _get_cancel_event(job_id)
    files_spec: List[Dict[str, Any]] = json.loads(files_json)
    total_files = len(files_spec)
    total_bytes = sum(max(0, int(f.get("size") or 0)) for f in files_spec)

    tracker = {
        "bytes_done": 0,
        "completed_files_bytes": 0,
        "ema_speed": 0.0,
        "last_sample_time": time.monotonic(),
        "last_sample_bytes": 0,
        "current_file": "",
        "file_index": 0,
    }

    def emit(status: str, message: str = ""):
        done = tracker["bytes_done"]
        if total_bytes > 0:
            done = min(done, total_bytes)
            pct = done / total_bytes * 100.0
        else:
            pct = (tracker["file_index"] / total_files * 100.0) if total_files > 0 else 0.0
        speed = tracker["ema_speed"]
        remaining = max(0, total_bytes - done) if total_bytes > 0 else 0
        eta = int(remaining / speed) if (speed > 100 and total_bytes > 0) else -1
        payload = {
            "job_id": job_id,
            "identifier": identifier,
            "status": status,
            "bytes_sent": done,
            "total_bytes": total_bytes,
            "percent": round(pct, 2),
            "speed_bps": int(speed),
            "eta_seconds": eta,
            "current_file": tracker["current_file"],
            "file_index": tracker["file_index"],
            "total_files": total_files,
            "message": message,
        }
        callback.onProgress(json.dumps(payload))

    try:
        os.makedirs(staging_dir, exist_ok=True)
        emit("PREPARING", f"Conectando ao Archive.org para baixar {total_files} arquivo(s)...")
        session = ia.get_session(config_file=config_path) if os.path.exists(config_path) else ia.get_session()

        for idx, f_spec in enumerate(files_spec, start=1):
            if cancel_event.is_set():
                raise _CancelledError("Download cancelado pelo usuário.")

            remote_name = f_spec["name"]
            expected_size = max(0, int(f_spec.get("size") or 0))
            tracker["current_file"] = remote_name
            tracker["file_index"] = idx
            emit("DOWNLOADING", f"Baixando {remote_name} ({idx}/{total_files})...")

            safe_local_name = remote_name.replace("/", "_")
            local_path = os.path.join(staging_dir, safe_local_name)
            encoded_name = urllib.parse.quote(remote_name)
            url = f"https://archive.org/download/{urllib.parse.quote(identifier)}/{encoded_name}"

            with session.get(url, stream=True, timeout=(15, 60)) as resp:
                resp.raise_for_status()
                if expected_size == 0:
                    expected_size = int(resp.headers.get("Content-Length") or 0)
                with open(local_path, "wb") as out_fh:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if cancel_event.is_set():
                            raise _CancelledError("Download cancelado pelo usuário.")
                        if not chunk:
                            continue
                        out_fh.write(chunk)
                        n = len(chunk)
                        tracker["bytes_done"] += n
                        now = time.monotonic()
                        dt = now - tracker["last_sample_time"]
                        if dt >= 0.25:
                            delta = tracker["bytes_done"] - tracker["last_sample_bytes"]
                            inst_speed = delta / dt if dt > 0 else 0.0
                            prev_speed = tracker["ema_speed"]
                            ema = inst_speed if prev_speed <= 0 else (0.35 * inst_speed + 0.65 * prev_speed)
                            tracker["ema_speed"] = ema
                            tracker["last_sample_time"] = now
                            tracker["last_sample_bytes"] = tracker["bytes_done"]
                            emit("DOWNLOADING", f"Baixando {remote_name}...")

            callback.onFileDownloaded(local_path, remote_name)
            tracker["completed_files_bytes"] += os.path.getsize(local_path) if os.path.exists(local_path) else expected_size
            emit("DOWNLOADING", f"Salvo em Downloads/ArchiveFlow/{identifier}/{remote_name}")

        emit("COMPLETED", f"Download concluído em Downloads/ArchiveFlow/{identifier}")
        return json.dumps({"ok": True})

    except _CancelledError as exc:
        emit("CANCELLED", str(exc))
        return json.dumps({"ok": False, "cancelled": True, "error": str(exc)})
    except Exception as exc:
        details = _format_exception_details(exc)
        emit("FAILED", details)
        return json.dumps({"ok": False, "error": str(exc), "details": details})
    finally:
        clear_job_flag(job_id)


def _is_item_active(session: Any, ident: str) -> bool:
    try:
        url = f"https://archive.org/metadata/{urllib.parse.quote(ident)}"
        resp = session.get(url, timeout=8)
        if resp.status_code == 404:
            return False
        if resp.status_code == 200:
            data = resp.json()
            if not data or not isinstance(data, dict):
                return False
            if data.get("is_dark"):
                return False
    except Exception:
        return True
    return True


def _run_item_search(session: Any, query: str, deleted_set: Set[str]) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    for sort_cfg in (["addeddate desc"], ["publicdate desc"], []):
        try:
            search = session.search_items(
                query,
                fields=["identifier", "title", "mediatype", "downloads", "item_size", "publicdate", "addeddate", "is_dark"],
                sorts=sort_cfg or None,
                params={"rows": 50},
            )
            for row in search:
                ident = str(row.get("identifier", "") or "").strip()
                if not ident or ident in deleted_set:
                    continue
                if str(row.get("is_dark", "")).lower() == "true":
                    continue
                candidates.append({
                    "identifier": ident,
                    "title": row.get("title", ident),
                    "mediatype": row.get("mediatype", "data"),
                    "downloads": int(row.get("downloads", 0) or 0),
                    "item_size": int(row.get("item_size", 0) or 0),
                    "publicdate": str(row.get("publicdate", "") or row.get("addeddate", "") or "")[:10],
                })
                if len(candidates) >= 50:
                    break
            if candidates:
                return candidates
        except Exception:
            continue
    return candidates


def fetch_user_items(config_path: str, email_or_query: str) -> str:
    try:
        session = ia.get_session(config_file=config_path)
        deleted_set = _load_deleted_set(config_path)
        q = (email_or_query or "").strip()
        if not q or q == "Conta S3":
            q = _resolve_whoami_email(config_path, session=session)
        if not q:
            return json.dumps({
                "ok": False,
                "error": "Não foi possível identificar o e-mail da conta. Digite seu e-mail do Archive.org ou uma consulta na busca.",
                "items": [],
            })

        queries_to_try: List[str] = []
        if ":" in q:
            queries_to_try.append(q)
        elif "@" in q:
            queries_to_try.append(f'uploader:"{q}"')
            queries_to_try.append(f'uploader:{q}')
        else:
            resolved = _resolve_whoami_email(config_path, session=session)
            if resolved and "@" in resolved:
                queries_to_try.append(f'uploader:"{resolved}"')
            queries_to_try.append(f'uploader:"{q}"')
            queries_to_try.append(q)

        candidates: List[Dict[str, Any]] = []
        for base_q in queries_to_try:
            effective_q = base_q if "is_dark" in base_q.lower() else f"({base_q}) AND NOT is_dark:true"
            candidates = _run_item_search(session, effective_q, deleted_set)
            if candidates:
                break

        if candidates:
            active_map: Dict[str, bool] = {}
            with ThreadPoolExecutor(max_workers=8) as pool:
                future_map = {
                    pool.submit(_is_item_active, session, c["identifier"]): c["identifier"]
                    for c in candidates
                }
                for fut, ident in ((f, future_map[f]) for f in future_map):
                    try:
                        active_map[ident] = bool(fut.result())
                    except Exception:
                        active_map[ident] = True
            items = [c for c in candidates if active_map.get(c["identifier"], True)]
        else:
            items = []

        return json.dumps({"ok": True, "items": items})
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc), "items": []})


def fetch_user_favorites_and_lists(config_path: str) -> str:
    try:
        session = ia.get_session(config_file=config_path)
        favorites = []
        lists_found = []

        # 1. Try bookmarks.php?output=json (works when logged in with email/password cookies)
        try:
            resp = session.get("https://archive.org/bookmarks.php?output=json", timeout=15)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, list):
                    for entry in data[:50]:
                        ident = entry.get("identifier") or entry.get("id") or ""
                        if ident:
                            favorites.append({
                                "identifier": ident,
                                "title": str(entry.get("title") or ident),
                                "mediatype": str(entry.get("mediatype") or "data"),
                                "downloads": int(entry.get("downloads") or 0),
                                "item_size": int(entry.get("item_size") or 0),
                                "publicdate": str(entry.get("publicdate") or "")[:10],
                            })
        except Exception:
            pass

        # 2. Fallback: query fav-<username> collection if bookmarks.php returned nothing
        screenname = ""
        try:
            cp = configparser.ConfigParser()
            cp.read(config_path, encoding="utf-8")
            raw_user = cp.get("cookies", "logged-in-user", fallback="").strip()
            if not raw_user:
                raw_user = cp.get("general", "screenname", fallback="").strip()
            screenname = raw_user.split("@")[0] if raw_user else ""
        except Exception:
            pass

        if not favorites and screenname:
            try:
                search = session.search_items(
                    f'collection:"fav-{screenname}"',
                    fields=["identifier", "title", "mediatype", "downloads", "item_size", "publicdate"],
                    params={"rows": 50},
                )
                for row in search:
                    favorites.append({
                        "identifier": row.get("identifier", ""),
                        "title": row.get("title", row.get("identifier", "")),
                        "mediatype": row.get("mediatype", "data"),
                        "downloads": int(row.get("downloads", 0) or 0),
                        "item_size": int(row.get("item_size", 0) or 0),
                        "publicdate": str(row.get("publicdate", "") or "")[:10],
                    })
                    if len(favorites) >= 50:
                        break
            except Exception:
                pass

        # 3. Try Simple Lists API for user lists
        if screenname:
            try:
                lresp = session.get(f"https://archive.org/services/users/{urllib.parse.quote(screenname)}/lists", timeout=15)
                if lresp.status_code == 200:
                    ldata = lresp.json()
                    raw_lists = ldata.get("value", []) if isinstance(ldata, dict) else ldata
                    if isinstance(raw_lists, list):
                        for lst in raw_lists[:30]:
                            lists_found.append({
                                "list_id": str(lst.get("list_id") or lst.get("id") or ""),
                                "name": str(lst.get("list_name") or lst.get("name") or "Lista"),
                                "count": int(lst.get("member_count") or lst.get("count") or 0),
                            })
            except Exception:
                pass

        return json.dumps({
            "ok": True,
            "favorites": favorites,
            "lists": lists_found,
        })
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc), "favorites": [], "lists": []})

def get_item_metadata(config_path: str, identifier: str) -> str:
    ident = identifier.strip()
    try:
        session = ia.get_session(config_file=config_path) if os.path.exists(config_path) else ia.get_session()
        item = session.get_item(ident)
        if not item.exists:
            return json.dumps({"ok": False, "error": f"Item '{ident}' não encontrado."})
        md = item.metadata or {}

        def _as_str(val: Any) -> str:
            if isinstance(val, list):
                return ", ".join(str(x) for x in val if x is not None)
            return str(val or "")

        return json.dumps({
            "ok": True,
            "identifier": ident,
            "title": _as_str(md.get("title")),
            "description": _as_str(md.get("description")),
            "collection": _as_str(md.get("collection")),
            "subjects": _as_str(md.get("subject")),
            "creator": _as_str(md.get("creator")),
            "licenseurl": _as_str(md.get("licenseurl")),
        })
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})


def update_item_metadata(config_path: str, identifier: str, metadata_json: str) -> str:
    ident = identifier.strip()
    try:
        session = ia.get_session(config_file=config_path)
        item = session.get_item(ident)
        if not item.exists:
            return json.dumps({"ok": False, "error": f"Item '{ident}' não encontrado."})
        raw_md = json.loads(metadata_json) if metadata_json else {}
        payload: Dict[str, Any] = {}
        if "title" in raw_md:
            payload["title"] = str(raw_md["title"]).strip()
        if "description" in raw_md:
            payload["description"] = str(raw_md["description"]).strip()
        if "collection" in raw_md and str(raw_md["collection"]).strip():
            cols = [c.strip() for c in str(raw_md["collection"]).split(",") if c.strip()]
            payload["collection"] = cols[0] if len(cols) == 1 else cols
        if "subjects" in raw_md:
            tags = [t.strip() for t in str(raw_md["subjects"]).split(",") if t.strip()]
            payload["subject"] = tags
        if "creator" in raw_md:
            payload["creator"] = str(raw_md["creator"]).strip()
        if "licenseurl" in raw_md:
            payload["licenseurl"] = str(raw_md["licenseurl"]).strip()

        resp = item.modify_metadata(payload)
        status = getattr(resp, "status_code", 200)
        if status >= 400:
            return json.dumps({"ok": False, "error": f"Erro HTTP {status} ao atualizar metadados."})
        return json.dumps({"ok": True, "identifier": ident})
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})


def delete_item_file(config_path: str, identifier: str, remote_name: str) -> str:
    ident = identifier.strip()
    target = remote_name.strip()
    try:
        if target.endswith(("_meta.xml", "_files.xml", "_meta.sqlite")):
            return json.dumps({"ok": False, "error": "Arquivos internos de metadados não podem ser removidos."})
        session = ia.get_session(config_file=config_path)
        item = session.get_item(ident)
        if not item.exists:
            return json.dumps({"ok": False, "error": f"Item '{ident}' não encontrado."})
        matched = None
        for f in item.get_files():
            if f.name == target:
                matched = f
                break
        if matched is None:
            return json.dumps({"ok": False, "error": f"Arquivo '{target}' não encontrado em '{ident}'."})
        if matched.source == "metadata":
            return json.dumps({"ok": False, "error": "Arquivos internos de metadados não podem ser removidos."})
        matched.delete(cascade_delete=True)
        return json.dumps({"ok": True, "identifier": ident, "deleted_file": target})
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)})


def fetch_list_items(config_path: str, list_id: str) -> str:
    try:
        session = ia.get_session(config_file=config_path)
        cp = configparser.ConfigParser()
        cp.read(config_path, encoding="utf-8")
        raw_user = cp.get("cookies", "logged-in-user", fallback="").strip()
        if not raw_user:
            raw_user = cp.get("general", "screenname", fallback="").strip()
        screenname = raw_user.split("@")[0] if raw_user else ""
        if not screenname:
            return json.dumps({"ok": False, "error": "Usuário não identificado para carregar lista.", "items": []})

        url = f"https://archive.org/services/users/{urllib.parse.quote(screenname)}/lists/{urllib.parse.quote(list_id)}"
        resp = session.get(url, timeout=15)
        if resp.status_code != 200:
            return json.dumps({"ok": False, "error": f"Erro HTTP {resp.status_code} ao carregar lista.", "items": []})
        data = resp.json()
        raw_members = data.get("value", {})
        if isinstance(raw_members, dict):
            members = raw_members.get("members", []) or raw_members.get("items", []) or []
        elif isinstance(raw_members, list):
            members = raw_members
        else:
            members = []

        items = []
        for m in members[:50]:
            if isinstance(m, str):
                ident = m
                title = m
                mediatype = "data"
            elif isinstance(m, dict):
                ident = str(m.get("identifier") or m.get("id") or "")
                title = str(m.get("title") or ident)
                mediatype = str(m.get("mediatype") or "data")
            else:
                continue
            if not ident:
                continue
            items.append({
                "identifier": ident,
                "title": title,
                "mediatype": mediatype,
                "downloads": int(m.get("downloads", 0) or 0) if isinstance(m, dict) else 0,
                "item_size": int(m.get("item_size", 0) or 0) if isinstance(m, dict) else 0,
                "publicdate": str(m.get("publicdate", "") or "")[:10] if isinstance(m, dict) else "",
            })
        return json.dumps({"ok": True, "items": items})
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc), "items": []})
