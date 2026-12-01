"""Pruebas simuladas de los adaptadores reales, sin abrir red ni cámara."""
from __future__ import annotations

import errno
import struct
import sys
import threading
import time
import unittest
import uuid
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import requests

from face_local import FaceRejected, FaceVerificationError
from common.hmac_protocol import face_attestation_signature, nfc_response_signature
from kiosk_ui.adapters.real import heartbeat
from kiosk_ui.adapters.real.api_client import VotingApi
from kiosk_ui.adapters.real.biometrics import FaceVerifier, FingerprintVerifier
from kiosk_ui.adapters.real.nfc import NfcCardReader
from kiosk_ui.core.models import StepResult
from kiosk_ui.core.ports import IncidentPhotoError
from simulators.nfc_server import build_handler


class FakeApi:
    def __init__(self):
        self.uid = None
        self.face_payload = None

    def start_session(self, uid):
        self.uid = uid
        return "backend-session"

    def face_challenge(self, ref):
        return {"challenge": "c" * 32, "records": [{"voterId": 7, "faceEmbedding": "encrypted"}]}

    def submit_face(self, ref, challenge, matched, voter_id, attestation):
        expected = face_attestation_signature(b"\x22" * 32, ref, challenge, voter_id, matched)
        if attestation != expected:
            return {"faceOk": False}
        self.face_payload = (matched, voter_id)
        return {"faceOk": matched}


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class FakeNfcHttp:
    def __init__(self, key, alter=False, uid="04A1B2C3", status="ok", wrong_nonce=False):
        self.key = key
        self.alter = alter
        self.uid = uid
        self.status = status
        self.wrong_nonce = wrong_nonce

    def post(self, url, json, timeout):
        assert url.endswith("/v1/nfc/scan")
        expires = int(time.time()) + 10
        uid = self.uid
        signature = nfc_response_signature(
            self.key, json["deviceId"], json["sessionId"], json["nonce"],
            json["sequence"], self.status, uid, expires,
        )
        payload = {
            "deviceId": json["deviceId"], "sessionId": json["sessionId"],
            "nonce": "00" * 16 if self.wrong_nonce else json["nonce"],
            "sequence": json["sequence"], "status": self.status,
            "uid": uid, "expiresAt": expires, "hmac": signature,
        }
        if self.alter:
            payload["uid"] = "FFFFFFFF"
        return FakeResponse(payload)


