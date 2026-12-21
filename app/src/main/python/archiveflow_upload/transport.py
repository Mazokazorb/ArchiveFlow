import os
import random
import socket
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, Optional, Set, Tuple

import requests
from requests.exceptions import (
    ChunkedEncodingError,
    ConnectionError as ReqConnectionError,
    InvalidSchema,
    InvalidURL,
    MissingSchema,
    SSLError as ReqSSLError,
    Timeout as ReqTimeout,
    URLRequired,
)

from .models import (
    CIRCUIT_BREAKER_OPEN_SECONDS,
    CIRCUIT_BREAKER_THRESHOLD,
    MAX_COOLDOWN_SECONDS,
    MAX_CONGESTION_RETRIES,
    MAX_RETRIES,
    RETRYABLE_STATUS_CODES,
    UploadCancelledError,
    UploadPausedError,
    UploadProtocolError,
    UrlValidationError,
    load_job_state,
    save_job_state_atomic,
)


def parse_s3_error_details(body_text: str) -> Tuple[str, str, str]:
    # Retorna (code, message, request_id) com segurança mesmo se XML estiver ausente/inválido.
    if not body_text:
        return "", "", ""
    if "<Error>" in body_text or "<Code>" in body_text:
        try:
            root = ET.fromstring(body_text.strip())
            code = (root.findtext("Code") or "").strip()
            msg = (root.findtext("Message") or "").strip()
            req_id = (root.findtext("RequestId") or root.findtext("RequestID") or "").strip()
            return code, msg, req_id
        except Exception:
            pass
    return "", body_text.strip()[:300], ""


def parse_s3_error_resource(body_text: str) -> str:
    if not body_text:
        return ""
    if "<Error>" in body_text or "<Resource>" in body_text:
        try:
            root = ET.fromstring(body_text.strip())
            return (root.findtext("Resource") or "").strip()
        except Exception:
            pass
    return ""


def parse_s3_error(body_text: str) -> Tuple[str, str]:
    code, msg, _ = parse_s3_error_details(body_text)
    return code, msg


def format_http_403_message(
    operation_name: str,
    code: str,
    msg: str,
    resource: str,
    identifier: str,
    ctx: str,
) -> str:
    combined = f"{resource} {msg}".lower()
    eff_code = code or "AccessDenied"
    ident = identifier or "informado"
    if "taken offline" in combined or "item is dark" in combined or "been removed" in combined:
        return (
            f"IDENTIFICADOR BLOQUEADO NO ARCHIVE.ORG: '{ident}' já existiu e foi removido/desativado (offline). "
            f"Identificadores do Internet Archive são permanentes e não podem ser reutilizados. "
            f"Escolha um nome inédito ou use o botão de gerar ID. ({resource or msg}) [{ctx}]"
        )
    if eff_code == "AccessDenied" and resource:
        return (
            f"{operation_name} bloqueado (HTTP 403 / {eff_code}): {resource} — {msg or 'Acesso negado'}. "
            f"Verifique se '{ident}' já pertence a outra conta ou escolha um nome diferente. [{ctx}]"
        )
    return f"{operation_name} rejeitado com HTTP 403 ({eff_code}): {msg or 'Acesso negado'} [{ctx}]"


def parse_retry_after(headers: Optional[Dict[str, Any]]) -> float:
    if not headers or not hasattr(headers, "get"):
        return 0.0
    raw = str(headers.get("Retry-After") or headers.get("retry-after") or "").strip()
    if not raw:
        return 0.0
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        return max(0.0, dt.timestamp() - time.time())
    except Exception:
        return 0.0


