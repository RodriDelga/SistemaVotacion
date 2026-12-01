"""Operaciones administrativas y captura local de las credenciales."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit


class EnrollmentError(Exception):
    """Mensaje apto para mostrar al operador."""


@dataclass(frozen=True)
class VoterEnrollment:
    full_name: str
    state_name: str
    municipality_name: str
    card_uid: str
    fingerprint_slot: int
    face_embedding: str

    def payload(self) -> dict:
        return {
            "fullName": self.full_name,
            "stateName": self.state_name,
            "municipalityName": self.municipality_name,
            "cardUid": self.card_uid,
            "fingerprintSlot": self.fingerprint_slot,
            "faceEmbedding": self.face_embedding,
        }


@dataclass(frozen=True)
class FingerprintCapture:
    slot: int
    already_stored: bool = False


class RealEnrollment:
    def __init__(self, api_base_url: str) -> None:
        base = urlsplit(api_base_url.rstrip("/"))
        if not base.hostname or base.scheme not in {"http", "https"}:
            raise EnrollmentError("Usa --api-url con una URL válida de FastAPI.")
        if base.scheme == "http" and base.hostname not in {"127.0.0.1", "::1", "localhost"}:
            raise EnrollmentError("Para FastAPI en la Raspberry Pi usa 127.0.0.1. Para otro equipo usa HTTPS.")
        try:
            from requests import Session
        except ImportError as exc:
            raise EnrollmentError("Instala las dependencias de Python del proyecto para usar el alta real.") from exc
        self._url = base.geturl()
        self._http = Session()
        if base.scheme == "http":
            self._http.trust_env = False
        self._nfc = None

    def _request(self, path: str, admin_key: str, payload: dict) -> dict:
        from requests import RequestException

        missing_response = (
            "No se confirmó el alta. Vuelve a pulsar Guardar con los mismos datos."
            if path == "complete" else "FastAPI no responde. Revisa que esté activo en la Raspberry Pi."
        )
        try:
            result = self._http.post(
                f"{self._url}/api/v1/admin/enrollment/{path}",
                json=payload, headers={"X-Admin-Key": admin_key}, timeout=10, allow_redirects=False,
            )
        except RequestException as exc:
            raise EnrollmentError(missing_response) from exc

        messages = {
            401: "Clave administrativa incorrecta.",
            403: "La cuenta no tiene acceso al alta.",
            404: "Esta API necesita la actualización del módulo de alta.",
            409: "La tarjeta o la posición de huella ya pertenecen a un registro.",
            422: "FastAPI rechazó algún dato del registro. Revisa los campos y la captura.",
            423: "La urna está bloqueada. Un administrador debe desbloquearla para continuar.",
        }
        if result.status_code != 200:
            raise EnrollmentError(messages.get(result.status_code, missing_response))
        try:
            data = result.json()
        except ValueError as exc:
            raise EnrollmentError(missing_response) from exc
        if not isinstance(data, dict):
            raise EnrollmentError(missing_response)
        return data

    def check(self, admin_key: str, card_uid: str | None = None) -> set[int]:
        data = self._request("check", admin_key, {"cardUid": card_uid})
        if data.get("cardRegistered") is True:
            raise EnrollmentError("Esta tarjeta ya está registrada en el padrón.")
        slots = data.get("fingerprintSlots")
        if data.get("cardRegistered") is not False or not isinstance(slots, list):
            raise EnrollmentError("FastAPI devolvió un estado de registro inválido.")
        if any(type(slot) is not int or slot <= 0 for slot in slots):
            raise EnrollmentError("FastAPI devolvió posiciones de huella inválidas.")
        return set(slots)

    def scan_card(self) -> str:
        from kiosk_ui.adapters.real.api_client import ApiError
        from kiosk_ui.adapters.real.nfc import NfcCardReader

        if self._nfc is None:
            try:
                self._nfc = NfcCardReader()
            except (ValueError, RuntimeError) as exc:
                raise EnrollmentError("Revisa la URL y las claves del lector NFC en la configuración.") from exc
        try:
            scan = self._nfc.scan_card(threading.Event())
        except ApiError as exc:
            raise EnrollmentError(str(exc)) from exc
        if scan is None:
            raise EnrollmentError("No se detectó la tarjeta. Acércala al PN532 e inténtalo de nuevo.")
        return scan["uid"]

    @staticmethod
    def capture_face() -> str:
        from face_crypto import FaceCryptoError, load_key_ring
        from face_local import FaceRejected, FaceVerificationError, capture_encrypted_enrollment

        try:
            load_key_ring()
            return capture_encrypted_enrollment()
        except (FaceCryptoError, FaceRejected, FaceVerificationError) as exc:
            raise EnrollmentError(str(exc)) from exc
        except (ImportError, ValueError) as exc:
            raise EnrollmentError("Revisa CAMERA_INDEX y las dependencias de reconocimiento facial.") from exc

    @staticmethod
    def capture_fingerprint(port: str, busy_slots: set[int], status: Callable[[str], None]) -> FingerprintCapture:
        from voter_enrollment.fingerprint_serial import capture_fingerprint

        return capture_fingerprint(port, busy_slots, status)

    def save(self, admin_key: str, record: VoterEnrollment) -> int:
        data = self._request("complete", admin_key, record.payload())
        voter_id = data.get("voterId")
        if type(voter_id) is not int or voter_id <= 0:
            raise EnrollmentError("No se confirmó el alta. Vuelve a pulsar Guardar con los mismos datos.")
        return voter_id


class DemoEnrollment:
    """Registros ficticios aislados en memoria, incluso si existe un .env real."""

    def __init__(self) -> None:
        self._last_card = 0
        self._records: dict[str, tuple[VoterEnrollment, int]] = {}

    def check(self, admin_key: str, card_uid: str | None = None) -> set[int]:
        if admin_key != "demo":
            raise EnrollmentError("Usa la clave demo para entrar al modo de demostración.")
        if card_uid in self._records:
            raise EnrollmentError("Esta tarjeta de prueba ya fue registrada.")
        return {record.fingerprint_slot for record, _ in self._records.values()}

    def scan_card(self) -> str:
        self._last_card += 1
        return f"D0{self._last_card:06X}"

    @staticmethod
    def capture_face() -> str:
        return "vector-facial-ficticio"

    @staticmethod
    def capture_fingerprint(_port: str, busy_slots: set[int], status: Callable[[str], None]) -> FingerprintCapture:
        status("Simulando dos lecturas del mismo dedo…")
        return FingerprintCapture(next(slot for slot in range(1, len(busy_slots) + 2) if slot not in busy_slots))

    def save(self, admin_key: str, record: VoterEnrollment) -> int:
        if admin_key != "demo":
            raise EnrollmentError("Usa la clave demo para entrar al modo de demostración.")
        prior = self._records.get(record.card_uid)
        if prior and prior[0] == record:
            return prior[1]
        if record.fingerprint_slot in self.check(admin_key, record.card_uid):
            raise EnrollmentError("La posición de prueba ya está ocupada.")
        voter_id = len(self._records) + 1
        self._records[record.card_uid] = record, voter_id
        return voter_id