class NfcAdapterTest(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()

    def reader(self, alter=False):
        reader = NfcCardReader(self.api, "http://nfc.test", "11" * 32, "nfc-test")
        reader._http = FakeNfcHttp(reader.key, alter)
        return reader

    def test_valid_signed_card_starts_backend_session(self):
        result = self.reader().wait_for_card(threading.Event())
        self.assertTrue(result.ok)
        self.assertEqual(result.voter_ref, "backend-session")
        self.assertEqual(self.api.uid, "04A1B2C3")

    def test_altered_response_is_not_accepted(self):
        result = self.reader(alter=True).wait_for_card(threading.Event())
        self.assertFalse(result.ok)
        self.assertIsNone(self.api.uid)

    def test_timeout_invalid_uid_and_wrong_nonce(self):
        for kwargs in ({"status": "timeout"}, {"uid": "AA"}, {"wrong_nonce": True}):
            with self.subTest(kwargs=kwargs):
                api = FakeApi()
                reader = NfcCardReader(api, "http://nfc.test", "11" * 32, "nfc-test")
                reader._http = FakeNfcHttp(reader.key, **kwargs)
                self.assertFalse(reader.wait_for_card(threading.Event()).ok)
                self.assertIsNone(api.uid)

    def test_disconnect_and_cancellation(self):
        reader = self.reader()
        reader._http.post = Mock(side_effect=requests.ConnectionError())
        self.assertFalse(reader.wait_for_card(threading.Event()).ok)
        cancelled = threading.Event()
        cancelled.set()
        self.assertFalse(reader.wait_for_card(cancelled).ok)

    def test_health_distinguishes_failure_legacy_firmware_and_an_active_scan(self):
        reader = self.reader()
        reader._http.get = Mock()
        for status_code, expected in ((200, True), (503, False), (404, None)):
            with self.subTest(status_code=status_code):
                reader._http.get.return_value = Mock(status_code=status_code, json=lambda: {"status": "online"})
                self.assertIs(reader.probe_health(), expected)
                reader._http.get.assert_called_with(
                    "http://nfc.test/v1/nfc/health", timeout=(1, 3), allow_redirects=False,
                )
        reader._http.get.side_effect = requests.Timeout
        self.assertIs(reader.probe_health(), False)
        reader._http.get.reset_mock()
        with reader._io_lock:
            self.assertIsNone(reader.probe_health())
        reader._http.get.assert_not_called()


class HeartbeatTest(unittest.TestCase):
    def test_camera_queries_capture_node_and_skips_busy_device(self):
        ioctl = Mock(side_effect=[
            struct.pack("=84xII12x", 0x80000001, 0x00000001),
            struct.pack("=84xII12x", 0x80000001, 0x00800000),
        ])
        with (
            patch.object(heartbeat.sys, "platform", "linux"),
            patch.dict(sys.modules, {"fcntl": SimpleNamespace(ioctl=ioctl)}),
            patch.dict(heartbeat.os.environ, {"CAMERA_INDEX": "3"}),
            patch.object(heartbeat.os, "O_NONBLOCK", 0x800, create=True),
            patch.object(heartbeat.os, "open", return_value=9) as open_camera,
            patch.object(heartbeat.os, "close") as close_camera,
        ):
            self.assertIs(heartbeat.probe_camera(), True)
            self.assertIs(heartbeat.probe_camera(), False)
            self.assertEqual(close_camera.call_count, 2)
            self.assertEqual(open_camera.call_args.args[0], "/dev/video3")
            open_camera.side_effect = OSError(errno.EBUSY, "busy")
            self.assertIsNone(heartbeat.probe_camera())
            open_camera.side_effect = FileNotFoundError(errno.ENOENT, "missing")
            self.assertIs(heartbeat.probe_camera(), False)

    def test_worker_retries_the_authenticated_report_and_omits_unchecked_hardware(self):
        api = VotingApi("http://backend.test", "device-key-for-test")
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, True]
        nfc = Mock()
        nfc.probe_health.side_effect = [None, True]
        response = Mock(ok=True, json=lambda: {"status": "ok"})
        with (
            patch.object(heartbeat, "VotingApi", return_value=api),
            patch.object(heartbeat, "probe_camera", side_effect=[False, True]),
            patch.object(api._http, "request", side_effect=[requests.ConnectionError(), response]) as send,
            patch.object(api._http, "close") as close,
        ):
            heartbeat.run_heartbeat(stop, nfc=nfc)
        self.assertEqual(api._http.headers["X-Device-Key"], "device-key-for-test")
        first, second = send.call_args_list
        self.assertEqual(first.args, ("POST", "http://backend.test/api/v1/device/heartbeat"))
        self.assertEqual(first.kwargs["json"], {"components": {"camera": "offline"}})
        self.assertEqual(second.kwargs["json"], {"components": {"camera": "online", "nfc": "online"}})
        close.assert_called_once()


class IncidentPhotoHttpTest(unittest.TestCase):
    def test_photo_request_is_separate_and_uses_only_the_supplied_admin_key(self):
        incident_id = str(uuid.uuid4())
        api = VotingApi("http://127.0.0.1:8000", "device-key-for-test")
        self.addCleanup(api.close)
        response = MagicMock(status_code=200, headers={"Content-Type": "image/jpeg"})
        response.__enter__.return_value = response
        response.iter_content.return_value = iter((b"part-one", b"part-two"))
        with patch.object(requests.Session, "get", autospec=True, return_value=response) as get:
            self.assertEqual(api.get_incident_photo(incident_id, "clave-de-prueba"), b"part-onepart-two")
            session, path = get.call_args.args
            self.assertIsNot(session, api._http)
            self.assertFalse(session.trust_env)
            self.assertEqual(path, f"{api.base_url}/api/v1/security/incidents/{incident_id}/photo")
            self.assertEqual(get.call_args.kwargs["headers"], {
                "X-Admin-Key": "clave-de-prueba", "Accept": "image/jpeg",
            })
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            self.assertNotIn("X-Admin-Key", api._http.headers)
            for status, message in ((401, "incorrecta"), (404, "disponible"), (302, "entregar")):
                with self.subTest(status=status), self.assertRaisesRegex(IncidentPhotoError, message):
                    response.status_code = status
                    api.get_incident_photo(incident_id, "clave-de-prueba")

    def test_lan_url_uses_loopback_for_the_same_active_incident(self):
        incident_id = str(uuid.uuid4())
        api = VotingApi("http://backend.test:8123", "device-key-for-test")
        self.addCleanup(api.close)
        lock = MagicMock(status_code=200)
        lock.__enter__.return_value = lock
        lock.json.return_value = {"isLocked": True, "incidentId": incident_id}
        photo = MagicMock(status_code=200, headers={"Content-Type": "image/jpeg"})
        photo.__enter__.return_value = photo
        photo.iter_content.return_value = [b"evidence"]
        with patch.object(requests.Session, "get", autospec=True, side_effect=[lock, photo]) as get:
            self.assertEqual(api.get_incident_photo(incident_id, "clave-de-prueba"), b"evidence")
            probe, download = get.call_args_list
            self.assertEqual(probe.args[1], "http://127.0.0.1:8123/api/v1/kiosk/lock")
            self.assertEqual(probe.kwargs["headers"], {"X-Device-Key": "device-key-for-test"})
            self.assertFalse(probe.kwargs["allow_redirects"])
            self.assertEqual(download.args[1], f"http://127.0.0.1:8123/api/v1/security/incidents/{incident_id}/photo")
            self.assertEqual(download.kwargs["headers"]["X-Admin-Key"], "clave-de-prueba")

    def test_admin_credentials_are_not_sent_when_the_local_api_cannot_confirm_the_incident(self):
        api = VotingApi("http://backend.test:8123", "device-key-for-test")
        self.addCleanup(api.close)
        other_lock = MagicMock(status_code=200)
        other_lock.__enter__.return_value = other_lock
        other_lock.json.return_value = {"isLocked": True, "incidentId": str(uuid.uuid4())}
        for result in (requests.ConnectionError(), other_lock):
            with self.subTest(result=type(result).__name__):
                with patch.object(requests.Session, "get", side_effect=[result]) as get:
                    with self.assertRaisesRegex(IncidentPhotoError, "HTTPS"):
                        api.get_incident_photo(str(uuid.uuid4()), "clave-de-prueba")
                get.assert_called_once()
                self.assertEqual(get.call_args.args[0], "http://127.0.0.1:8123/api/v1/kiosk/lock")
                self.assertNotIn("X-Admin-Key", get.call_args.kwargs["headers"])