class CongestionController:
    # Cooldown global compartilhado + circuit breaker persistido atomicamente em disco.

    def __init__(self):
        self._lock = threading.Lock()
        self._in_flight_gate = threading.RLock()

    @staticmethod
    def state_path(state_dir: str) -> str:
        os.makedirs(state_dir, exist_ok=True)
        return os.path.join(state_dir, "congestion_state.json")

    def load_state(self, state_dir: Optional[str]) -> Dict[str, Any]:
        default = {"consecutive_503": 0, "cooldown_until": 0.0, "circuit_open_until": 0.0}
        if not state_dir:
            return default
        path = self.state_path(state_dir)
        if not os.path.isfile(path):
            return default
        try:
            data = load_job_state(path)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return default

    def _save_state(self, state_dir: Optional[str], data: Dict[str, Any]) -> None:
        if not state_dir:
            return
        save_job_state_atomic(self.state_path(state_dir), data)

    def remaining_cooldown(self, state_dir: Optional[str]) -> float:
        with self._lock:
            st = self.load_state(state_dir)
            until = max(float(st.get("cooldown_until") or 0.0), float(st.get("circuit_open_until") or 0.0))
            return max(0.0, until - time.time())

    def record_success(self, state_dir: Optional[str]) -> None:
        with self._lock:
            st = self.load_state(state_dir)
            if st.get("consecutive_503", 0) or st.get("cooldown_until", 0.0) or st.get("circuit_open_until", 0.0):
                st["consecutive_503"] = 0
                st["cooldown_until"] = 0.0
                st["circuit_open_until"] = 0.0
                self._save_state(state_dir, st)

    def record_congestion(
        self,
        state_dir: Optional[str],
        status_code: int,
        code: str,
        request_id: str,
        message: str,
        retry_after_s: float = 0.0,
    ) -> Tuple[float, bool, int]:
        with self._lock:
            st = self.load_state(state_dir)
            consecutive = int(st.get("consecutive_503") or 0) + 1
            cap = min(MAX_COOLDOWN_SECONDS, 15.0 * (2 ** min(consecutive - 1, 5)))
            jitter_delay = random.uniform(cap * 0.5, cap)
            delay = max(jitter_delay, retry_after_s)
            circuit_opened = consecutive >= CIRCUIT_BREAKER_THRESHOLD
            if circuit_opened:
                delay = max(delay, CIRCUIT_BREAKER_OPEN_SECONDS)
            now = time.time()
            cooldown_until = max(float(st.get("cooldown_until") or 0.0), now + delay)
            circuit_until = (
                max(float(st.get("circuit_open_until") or 0.0), now + delay)
                if circuit_opened
                else float(st.get("circuit_open_until") or 0.0)
            )
            st.update({
                "consecutive_503": consecutive,
                "cooldown_until": cooldown_until,
                "circuit_open_until": circuit_until,
                "last_status": status_code,
                "last_code": code,
                "last_request_id": request_id,
                "last_message": message[:300],
            })
            self._save_state(state_dir, st)
            return max(0.0, cooldown_until - now), circuit_opened, consecutive

    def wait_if_needed(
        self,
        state_dir: Optional[str],
        cancel_event: threading.Event,
        pause_event: Optional[threading.Event],
        on_wait_tick: Optional[Callable[[int, bool], None]] = None,
    ) -> None:
        while True:
            if cancel_event.is_set():
                raise UploadCancelledError("Upload cancelado pelo usuário.")
            if pause_event is not None and pause_event.is_set():
                raise UploadPausedError("Upload pausado pelo usuário.")
            with self._lock:
                st = self.load_state(state_dir)
                now = time.time()
                cd_until = float(st.get("cooldown_until") or 0.0)
                cb_until = float(st.get("circuit_open_until") or 0.0)
                until = max(cd_until, cb_until)
                circuit_open = cb_until > now
            remaining = until - time.time()
            if remaining <= 0:
                break
            if on_wait_tick is not None:
                on_wait_tick(int(remaining) + 1, circuit_open)
            sleep_with_cancel(min(1.0, remaining), cancel_event, pause_event)


GLOBAL_CONGESTION = CongestionController()


