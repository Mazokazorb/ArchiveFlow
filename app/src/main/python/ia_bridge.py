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
        emit("PREPARING", f"Iniciando sessão (internetarchive {getattr(ia, '__version__', '?')})...")
        session = ia.get_session(config_file=config_path)
        item = session.get_item(identifier)
        emit("PREPARING", f"Item '{identifier}' carregado (exists={item.exists}).")

        for idx, f_spec in enumerate(files_spec, start=1):
            if cancel_event.is_set():
                raise _CancelledError("Upload cancelado pelo usuário.")

            local_path = f_spec["path"]
            remote_name = f_spec.get("name") or os.path.basename(local_path)
            f_size = os.path.getsize(local_path)

            tracker["current_file"] = remote_name
            tracker["file_index"] = idx
            emit("UPLOADING", f"Enviando {remote_name} ({idx}/{total_files}, {f_size} bytes)...")

            with open(local_path, "rb") as raw_fh:
                wrapped = _ProgressFileWrapper(
                    raw_fh,
                    f_size,
                    tracker,
                    cancel_event,
                    lambda: emit("UPLOADING", f"Enviando {remote_name}..."),
                )
                is_last = idx == total_files
                item_metadata = metadata if (idx == 1 and bool(metadata)) else None
                responses = item.upload(
                    {remote_name: wrapped},
                    metadata=item_metadata,
                    queue_derive=(queue_derive and is_last),
                    verify=True,
                    retries=3,
                    retries_sleep=5,
                    verbose=False,
                )
                status_codes = [getattr(r, "status_code", "?") for r in (responses or [])]
                emit("UPLOADING", f"Resposta S3 para {remote_name}: HTTP {status_codes}")

            tracker["completed_files_bytes"] += f_size
            tracker["bytes_sent"] = tracker["completed_files_bytes"]
            emit("UPLOADING", f"Arquivo {remote_name} concluído.")

        _unmark_deleted(config_path, identifier)
        emit("COMPLETED", f"Item publicado em archive.org/details/{identifier}")
        return json.dumps({"ok": True, "url": f"https://archive.org/details/{identifier}"})

    except _CancelledError as exc:
        emit("CANCELLED", str(exc))
        return json.dumps({"ok": False, "cancelled": True, "error": str(exc)})
    except Exception as exc:
        details = _format_exception_details(exc)
        emit("FAILED", details)
        return json.dumps({"ok": False, "error": str(exc), "details": details})
    finally:
        clear_job_flag(job_id)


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
            md = data.get("metadata") or {}
            if isinstance(md, dict) and str(md.get("noindex", "")).lower() == "true":
                return False
            files = data.get("files")
            if isinstance(files, list):
                has_user_file = any(
                    f.get("source") != "metadata"
                    and not str(f.get("name", "")).endswith(("_meta.xml", "_files.xml", "_meta.sqlite"))
                    for f in files
                    if isinstance(f, dict)
                )
                if not has_user_file:
                    return False
    except Exception:
        return True
    return True


def fetch_user_items(config_path: str, email_or_query: str) -> str:
    try:
        session = ia.get_session(config_file=config_path)
        deleted_set = _load_deleted_set(config_path)
        q = email_or_query.strip()
        if "@" in q and ":" not in q:
            query = f'uploader:"{q}"'
        else:
            query = q
        if "is_dark" not in query.lower():
            query = f"({query}) AND NOT is_dark:true"
        search = session.search_items(
            query,
            fields=["identifier", "title", "mediatype", "downloads", "item_size", "publicdate", "is_dark"],
            sorts=["publicdate desc"],
            params={"rows": 50},
        )
        candidates = []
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
                "publicdate": str(row.get("publicdate", "") or "")[:10],
            })
            if len(candidates) >= 50:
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
