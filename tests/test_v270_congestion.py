import http.server
import json
import os
import shutil
import socketserver
import tempfile
import threading
import time
import unittest
from unittest import mock

import requests

import upload_engine
import ia_bridge


class _FakeResponse:
    def __init__(self, status_code=200, text="", headers=None, content=b""):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self.content = content if content else text.encode("utf-8")

    def json(self):
        return json.loads(self.text)


class _FakeSession:
    def __init__(self):
        self.protocol = "https:"
        self.host = "s3.us.archive.org"
        self.access_key = "test_access"
        self.secret_key = "test_secret"
        self.cookies = {}
        self.headers = {}
        self.calls = []
        self._handlers = []

    def queue(self, fn):
        self._handlers.append(fn)

    def _dispatch(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if not self._handlers:
            raise AssertionError(f"Unexpected {method} {url}")
        fn = self._handlers.pop(0)
        return fn(method, url, **kwargs)

    def get(self, url, **kwargs):
        return self._dispatch("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self._dispatch("POST", url, **kwargs)

    def put(self, url, **kwargs):
        return self._dispatch("PUT", url, **kwargs)

    def delete(self, url, **kwargs):
        return self._dispatch("DELETE", url, **kwargs)


class _ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class TestArchiveFlowV270Congestion(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="af_v270_test_")
        self.state_dir = os.path.join(self.tmpdir, "state")
        os.makedirs(self.state_dir, exist_ok=True)
        self.config_path = os.path.join(self.tmpdir, "ia.ini")
        with open(self.config_path, "w", encoding="utf-8") as fh:
            fh.write("[s3]\naccess = ak\nsecret = sk\n")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_01_http_503_slowdown_xml_and_retry_after_and_logging(self):
        xml_503 = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Error>"
            "<Code>SlowDown</Code>"
            "<Message>Please reduce your request rate.</Message>"
            "<RequestId>REQ-503-XYZ</RequestId>"
            "</Error>"
        )
        code, msg, req_id = upload_engine._parse_s3_error_details(xml_503)
        self.assertEqual(code, "SlowDown")
        self.assertEqual(msg, "Please reduce your request rate.")
        self.assertEqual(req_id, "REQ-503-XYZ")
        self.assertEqual(upload_engine._parse_retry_after({"Retry-After": "12"}), 12.0)

        ctrl = upload_engine.CongestionController()
        logs = []
        cooldown_ticks = []
        cancel_ev = threading.Event()
        session = _FakeSession()

        session.queue(
            lambda m, u, **kw: _FakeResponse(
                status_code=503,
                text=xml_503,
                headers={"Retry-After": "0.1", "x-amz-request-id": "REQ-503-XYZ"},
            )
        )
        session.queue(lambda m, u, **kw: _FakeResponse(status_code=200, text="OK"))

        with mock.patch("upload_engine.random.uniform", return_value=0.05):
            resp = upload_engine._execute_with_retry(
                operation_name="UploadPart(1)",
                fn=lambda: session.put("https://s3.us.archive.org/item/file.bin"),
                cancel_event=cancel_ev,
                on_retry_log=logs.append,
                state_dir=self.state_dir,
                on_cooldown_tick=lambda rem, cb, msg_t: cooldown_ticks.append((rem, cb, msg_t)),
                congestion_ctrl=ctrl,
            )

        self.assertEqual(resp.status_code, 200)
        joined = "\n".join(logs)
        self.assertIn("503", joined)
        self.assertIn("SlowDown", joined)
        self.assertIn("Please reduce your request rate.", joined)
        self.assertIn("REQ-503-XYZ", joined)
        self.assertGreaterEqual(len(cooldown_ticks), 1)
        st = ctrl.load_state(self.state_dir)
        self.assertEqual(st.get("consecutive_503"), 0)

    def test_02_http_503_without_valid_xml(self):
        bad_body = "<html><body>503 Service Unavailable - <unclosed></body>"
        code, msg, req_id = upload_engine._parse_s3_error_details(bad_body)
        self.assertEqual(code, "")
        self.assertIn("503 Service Unavailable", msg)

        ctrl = upload_engine.CongestionController()
        logs = []
        cancel_ev = threading.Event()
        session = _FakeSession()
        session.queue(
            lambda m, u, **kw: _FakeResponse(
                status_code=503,
                text=bad_body,
                headers={"Retry-After": "0.05", "x-amz-request-id": "HDR-REQ-99"},
            )
        )
        session.queue(lambda m, u, **kw: _FakeResponse(status_code=200, text="OK"))

        with mock.patch("upload_engine.random.uniform", return_value=0.02):
            resp = upload_engine._execute_with_retry(
                operation_name="UploadPart(2)",
                fn=lambda: session.put("https://s3.us.archive.org/item/file.bin"),
                cancel_event=cancel_ev,
                on_retry_log=logs.append,
                state_dir=self.state_dir,
                congestion_ctrl=ctrl,
            )
        self.assertEqual(resp.status_code, 200)
        joined = "\n".join(logs)
        self.assertIn("HTTP 503", joined)
        self.assertIn("HDR-REQ-99", joined)

    def test_03_connection_timeout_differentiated_from_503(self):
        ctrl = upload_engine.CongestionController()
        logs = []
        cooldown_ticks = []
        cancel_ev = threading.Event()
        attempts = {"n": 0}

        def op():
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise requests.exceptions.ReadTimeout("The write operation timed out")
            return _FakeResponse(status_code=200, text="OK")

        with mock.patch("upload_engine._sleep_with_cancel", return_value=None):
            resp = upload_engine._execute_with_retry(
                operation_name="UploadPart(3)",
                fn=op,
                cancel_event=cancel_ev,
                on_retry_log=logs.append,
                state_dir=self.state_dir,
                on_cooldown_tick=lambda rem, cb, msg_t: cooldown_ticks.append((rem, cb, msg_t)),
                congestion_ctrl=ctrl,
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(attempts["n"], 2)
        st = ctrl.load_state(self.state_dir)
        self.assertEqual(st.get("consecutive_503", 0), 0)
        self.assertEqual(len(cooldown_ticks), 0)

    def test_04_circuit_breaker_opens_at_threshold_and_recovers(self):
        ctrl = upload_engine.CongestionController()
        with mock.patch.object(upload_engine, "CIRCUIT_BREAKER_OPEN_SECONDS", 0.12), \
             mock.patch("upload_engine.random.uniform", return_value=0.02):
            for i in range(2):
                _, cb_open, count = ctrl.record_congestion(
                    self.state_dir, 503, "SlowDown", f"CB-{i+1}", "total_tasks_queued exceeds global_limit"
                )
                self.assertFalse(cb_open)
                self.assertEqual(count, i + 1)

            delay, cb_open, count = ctrl.record_congestion(
                self.state_dir, 503, "SlowDown", "CB-3", "total_tasks_queued exceeds global_limit"
            )
            self.assertTrue(cb_open)
            self.assertEqual(count, 3)
            self.assertGreaterEqual(delay, 0.1)

        # Verify wait_if_needed waits for circuit breaker and then succeeds & resets state
        logs = []
        cancel_ev = threading.Event()
        session = _FakeSession()
        session.queue(lambda m, u, **kw: _FakeResponse(status_code=200, text="RECOVERED"))

        t0 = time.monotonic()
        resp = upload_engine._execute_with_retry(
            operation_name="RecoverOp",
            fn=lambda: session.put("https://s3.us.archive.org/item/file.bin"),
            cancel_event=cancel_ev,
            on_retry_log=logs.append,
            state_dir=self.state_dir,
            congestion_ctrl=ctrl,
        )
        elapsed = time.monotonic() - t0
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(elapsed, 0.08)
        st = ctrl.load_state(self.state_dir)
        self.assertEqual(st.get("consecutive_503"), 0)
        self.assertEqual(st.get("circuit_open_until"), 0.0)

    def test_05_app_restart_persists_cooldown_and_pending_jobs(self):
        ctrl1 = upload_engine.CongestionController()
        with mock.patch("upload_engine.random.uniform", return_value=0.25):
            ctrl1.record_congestion(
                self.state_dir,
                503,
                "SlowDown",
                "PERSIST-1",
                "Please reduce your request rate.",
                retry_after_s=0.25,
            )
        self.assertTrue(os.path.exists(os.path.join(self.state_dir, "congestion_state.json")))

        # Persist an ACTIVE job state file
        job_id = "restart_job_1"
        default_sd = upload_engine.default_state_dir(self.config_path)
        s_path = upload_engine.state_file_path(default_sd, job_id)
        upload_engine.save_job_state_atomic(
            s_path,
            {
                "job_id": job_id,
                "identifier": "my-test-item",
                "job_status": "ACTIVE",
                "completed": False,
                "files": [
                    {
                        "file_path": os.path.join(self.tmpdir, "video.mkv"),
                        "remote_name": "video.mkv",
                        "size": 1000,
                        "md5": "abc",
                        "completed": False,
                        "parts": {"1": "etag1"},
                    }
                ],
            },
        )

        # Simulate app restart with a fresh CongestionController instance
        ctrl2 = upload_engine.CongestionController()
        rem = ctrl2.remaining_cooldown(self.state_dir)
        self.assertGreater(rem, 0.05)

        pending = json.loads(ia_bridge.list_pending_resumable_jobs(self.config_path))["jobs"]
        self.assertEqual(pending, [job_id])

    def test_06_lost_initiate_multipart_response_deduplicates_via_list_uploads(self):
        test_file = os.path.join(self.tmpdir, "sample.mkv")
        payload = b"A" * 1024 * 64 + b"B" * 1024 * 64  # 128 KB
        with open(test_file, "wb") as f:
            f.write(payload)

        state = {"init_posts": 0, "list_gets": 0, "parts_put": [], "completes": 0}
        upload_id = "UPLOAD-DEDUP-001"

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                _ = self.rfile.read(length) if length else b""
                if "?uploads" in self.path:
                    state["init_posts"] += 1
                    # Simulate server creating the session, then dropping connection before response!
                    self.connection.close()
                    return
                if f"uploadId={upload_id}" in self.path:
                    state["completes"] += 1
                    self.send_response(200)
                    self.send_header("Content-Type", "application/xml")
                    self.end_headers()
                    self.wfile.write(b"<CompleteMultipartUploadResult><ETag>final</ETag></CompleteMultipartUploadResult>")
                    return
                self.send_response(404)
                self.end_headers()

            def do_GET(self):
                if "?uploads" in self.path:
                    state["list_gets"] += 1
                    if state["init_posts"] == 0:
                        xml = (
                            '<?xml version="1.0" encoding="UTF-8"?>'
                            "<ListMultipartUploadsResult><Bucket>dedup-item</Bucket></ListMultipartUploadsResult>"
                        ).encode("utf-8")
                    else:
                        xml = (
                            '<?xml version="1.0" encoding="UTF-8"?>'
                            "<ListMultipartUploadsResult>"
                            "<Bucket>dedup-item</Bucket>"
                            "<Upload>"
                            "<Key>sample.mkv</Key>"
                            f"<UploadId>{upload_id}</UploadId>"
                            "</Upload>"
                            "</ListMultipartUploadsResult>"
                        ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/xml")
                    self.send_header("Content-Length", str(len(xml)))
                    self.end_headers()
                    self.wfile.write(xml)
                    return
                self.send_response(404)
                self.end_headers()

            def do_PUT(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                data = self.rfile.read(length)
                state["parts_put"].append(len(data))
                self.send_response(200)
                self.send_header("ETag", f'"etag-{len(state["parts_put"])}"')
                self.end_headers()

        srv = _ReusableTCPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        try:
            sess = requests.Session()
            sess.protocol = "http:"
            sess.s3_host = f"127.0.0.1:{port}"
            sess.secure = False
            sess.access_key = "ak"
            sess.secret_key = "sk"

            events = []
            cancel_ev = threading.Event()
            ctrl = upload_engine.CongestionController()
            with (
                mock.patch("upload_engine._sleep_with_cancel", return_value=None),
                mock.patch(
                    "archiveflow_upload.recovery.verify_remote_file_integrity",
                    return_value={"verified": True, "remote_size": len(payload), "remote_md5": "mockmd5", "method": "metadata_md5", "detail": "verified"},
                ),
            ):
                res = upload_engine.run_resumable_upload(
                    config_path=self.config_path,
                    job_id="dedup_job_1",
                    identifier="dedup-item",
                    files_spec=[{"path": test_file, "remote_name": "sample.mkv"}],
                    metadata={},
                    queue_derive=False,
                    cancel_event=cancel_ev,
                    emit_cb=events.append,
                    session=sess,
                    state_dir=self.state_dir,
                    multipart_threshold=32 * 1024,
                    part_size=64 * 1024,
                    congestion_ctrl=ctrl,
                )

            self.assertTrue(res["ok"])
            self.assertEqual(res["confirmed_files"], 1)
            # Crucial assertion: InitiateMultipartUpload POST happened ONCE, never duplicated!
            self.assertEqual(state["init_posts"], 1)
            self.assertGreaterEqual(state["list_gets"], 1)
            self.assertEqual(sum(state["parts_put"]), len(payload))
            self.assertEqual(state["completes"], 1)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_07_pause_and_cancel_events(self):
        pause_ev = threading.Event()
        pause_ev.set()
        cancel_ev = threading.Event()
        ctrl = upload_engine.CongestionController()
        with self.assertRaises(upload_engine.UploadPausedError):
            upload_engine._execute_with_retry(
                operation_name="Op",
                fn=lambda: _FakeResponse(200),
                cancel_event=cancel_ev,
                on_retry_log=lambda m: None,
                pause_event=pause_ev,
                state_dir=self.state_dir,
                congestion_ctrl=ctrl,
            )

        cancel_ev.set()
        with self.assertRaises(upload_engine.UploadCancelledError):
            upload_engine._execute_with_retry(
                operation_name="Op",
                fn=lambda: _FakeResponse(200),
                cancel_event=cancel_ev,
                on_retry_log=lambda m: None,
                state_dir=self.state_dir,
                congestion_ctrl=ctrl,
            )

    def test_08_url_normalization_regression(self):
        s = _FakeSession()
        s.protocol = "https:"
        s.host = "s3.us.archive.org"
        url = upload_engine.build_s3_url(s, "my-item", "video 1.mkv", action="list_uploads")
        self.assertTrue(url.startswith("https://s3.us.archive.org/"))
        self.assertNotIn("https:://", url)
        self.assertIn("?uploads", url)


if __name__ == "__main__":
    unittest.main(verbosity=2)