class ProgressBytesIO:
    # Buffer rastreado por bytes lidos pelo socket com rollback em retries/307.

    def __init__(
        self,
        data: bytes,
        tracker: Dict[str, Any],
        cancel_event: threading.Event,
        on_progress: Callable[[], None],
        emit_interval: float = 0.25,
    ):
        self._data = data
        self._len = len(data)
        self._pos = 0
        self._tracker = tracker
        self._cancel_event = cancel_event
        self._on_progress = on_progress
        self._emit_interval = emit_interval
        self._last_emit = 0.0
        self._attempt_reported = 0

    def __len__(self) -> int:
        return self._len

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 0:
            new_pos = offset
        elif whence == 1:
            new_pos = self._pos + offset
        elif whence == 2:
            new_pos = self._len + offset
        else:
            raise ValueError(f"Unsupported whence: {whence}")
        new_pos = max(0, min(self._len, new_pos))
        if new_pos == 0 and self._pos > 0:
            self.rollback()
            return 0
        self._pos = new_pos
        return self._pos

    def read(self, size: int = -1) -> bytes:
        if self._cancel_event.is_set():
            raise UploadCancelledError("Upload cancelado pelo usuário.")
        if self._pos >= self._len:
            return b""
        if size is None or size < 0:
            chunk = self._data[self._pos:]
            self._pos = self._len
        else:
            chunk = self._data[self._pos:self._pos + size]
            self._pos += len(chunk)

        if chunk:
            delta = len(chunk)
            self._attempt_reported += delta
            self._tracker["bytes_sent"] += delta
            now = time.monotonic()
            if now - self._last_emit >= self._emit_interval:
                dt = max(0.05, now - self._tracker["last_sample_time"])
                dbytes = max(0, self._tracker["bytes_sent"] - self._tracker["last_sample_bytes"])
                inst_bps = dbytes / dt
                ema = self._tracker["ema_speed"]
                self._tracker["ema_speed"] = inst_bps if ema <= 0 else (0.3 * inst_bps + 0.7 * ema)
                self._tracker["last_sample_time"] = now
                self._tracker["last_sample_bytes"] = self._tracker["bytes_sent"]
                self._last_emit = now
                self._on_progress()
        return chunk

    def rollback(self) -> None:
        if self._attempt_reported > 0:
            self._tracker["bytes_sent"] = max(
                self._tracker["confirmed_bytes"],
                self._tracker["bytes_sent"] - self._attempt_reported,
            )
            self._attempt_reported = 0
        self._pos = 0
        self._on_progress()

    def commit(self) -> None:
        self._tracker["confirmed_bytes"] += self._len
        if self._tracker["bytes_sent"] < self._tracker["confirmed_bytes"]:
            self._tracker["bytes_sent"] = self._tracker["confirmed_bytes"]
        self._attempt_reported = 0
        self._on_progress()


def _encode_meta_header_value(raw_val: Any) -> str:
    text = str(raw_val)
    try:
        text.encode("ascii")
        if "%" in text or "\n" in text or "\r" in text:
            return f"uri({urllib.parse.quote(text, safe='')})"
        return text
    except UnicodeEncodeError:
        return f"uri({urllib.parse.quote(text, safe='')})"


def build_s3_headers(
    session: Any,
    metadata: Optional[Dict[str, Any]] = None,
    queue_derive: bool = True,
    size_hint: Optional[int] = None,
    content_md5_b64: Optional[str] = None,
    auto_make_bucket: bool = False,
) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    access_key = getattr(session, "access_key", "") or ""
    secret_key = getattr(session, "secret_key", "") or ""
    if access_key and secret_key:
        headers["Authorization"] = f"LOW {access_key}:{secret_key}"
    if auto_make_bucket:
        headers["x-amz-auto-make-bucket"] = "1"
        headers["x-archive-auto-make-bucket"] = "1"
    if size_hint is not None:
        headers["x-archive-size-hint"] = str(size_hint)
    if content_md5_b64:
        headers["Content-MD5"] = content_md5_b64
    headers["x-archive-queue-derive"] = "1" if queue_derive else "0"
    if metadata:
        for k, v in metadata.items():
            if v is None:
                continue
            key_str = str(k).strip().lower().replace("_", "--")
            if isinstance(v, (list, tuple)):
                for idx, item in enumerate(v):
                    headers[f"x-archive-meta{idx:02d}-{key_str}"] = _encode_meta_header_value(item)
            else:
                headers[f"x-archive-meta-{key_str}"] = _encode_meta_header_value(v)
    return headers