class NfcHttpIntegrationTest(unittest.TestCase):
    def test_real_http_roundtrip_with_simulator(self):
        key = b"\x11" * 32
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), build_handler(key, "nfc-test", "04A1B2C3", "ok")
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            api = FakeApi()
            reader = NfcCardReader(
                api, f"http://127.0.0.1:{server.server_port}", "11" * 32, "nfc-test"
            )
            result = reader.wait_for_card(threading.Event())
            self.assertTrue(result.ok)
            self.assertEqual(api.uid, "04A1B2C3")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class FakeCamera:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def capture_single_encoding(self):
        return [0.0] * 128


class BiometricAdapterTest(unittest.TestCase):
    def test_face_attestation_is_bound_to_session(self):
        api = FakeApi()
        verifier = FaceVerifier(
            api, "22" * 32, camera_factory=FakeCamera,
            matcher=lambda captured, records: SimpleNamespace(voter_id=7),
        )
        result = verifier.verify("backend-session", threading.Event())
        self.assertTrue(result.ok)
        self.assertEqual(api.face_payload, (True, 7))

    def test_capture_errors_do_not_submit_an_attempt(self):
        for error, kind in [
            (FaceVerificationError("camera"), "capture_error"),
            (FaceRejected("No se detectó ningún rostro."), "no_face"),
        ]:
            with self.subTest(kind=kind):
                api = FakeApi()
                camera = FakeCamera()
                camera.capture_single_encoding = Mock(side_effect=error)
                verifier = FaceVerifier(api, "22" * 32, camera_factory=lambda: camera)
                result = verifier.verify("ref", threading.Event())
                self.assertEqual(result.error_kind, kind)
                self.assertIsNone(api.face_payload)

    def test_face_mismatch_returns_backend_remaining(self):
        api = FakeApi()
        api.submit_face = Mock(return_value={"faceOk": False, "faceAttemptsRemaining": 3})
        verifier = FaceVerifier(
            api, "22" * 32, camera_factory=FakeCamera,
            matcher=Mock(side_effect=FaceRejected("mismatch")),
        )
        result = verifier.verify("ref", threading.Event())
        self.assertEqual((result.error_kind, result.attempts_remaining), ("mismatch", 3))
        self.assertFalse(api.submit_face.call_args.args[2])

    def test_fingerprint_wrong_slot_exits_polling_with_backend_remaining(self):
        api = Mock()
        api.session_status.side_effect = [
            {"fingerprintAttempts": 1},
            {"fingerprintAttempts": 2, "fingerprintAttemptsRemaining": 3},
        ]
        result = FingerprintVerifier(api, wait_s=1, poll_s=0.001).verify("ref", threading.Event())
        self.assertEqual((result.error_kind, result.attempts_remaining), ("mismatch", 3))
        self.assertEqual(api.session_status.call_count, 2)

    def test_fingerprint_only_accepts_backend_confirmation(self):
        class Api:
            calls = 0
            def request_fingerprint_command(self, ref):
                return {"commandId": "command"}
            def session_status(self, ref):
                self.calls += 1
                return {"fingerprintOk": self.calls > 1, "fingerprintCommandPending": True}
        result = FingerprintVerifier(Api(), wait_s=1, poll_s=0.001).verify("ref", threading.Event())
        self.assertTrue(result.ok)


if __name__ == "__main__":
    unittest.main()
