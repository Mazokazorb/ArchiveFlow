import hashlib
import json
import os
import re
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple


MULTIPART_THRESHOLD_BYTES = 16 * 1024 * 1024  # 16 MB
MULTIPART_PART_SIZE_BYTES = 8 * 1024 * 1024   # 8 MB por parte (preservado)
SINGLE_PUT_TIMEOUT = (30, 600)                # 30s conexão, 600s leitura/escrita
MULTIPART_PART_TIMEOUT = (30, 300)            # 30s conexão, 300s leitura/escrita
CONTROL_TIMEOUT = (30, 90)                    # 30s conexão, 90s leitura/escrita

MAX_RETRIES = 6
MAX_CONGESTION_RETRIES = 10
RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 504}

CIRCUIT_BREAKER_THRESHOLD = 3
CIRCUIT_BREAKER_OPEN_SECONDS = 180.0
MAX_COOLDOWN_SECONDS = 600.0

VERIFY_TIMEOUT_SECONDS = 300.0
VERIFY_INITIAL_DELAY_SECONDS = 2.0
VERIFY_MAX_DELAY_SECONDS = 60.0
VERIFY_MAX_ATTEMPTS = 12

# Estados explícitos da máquina de estados (transferência, finalização, verificação e recuperação)
STATE_PENDING = "PENDING"
STATE_UPLOADING = "UPLOADING"
STATE_UPLOADED = "UPLOADED"
STATE_PARTS_COMPLETED = "PARTS_COMPLETED"  # alias legado compatível com UPLOADED
STATE_FINALIZING = "FINALIZING"
STATE_FINALIZED = "FINALIZED"
STATE_VERIFYING = "VERIFYING"
STATE_PENDING_VERIFICATION = "PENDING_VERIFICATION"
STATE_RETRYING_VERIFICATION = "RETRYING_VERIFICATION"  # alias legado compatível com PENDING_VERIFICATION
STATE_VERIFIED = "VERIFIED"
STATE_COMPLETED = "COMPLETED"  # alias de status de job concluído
STATE_FAILED = "FAILED"
STATE_RECOVERY_REQUIRED = "RECOVERY_REQUIRED"

VALID_STATES = {
    STATE_PENDING,
    STATE_UPLOADING,
    STATE_UPLOADED,
    STATE_PARTS_COMPLETED,
    STATE_FINALIZING,
    STATE_FINALIZED,
    STATE_VERIFYING,
    STATE_PENDING_VERIFICATION,
    STATE_RETRYING_VERIFICATION,
    STATE_VERIFIED,
    STATE_COMPLETED,
    STATE_FAILED,
    STATE_RECOVERY_REQUIRED,
}

# Eventos estruturados de observabilidade
EVENT_MULTIPART_COMPLETION_CONFIRMED = "MULTIPART_COMPLETION_CONFIRMED"
EVENT_VERIFICATION_STARTED = "VERIFICATION_STARTED"
EVENT_VERIFICATION_HEAD_404 = "VERIFICATION_HEAD_404"
EVENT_VERIFICATION_SUSPICIOUS_LENGTH = "VERIFICATION_SUSPICIOUS_LENGTH"
EVENT_VERIFICATION_METADATA_CHECK = "VERIFICATION_METADATA_CHECK"
EVENT_VERIFICATION_RETRY_SCHEDULED = "VERIFICATION_RETRY_SCHEDULED"
EVENT_VERIFICATION_REMOTE_MISMATCH = "VERIFICATION_REMOTE_MISMATCH"
EVENT_VERIFICATION_DEFERRED = "VERIFICATION_DEFERRED"
EVENT_VERIFICATION_RECOVERED = "VERIFICATION_RECOVERED"
EVENT_VERIFICATION_CONFIRMED = "VERIFICATION_CONFIRMED"
EVENT_RECOVERY_REQUIRED = "RECOVERY_REQUIRED"

_MD5_HEX_RE = re.compile(r"^[0-9a-f]{32}$")


class UploadCancelledError(Exception):
    pass


class UploadPausedError(Exception):
    pass


class IntegrityVerificationError(Exception):
    # Divergência definitiva e reconciliada de tamanho ou MD5 (nunca mascarar como sucesso).
    def __init__(
        self,
        message: str,
        status_code: int = 0,
        endpoint: str = "",
        identifier: str = "",
        object_key: str = "",
    ):
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint
        self.identifier = identifier
        self.object_key = object_key


class RecoveryRequiredError(Exception):
    # Estado remoto ambíguo ou verificação adiada após esgotamento de janela; preserva partes e sessão.
    def __init__(
        self,
        message: str,
        status_code: int = 0,
        endpoint: str = "",
        identifier: str = "",
        stage: str = STATE_RECOVERY_REQUIRED,
        verification_status: str = STATE_PENDING_VERIFICATION,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint
        self.identifier = identifier
        self.stage = stage
        self.verification_status = verification_status


class UrlValidationError(ValueError):
    # Erro permanente de construção/validação de URL (nunca retentado).
    pass


class UploadProtocolError(Exception):
    def __init__(
        self,
        message: str,
        response: Optional[Any] = None,
        code: str = "",
        request_id: str = "",
        status_code: int = 0,
        endpoint: str = "",
        stage: str = "",
    ):
        super().__init__(message)
        self.response = response
        self.code = code
        self.request_id = request_id
        self.status_code = status_code
        self.endpoint = endpoint
        self.stage = stage


def clean_etag(etag: str) -> str:
    return (etag or "").strip().strip('"').strip()


def is_single_md5_etag(etag: str) -> bool:
    # ETags multipart têm sufixo -N (ex: <hex>-244) e NÃO são MD5 do arquivo inteiro.
    cleaned = clean_etag(etag).lower()
    return bool(_MD5_HEX_RE.match(cleaned))


def sanitize_headers_for_log(headers: Optional[Dict[str, Any]]) -> Dict[str, str]:
    # Remove qualquer credencial, token ou cabeçalho de autorização antes de logar.
    if not headers or not hasattr(headers, "items"):
        return {}
    sensitive = {"authorization", "cookie", "set-cookie", "x-archive-auth", "proxy-authorization"}
    out: Dict[str, str] = {}
    for k, v in headers.items():
        ks = str(k)
        if ks.lower() in sensitive:
            continue
        out[ks] = str(v)
    return out


def compute_file_md5(
    path: str,
    cancel_event: threading.Event,
    on_hash_progress: Optional[Callable[[int], None]] = None,
) -> Tuple[str, int, str]:
    import base64

    h = hashlib.md5()
    total = 0
    with open(path, "rb") as fh:
        while True:
            if cancel_event.is_set():
                raise UploadCancelledError("Upload cancelado durante o cálculo de hash.")
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            total += len(chunk)
            if on_hash_progress:
                on_hash_progress(total)
    digest = h.digest()
    return h.hexdigest(), total, base64.b64encode(digest).decode("ascii")


def default_state_dir(config_path: str) -> str:
    base = os.path.dirname(os.path.abspath(config_path))
    s_dir = os.path.join(base, "upload_states")
    os.makedirs(s_dir, exist_ok=True)
    return s_dir


def state_file_path(state_dir: str, job_id: str) -> str:
    safe_id = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in job_id)
    return os.path.join(state_dir, f"{safe_id}.json")


def load_job_state(path: str) -> Optional[Dict[str, Any]]:
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def save_job_state_atomic(path: str, state: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    state["updated_at"] = time.time()
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)