def normalize_scheme(raw_protocol: Any, allow_http: bool = False) -> str:
    scheme = str(raw_protocol or "https").strip().rstrip(":/").lower()
    if not scheme:
        scheme = "https"
    if scheme == "https":
        return "https"
    if scheme == "http" and allow_http:
        return "http"
    raise UrlValidationError(f"Esquema de URL inválido ou inseguro: {raw_protocol!r} (esperado 'https').")


def build_and_validate_url(
    scheme: str,
    host: str,
    path: str,
    query: str = "",
    allow_http: bool = False,
) -> str:
    clean_scheme = normalize_scheme(scheme, allow_http=allow_http)
    clean_host = str(host or "").strip().strip("/")
    if not clean_host or "://" in clean_host or any(ch.isspace() for ch in clean_host):
        raise UrlValidationError(f"Host inválido para requisição HTTP: {host!r}.")
    clean_path = path if path.startswith("/") else f"/{path}"
    url = urllib.parse.urlunsplit((clean_scheme, clean_host, clean_path, query, ""))
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise UrlValidationError(f"URL construída inválida: {url!r}.")
    return url


def build_s3_url(
    session: Any,
    identifier: str,
    remote_name: str,
    action: str = "object",
    part_number: Optional[int] = None,
    upload_id: Optional[str] = None,
) -> str:
    clean_id = (identifier or "").strip().strip("/")
    clean_key = (remote_name or "").lstrip("/")
    if not clean_id:
        raise UrlValidationError("Identificador do Archive.org vazio ao montar URL S3.")
    if action != "list_uploads" and not clean_key:
        raise UrlValidationError("Nome do arquivo remoto vazio ao montar URL S3.")

    raw_proto = getattr(session, "protocol", "https")
    allow_http = bool(getattr(session, "secure", True) is False)
    host = getattr(session, "s3_host", "s3.us.archive.org") or "s3.us.archive.org"
    encoded_id = urllib.parse.quote(clean_id, safe="")
    if action == "list_uploads":
        path = f"/{encoded_id}"
        query = "uploads"
    else:
        encoded_key = urllib.parse.quote(clean_key, safe="/")
        path = f"/{encoded_id}/{encoded_key}"
        if action == "object":
            query = ""
        elif action == "init":
            query = "uploads"
        elif action == "part":
            if part_number is None or int(part_number) < 1:
                raise UrlValidationError(f"partNumber inválido para UploadPart: {part_number!r}.")
            if not (upload_id or "").strip():
                raise UrlValidationError("uploadId vazio para UploadPart.")
            query = f"partNumber={int(part_number)}&uploadId={urllib.parse.quote(upload_id.strip(), safe='')}"
        elif action in ("complete", "abort"):
            if not (upload_id or "").strip():
                raise UrlValidationError(f"uploadId vazio para {action}.")
            query = f"uploadId={urllib.parse.quote(upload_id.strip(), safe='')}"
        else:
            raise UrlValidationError(f"Ação S3 desconhecida: {action!r}.")

    return build_and_validate_url(raw_proto, host, path, query=query, allow_http=allow_http)


def build_metadata_url(session: Any, identifier: str) -> str:
    clean_id = (identifier or "").strip().strip("/")
    if not clean_id:
        raise UrlValidationError("Identificador vazio para URL de metadados.")
    raw_proto = getattr(session, "protocol", "https")
    allow_http = bool(getattr(session, "secure", True) is False)
    host = getattr(session, "host", "archive.org") or "archive.org"
    encoded_id = urllib.parse.quote(clean_id, safe="")
    return build_and_validate_url(raw_proto, host, f"/metadata/{encoded_id}/files", allow_http=allow_http)


