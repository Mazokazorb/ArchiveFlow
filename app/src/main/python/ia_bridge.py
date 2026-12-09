import configparser
import json
import os
import threading
import time
from typing import Any, Dict, List

import internetarchive as ia

_CANCEL_FLAGS: Dict[str, threading.Event] = {}
_CANCEL_LOCK = threading.Lock()


def _get_cancel_event(job_id: str) -> threading.Event:
    with _CANCEL_LOCK:
        ev = _CANCEL_FLAGS.get(job_id)
        if ev is None:
            ev = threading.Event()
            _CANCEL_FLAGS[job_id] = ev
        return ev


def cancel_job(job_id: str) -> bool:
    with _CANCEL_LOCK:
        ev = _CANCEL_FLAGS.get(job_id)
        if ev is not None:
            ev.set()
            return True
    return False


def clear_job_flag(job_id: str) -> None:
    with _CANCEL_LOCK:
        _CANCEL_FLAGS.pop(job_id, None)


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
            raise _CancelledError("Upload cancelado pelo usuário.")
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


def upload_item(
    config_path: str,
    job_id: str,
    identifier: str,
    files_json: str,
    metadata_json: str,
    queue_derive: bool,
    callback: Any,
) -> str:
    cancel_event = _get_cancel_event(job_id)
    files_spec: List[Dict[str, str]] = json.loads(files_json)
    metadata: Dict[str, Any] = json.loads(metadata_json) if metadata_json else {}

    total_files = len(files_spec)
    total_bytes = sum(max(0, os.path.getsize(f["path"])) for f in files_spec)

    tracker = {
        "bytes_sent": 0,
        "completed_files_bytes": 0,
        "total_bytes": total_bytes,
        "ema_speed": 0.0,
        "last_sample_time": time.monotonic(),
        "last_sample_bytes": 0,
        "current_file": "",
        "file_index": 0,
        "total_files": total_files,
    }

    def emit(status: str, message: str = ""):
        sent = min(tracker["bytes_sent"], total_bytes) if total_bytes > 0 else 0
        pct = (sent / total_bytes * 100.0) if total_bytes > 0 else 0.0
        speed = tracker["ema_speed"]
        remaining = max(0, total_bytes - sent)
        eta = int(remaining / speed) if speed > 100 else -1
        payload = {
            "job_id": job_id,
            "identifier": identifier,
            "status": status,
            "bytes_sent": sent,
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
        emit("PREPARING", "Iniciando sessão autenticada com Archive.org...")
        session = ia.get_session(config_file=config_path)
        item = session.get_item(identifier)

        for idx, f_spec in enumerate(files_spec, start=1):
            if cancel_event.is_set():
                raise _CancelledError("Upload cancelado pelo usuário.")

            local_path = f_spec["path"]
            remote_name = f_spec.get("name") or os.path.basename(local_path)
            f_size = os.path.getsize(local_path)

            tracker["current_file"] = remote_name
            tracker["file_index"] = idx
            emit("UPLOADING", f"Enviando {remote_name} ({idx}/{total_files})...")

            with open(local_path, "rb") as raw_fh:
                wrapped = _ProgressFileWrapper(
                    raw_fh,
                    f_size,
                    tracker,
                    cancel_event,
                    lambda: emit("UPLOADING", f"Enviando {remote_name}..."),
                )
                is_last = idx == total_files
                # Only send metadata on first file if non-empty (preserves existing item metadata)
                item_metadata = metadata if (idx == 1 and bool(metadata)) else None
                item.upload(
                    {remote_name: wrapped},
                    metadata=item_metadata,
                    queue_derive=(queue_derive and is_last),
                    verify=True,
                    retries=3,
                    retries_sleep=5,
                    verbose=False,
                )

            tracker["completed_files_bytes"] += f_size
            tracker["bytes_sent"] = tracker["completed_files_bytes"]
            emit("UPLOADING", f"Arquivo {remote_name} concluído.")

        emit("COMPLETED", f"Item publicado em archive.org/details/{identifier}")
        return json.dumps({"ok": True, "url": f"https://archive.org/details/{identifier}"})

    except _CancelledError as exc:
        emit("CANCELLED", str(exc))
        return json.dumps({"ok": False, "cancelled": True, "error": str(exc)})
    except Exception as exc:
        emit("FAILED", f"Erro no upload: {exc}")
        return json.dumps({"ok": False, "error": str(exc)})
    finally:
        clear_job_flag(job_id)


def fetch_user_items(config_path: str, email_or_query: str) -> str:
    try:
        session = ia.get_session(config_file=config_path)
        q = email_or_query.strip()
        if "@" in q and ":" not in q:
            query = f'uploader:"{q}"'
        else:
            query = q
        search = session.search_items(
            query,
            fields=["identifier", "title", "mediatype", "downloads", "item_size", "publicdate"],
            sorts=["publicdate desc"],
            params={"rows": 50},
        )
        items = []
        for row in search:
            items.append({
                "identifier": row.get("identifier", ""),
                "title": row.get("title", row.get("identifier", "")),
                "mediatype": row.get("mediatype", "data"),
                "downloads": int(row.get("downloads", 0) or 0),
                "item_size": int(row.get("item_size", 0) or 0),
                "publicdate": str(row.get("publicdate", "") or "")[:10],
            })
            if len(items) >= 50:
                break
        return json.dumps({"ok": True, "items": items})
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc), "items": []})
