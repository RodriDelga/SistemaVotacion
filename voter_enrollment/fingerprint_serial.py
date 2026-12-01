"""Alta USB en el ESP32 de huella. Solo recibe posiciones y avisos del lector."""
from __future__ import annotations

import os
import time
from typing import Callable

from voter_enrollment.services import EnrollmentError, FingerprintCapture

PREFIX = b"ALTA1 "
PROMPTS = {
    "INVENTORY": "Consultando las posiciones libres del lector…",
    "FIRST": "Coloca el dedo sobre el lector.",
    "REMOVE": "Retira el dedo del lector.",
    "SECOND": "Coloca el mismo dedo de nuevo.",
}
ERRORS = {
    "BUSY": "El ESP32 está verificando una huella de votación. Cierra el kiosco y vuelve a intentar.",
    "SENSOR": "El ESP32 no detecta el sensor de huellas. Revisa el montaje.",
    "INVENTORY": "El lector no confirmó las posiciones libres. Revisa la conexión al sensor.",
    "SLOT": "El lector rechazó la posición seleccionada. Vuelve a consultar el lector.",
    "CAPTURE": "El lector no obtuvo las dos lecturas. Vuelve a capturar la huella.",
    "SEARCH": "No se pudo comprobar la huella en el lector.",
    "FULL": "El lector no tiene posiciones libres para otra huella.",
    "MISMATCH": "Las dos lecturas eran distintas. Usa el mismo dedo.",
    "STORE": "El sensor no confirmó el guardado. Vuelve a presentar el mismo dedo para comprobarlo.",
}


def list_ports() -> list[str]:
    try:
        from serial.tools.list_ports import comports
    except ImportError:
        return []
    return sorted(port.device for port in comports())


def _frame(stream, deadline: float) -> list[str]:
    line = bytearray()
    while time.monotonic() < deadline:
        line.extend(stream.readline(4096))
        if len(line) > 400_000:
            raise EnrollmentError("El ESP32 devolvió un mensaje serie demasiado largo.")
        if line.endswith(b"\n"):
            if line.startswith(PREFIX):
                try:
                    return line[len(PREFIX):].decode("ascii").split()
                except UnicodeError as exc:
                    raise EnrollmentError("El ESP32 devolvió un mensaje serie inválido.") from exc
            line.clear()
    return []


def _capture(stream, busy_slots: set[int], status: Callable[[str], None]) -> FingerprintCapture:
    for _ in range(14):
        stream.write(b"g\n")
        if _frame(stream, time.monotonic() + 3) == ["READY"]:
            break
    else:
        raise EnrollmentError("El ESP32 no respondió al alta. Revisa el puerto y carga el firmware actualizado.")

    stream.write(b"n\n")
    selected = None
    sensor_slots: set[int] = set()
    deadline = time.monotonic() + 55
    while frame := _frame(stream, deadline):
        action, *parts = frame
        if action == "ERROR":
            raise EnrollmentError(ERRORS.get(parts[0] if parts else "", "El lector rechazó el alta."))
        if action in PROMPTS:
            status(PROMPTS[action])
            continue
        try:
            numbers = [int(value) for value in parts]
        except ValueError as exc:
            raise EnrollmentError("El ESP32 devolvió posiciones de huella inválidas.") from exc

        if action == "SLOTS" and selected is None and numbers:
            maximum, *occupied = numbers
            if not 1 <= maximum < 65535 or any(not 0 <= slot <= maximum + 1 for slot in occupied):
                raise EnrollmentError("El ESP32 devolvió un inventario de huellas inválido.")
            sensor_slots = set(occupied)
            unavailable = busy_slots | sensor_slots
            selected = next((slot for slot in range(1, maximum + 1) if slot not in unavailable), 0)
            stream.write(f"{selected}\n".encode("ascii"))
            deadline = time.monotonic() + 42
        elif action == "STORED" and numbers == [selected] and selected:
            return FingerprintCapture(selected)
        elif action == "EXISTING" and len(numbers) == 1 and selected is not None:
            (slot,) = numbers
            if slot <= 0 or slot in busy_slots:
                raise EnrollmentError("Esta huella ya está asignada. Solicita al operador que revise el padrón.")
            if slot not in sensor_slots:
                raise EnrollmentError("El lector devolvió una posición fuera del inventario confirmado.")
            return FingerprintCapture(slot, already_stored=True)
        elif action != "READY":
            raise EnrollmentError("El ESP32 devolvió un resultado de alta inesperado.")

    raise EnrollmentError("El lector no confirmó el alta. Vuelve a presentar el mismo dedo para comprobarlo.")


def capture_fingerprint(port: str, busy_slots: set[int], status: Callable[[str], None]) -> FingerprintCapture:
    if not port.strip():
        raise EnrollmentError("Selecciona el puerto USB del ESP32 de huellas.")
    try:
        import serial
    except ImportError as exc:
        raise EnrollmentError("Instala pyserial en el entorno de Python de la app.") from exc

    try:
        stream = serial.Serial(
            port=None, baudrate=115200, timeout=0.25, write_timeout=2,
            exclusive=True if os.name == "posix" else None,
        )
        stream.port = port.strip()
        stream.dtr = False
        stream.rts = False
        with stream:
            stream.reset_input_buffer()
            status("Conectando al ESP32 de huellas por USB…")
            return _capture(stream, busy_slots, status)
    except (serial.SerialException, OSError, ValueError) as exc:
        raise EnrollmentError("No se pudo usar el puerto USB. Revisa el cable, permisos y monitor serie.") from exc