def build_item_metadata_url(session: Any, identifier: str) -> str:
    clean_id = (identifier or "").strip().strip("/")
    if not clean_id:
        raise UrlValidationError("Identificador vazio para URL de metadados do item.")
    raw_proto = getattr(session, "protocol", "https")
    allow_http = bool(getattr(session, "secure", True) is False)
    host = getattr(session, "host", "archive.org") or "archive.org"
    encoded_id = urllib.parse.quote(clean_id, safe="")
    return build_and_validate_url(raw_proto, host, f"/metadata/{encoded_id}", allow_http=allow_http)


def is_permanent_url_or_config_error(exc: Exception) -> bool:
    return isinstance(
        exc,
        (
            UrlValidationError,
            InvalidURL,
            MissingSchema,
            InvalidSchema,
            URLRequired,
        ),
    )


def is_retryable_exception(exc: Exception) -> bool:
    if is_permanent_url_or_config_error(exc):
        return False
    return isinstance(
        exc,
        (
            ReqTimeout,
            ReqConnectionError,
            ChunkedEncodingError,
            ReqSSLError,
            TimeoutError,
            socket.timeout,
            OSError,
        ),
    )


def sleep_with_cancel(
    seconds: float,
    cancel_event: threading.Event,
    pause_event: Optional[threading.Event] = None,
) -> None:
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if cancel_event.is_set():
            raise UploadCancelledError("Upload cancelado pelo usuário.")
        if pause_event is not None and pause_event.is_set():
            raise UploadPausedError("Upload pausado pelo usuário.")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.5, remaining))


def send_put_with_safe_redirects(
    session: Any,
    url: str,
    buf: ProgressBytesIO,
    headers: Dict[str, str],
    timeout: Tuple[int, int],
    max_redirects: int = 4,
) -> requests.Response:
    current_url = url
    for _ in range(max_redirects + 1):
        resp = session.put(
            current_url,
            data=buf,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
        )
        status = getattr(resp, "status_code", 0)
        if status in (301, 302, 303, 307, 308):
            location = (resp.headers.get("Location") or resp.headers.get("location") or "").strip()
            if not location:
                return resp
            next_url = urllib.parse.urljoin(current_url, location)
            parsed = urllib.parse.urlsplit(next_url)
            if parsed.scheme not in ("https", "http") or not parsed.netloc:
                raise UrlValidationError(f"Redirect inválido recebido pelo servidor: {next_url!r}.")
            buf.rollback()
            current_url = next_url
            continue
        return resp
    raise UploadProtocolError(
        f"Excesso de redirecionamentos HTTP ({max_redirects}) ao enviar PUT para {url}.",
        endpoint=url,
    )


def execute_with_retry(
    operation_name: str,
    fn: Callable[[], requests.Response],
    cancel_event: threading.Event,
    on_retry_log: Callable[[str], None],
    on_before_retry: Optional[Callable[[], None]] = None,
    max_retries: int = MAX_RETRIES,
    extra_retry_statuses: Optional[Set[int]] = None,
    state_dir: Optional[str] = None,
    pause_event: Optional[threading.Event] = None,
    on_cooldown_tick: Optional[Callable[[int, bool, str], None]] = None,
    congestion_ctrl: Optional[CongestionController] = None,
    endpoint: str = "",
    identifier: str = "",
    stage: str = "",
) -> requests.Response:
    ctrl = congestion_ctrl or GLOBAL_CONGESTION
    retry_statuses = set(RETRYABLE_STATUS_CODES)
    if extra_retry_statuses:
        retry_statuses.update(extra_retry_statuses)

    last_exc: Optional[Exception] = None
    total_budget = max(max_retries, MAX_CONGESTION_RETRIES)
    net_attempt = 0

    for attempt in range(total_budget + 1):
        if cancel_event.is_set():
            raise UploadCancelledError("Upload cancelado pelo usuário.")
        if pause_event is not None and pause_event.is_set():
            raise UploadPausedError("Upload pausado pelo usuário.")

        ctrl.wait_if_needed(
            state_dir,
            cancel_event,
            pause_event,
            on_wait_tick=(lambda rem, cb: on_cooldown_tick(rem, cb, f"Aguardando cooldown global ({rem}s)...")) if on_cooldown_tick else None,
        )

        try:
            with ctrl._in_flight_gate:
                resp = fn()
            status = getattr(resp, "status_code", 0)
            resp_headers = getattr(resp, "headers", {}) or {}
            req_id_hdr = str(resp_headers.get("x-amz-request-id") or resp_headers.get("X-Archive-Request-Id") or "").strip()

            ctx = f"stage={stage or 'N/A'} | id={identifier or 'N/A'} | endpoint={endpoint or 'N/A'}"

            if status == 503:
                code, msg, xml_req_id = parse_s3_error_details(getattr(resp, "text", "") or "")
                req_id = xml_req_id or req_id_hdr
                retry_after_s = parse_retry_after(resp_headers)
                delay, circuit_opened, consecutive = ctrl.record_congestion(
                    state_dir=state_dir,
                    status_code=status,
                    code=code or "ServiceUnavailable",
                    request_id=req_id,
                    message=msg,
                    retry_after_s=retry_after_s,
                )
                diag = (
                    f"HTTP 503 | Code={code or 'N/A'} | RequestId={req_id or 'N/A'} | "
                    f"Msg={msg or 'Service Unavailable'} | {ctx}"
                )
                err = UploadProtocolError(
                    f"{operation_name} congestionado ({diag})",
                    response=resp,
                    code=code or "SlowDown",
                    request_id=req_id,
                    status_code=503,
                    endpoint=endpoint,
                    stage=stage,
                )
                if attempt >= MAX_CONGESTION_RETRIES:
                    raise err
                cb_note = " [Circuit Breaker ABERTO]" if circuit_opened else ""
                ra_note = f" (Retry-After={retry_after_s:.0f}s)" if retry_after_s > 0 else ""
                on_retry_log(
                    f"Congestionamento #{consecutive}{cb_note} em {operation_name}: {diag}{ra_note}. Cooldown de {delay:.1f}s..."
                )
                if on_before_retry:
                    on_before_retry()
                ctrl.wait_if_needed(
                    state_dir,
                    cancel_event,
                    pause_event,
                    on_wait_tick=(lambda rem, cb: on_cooldown_tick(rem, cb, f"{diag} • retomando em {rem}s")) if on_cooldown_tick else None,
                )
                continue

            if status == 403:
                body_403 = getattr(resp, "text", "") or ""
                code, msg, xml_req_id = parse_s3_error_details(body_403)
                resource = parse_s3_error_resource(body_403)
                req_id = xml_req_id or req_id_hdr
                formatted_403 = format_http_403_message(
                    operation_name=operation_name,
                    code=code,
                    msg=msg,
                    resource=resource,
                    identifier=identifier,
                    ctx=ctx,
                )
                on_retry_log(
                    f"Erro de autorização HTTP 403 em {operation_name}: Code={code or 'AccessDenied'} | "
                    f"Resource={resource or 'N/A'} | RequestId={req_id or 'N/A'} | {ctx}"
                )
                raise UploadProtocolError(
                    formatted_403,
                    response=resp,
                    code="ItemTakenOffline" if "taken offline" in f"{resource} {msg}".lower() else (code or "AccessDenied"),
                    request_id=req_id,
                    status_code=403,
                    endpoint=endpoint,
                    stage=stage,
                )

            if status == 429:
                code, msg, xml_req_id = parse_s3_error_details(getattr(resp, "text", "") or "")
                req_id = xml_req_id or req_id_hdr
                retry_after_s = parse_retry_after(resp_headers)
                err = UploadProtocolError(
                    f"{operation_name} recebeu HTTP 429 (Rate Limit, RequestId={req_id or 'N/A'}) [{ctx}]: {msg}",
                    response=resp,
                    code=code or "TooManyRequests",
                    request_id=req_id,
                    status_code=429,
                    endpoint=endpoint,
                    stage=stage,
                )
                if net_attempt >= max_retries:
                    raise err
                net_attempt += 1
                base_delay = min(MAX_COOLDOWN_SECONDS, 5.0 * (2 ** (net_attempt - 1)))
                delay = max(retry_after_s, random.uniform(base_delay * 0.5, base_delay))
                on_retry_log(
                    f"Rate limit HTTP 429 ({net_attempt}/{max_retries}) em {operation_name} [{ctx}] — aguardando {delay:.1f}s..."
                )
                if on_before_retry:
                    on_before_retry()
                sleep_with_cancel(delay, cancel_event, pause_event)
                continue

            if status == 404 and 404 in retry_statuses:
                code, msg, xml_req_id = parse_s3_error_details(getattr(resp, "text", "") or "")
                req_id = xml_req_id or req_id_hdr
                err = UploadProtocolError(
                    f"{operation_name} recebeu HTTP 404 (propagação pendente, RequestId={req_id or 'N/A'}) [{ctx}]",
                    response=resp,
                    code=code or "NotFound",
                    request_id=req_id,
                    status_code=404,
                    endpoint=endpoint,
                    stage=stage,
                )
                if net_attempt >= max_retries:
                    raise err
                net_attempt += 1
                base_delay = min(30.0, 2.0 * (2 ** (net_attempt - 1)))
                delay = random.uniform(base_delay * 0.5, base_delay)
                on_retry_log(
                    f"HTTP 404 transitório ({net_attempt}/{max_retries}) em {operation_name} [{ctx}] — aguardando {delay:.1f}s..."
                )
                if on_before_retry:
                    on_before_retry()
                sleep_with_cancel(delay, cancel_event, pause_event)
                continue

            if status in retry_statuses or status >= 500:
                code, msg, xml_req_id = parse_s3_error_details(getattr(resp, "text", "") or "")
                req_id = xml_req_id or req_id_hdr
                err = UploadProtocolError(
                    f"{operation_name} recebeu HTTP {status} (Code={code or 'N/A'}, RequestId={req_id or 'N/A'}) [{ctx}]: {msg}",
                    response=resp,
                    code=code,
                    request_id=req_id,
                    status_code=status,
                    endpoint=endpoint,
                    stage=stage,
                )
                if net_attempt >= max_retries:
                    raise err
                net_attempt += 1
                delay = min(90.0, 3.0 * (2 ** (net_attempt - 1))) + random.uniform(0.5, 2.0)
                on_retry_log(
                    f"Retry {net_attempt}/{max_retries} para {operation_name} após HTTP {status} [{ctx}] (aguardando {delay:.1f}s)..."
                )
                if on_before_retry:
                    on_before_retry()
                sleep_with_cancel(delay, cancel_event, pause_event)
                continue

            if status >= 400:
                code, msg, xml_req_id = parse_s3_error_details(getattr(resp, "text", "") or "")
                req_id = xml_req_id or req_id_hdr
                detail = f"Code={code}, RequestId={req_id or 'N/A'}, Msg={msg}" if code else (msg or f"HTTP {status}")
                on_retry_log(f"Erro HTTP {status} em {operation_name}: {detail} | {ctx}")
                raise UploadProtocolError(
                    f"{operation_name} falhou com HTTP {status}: {detail} [{ctx}]",
                    response=resp,
                    code=code,
                    request_id=req_id,
                    status_code=status,
                    endpoint=endpoint,
                    stage=stage,
                )

            ctrl.record_success(state_dir)
            return resp
        except (UploadCancelledError, UploadPausedError, UploadProtocolError):
            raise
        except Exception as exc:
            if is_permanent_url_or_config_error(exc):
                raise UrlValidationError(
                    f"Erro permanente de URL/configuração em {operation_name}: {type(exc).__name__}: {exc}"
                ) from exc
            last_exc = exc
            if not is_retryable_exception(exc) or net_attempt >= max_retries:
                raise
            net_attempt += 1
            delay = min(90.0, 3.0 * (2 ** (net_attempt - 1))) + random.uniform(0.5, 2.0)
            on_retry_log(
                f"Retry conexão {net_attempt}/{max_retries} para {operation_name} após {type(exc).__name__}: {exc} (aguardando {delay:.1f}s)..."
            )
            if on_before_retry:
                on_before_retry()
            sleep_with_cancel(delay, cancel_event, pause_event)

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Falha inesperada em {operation_name}")
