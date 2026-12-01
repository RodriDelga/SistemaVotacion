"""Formulario local para dar de alta a una persona con tres capturas."""
from __future__ import annotations

import queue
import threading
from functools import partial
from tkinter import messagebox
from typing import Any, Callable

import customtkinter as ctk

from kiosk_ui.ui.theme import C, Theme
from voter_enrollment.fingerprint_serial import list_ports
from voter_enrollment.services import (
    DemoEnrollment, EnrollmentError, FingerprintCapture, RealEnrollment, VoterEnrollment,
)


class EnrollmentApp(ctk.CTk):
    def __init__(self, services: RealEnrollment | DemoEnrollment, *, demo: bool, serial_port: str) -> None:
        super().__init__()
        self._services = services
        self._demo = demo
        self._admin_key = ""
        self._card_uid = ""
        self._face_embedding = ""
        self._fingerprint: FingerprintCapture | None = None
        self._busy = False
        self._updates: queue.Queue[Callable[[], None]] = queue.Queue()

        width = min(870, self.winfo_screenwidth() - 24)
        height = min(720, self.winfo_screenheight() - 52)
        self.geometry(f"{width}x{height}")
        self.minsize(580, 360)
        self.title("Alta de votantes")
        self.configure(fg_color=C.BG)
        self._theme = Theme(height)
        self._s = self._theme.s

        header = ctk.CTkFrame(self, fg_color=C.NAVY, corner_radius=0)
        header.pack(fill="x")
        self._label(header, "Alta de votantes", 38, bold=True, color="white").pack(
            side="left", padx=self._s(34), pady=self._s(12),
        )
        if demo:
            self._label(header, "Demostración", 22, color=C.HEADER_SUB).pack(
                side="right", padx=self._s(34),
            )

        self._login = self._build_login()
        self._registration = self._build_registration(serial_port)
        self._login.pack(fill="both", expand=True)
        self._password.focus_set()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(60, self._pump)
        self._refresh_controls()

    def _label(self, master, text: str, size: int = 22, *, bold: bool = False, color: str = C.TEXT, **kwargs):
        return ctk.CTkLabel(master, text=text, font=self._theme.font(size, bold), text_color=color, **kwargs)

    def _build_login(self) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self, fg_color=C.BG, corner_radius=0)
        panel = ctk.CTkFrame(frame, fg_color=C.SURFACE, border_width=1, border_color=C.BORDER, corner_radius=self._s(20))
        panel.place(relx=0.5, rely=0.45, anchor="center")
        self._label(panel, "Acceso administrativo", 32, bold=True).pack(
            padx=self._s(48), pady=(self._s(30), self._s(14)),
        )
        self._label(panel, "Clave: demo" if self._demo else "Clave administrativa", color=C.MUTED).pack(
            padx=self._s(36), anchor="w",
        )
        self._password = ctk.CTkEntry(
            panel, show="*", width=self._s(400), height=self._s(54), font=self._theme.font(24),
        )
        self._password.pack(padx=self._s(36), pady=(0, self._s(12)))
        self._password.bind("<Return>", lambda _event: self._sign_in())
        self._sign_in_button = self._theme.button(
            panel, "Entrar", self._sign_in, compact=True, width=self._s(190),
        )
        self._sign_in_button.pack(padx=self._s(36), anchor="w")
        self._login_message = self._label(panel, "", 20, color=C.MUTED, wraplength=self._s(400))
        self._login_message.pack(padx=self._s(36), pady=(self._s(10), self._s(18)))
        return frame

    def _build_registration(self, serial_port: str) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self, fg_color=C.BG, corner_radius=0)
        actions = ctk.CTkFrame(frame, fg_color=C.SURFACE, corner_radius=0)
        actions.pack(side="bottom", fill="x")
        self._status = self._label(
            actions, "", 20, height=self._s(25), color=C.MUTED, wraplength=self._s(730), justify="left",
        )
        self._status.pack(padx=self._s(25), pady=(self._s(9), self._s(5)), anchor="w")

        buttons = ctk.CTkFrame(actions, fg_color="transparent")
        buttons.pack(padx=self._s(25), pady=(0, self._s(12)), fill="x")
        self._logout = self._theme.button(buttons, "Cerrar sesión", self._sign_out, "secondary", compact=True)
        self._logout.pack(side="left")
        self._clear = self._theme.button(buttons, "Limpiar", self._clear_form, "secondary", compact=True)
        self._clear.pack(side="right")
        self._save = self._theme.button(
            buttons, "Guardar votante", self._save_voter, compact=True, width=self._s(260),
        )
        self._save.pack(side="right", padx=self._s(12))

        form = ctk.CTkScrollableFrame(frame, fg_color=C.BG, corner_radius=0)
        form.pack(fill="both", expand=True, padx=self._s(20), pady=(self._s(12), 0))
        personal = ctk.CTkFrame(form, fg_color=C.SURFACE, corner_radius=self._s(16))
        personal.pack(fill="x", padx=self._s(4), pady=(0, self._s(10)))
        personal.grid_columnconfigure((0, 1), weight=1, uniform="region")
        self._name = self._field(personal, "Nombre completo", 0, 0, span=2)
        self._state = self._field(personal, "Estado", 1, 0)
        self._municipality = self._field(personal, "Municipio o alcaldía", 1, 1)
        self._entries = (self._name, self._state, self._municipality)

        factors = ctk.CTkFrame(form, fg_color=C.SURFACE, corner_radius=self._s(16))
        factors.pack(fill="x", padx=self._s(4))
        self._card_text, self._card_button = self._factor(factors, "Tarjeta RFID/NFC", "Escanear tarjeta", self._read_card)
        self._face_text, self._face_button = self._factor(factors, "Rostro", "Capturar rostro", self._read_face)
        self._finger_text, self._finger_button = self._factor(factors, "Huella dactilar", "Capturar huella", self._read_finger)
        self._serial_port = None
        if not self._demo:
            usb = ctk.CTkFrame(factors, fg_color="transparent")
            usb.pack(fill="x", padx=self._s(20), pady=(0, self._s(14)))
            self._label(usb, "Puerto USB", 20, color=C.MUTED).pack(side="left", padx=(0, self._s(12)))
            ports = list_ports()
            self._serial_port = ctk.CTkComboBox(usb, values=ports, width=self._s(310), font=self._theme.font(20))
            self._serial_port.set(serial_port or (ports[0] if len(ports) == 1 else ""))
            self._serial_port.pack(side="left")
        return frame

    def _field(self, master, title: str, row: int, column: int, *, span: int = 1) -> ctk.CTkEntry:
        self._label(master, title, 22, bold=True, height=self._s(29)).grid(
            row=row * 2, column=column, columnspan=span, sticky="w", padx=self._s(20), pady=(self._s(8), 0),
        )
        entry = ctk.CTkEntry(master, height=self._s(45), font=self._theme.font(22), border_color=C.BORDER)
        entry.grid(
            row=row * 2 + 1, column=column, columnspan=span, sticky="ew",
            padx=self._s(20), pady=(0, self._s(14) if row == 1 else 0),
        )
        return entry

    def _factor(self, master, title: str, button: str, command):
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.pack(fill="x", padx=self._s(20), pady=self._s(6))
        action = self._theme.button(row, button, command, compact=True, width=self._s(252))
        action.pack(side="right")
        texts = ctk.CTkFrame(row, fg_color="transparent")
        texts.pack(side="left", fill="both", expand=True, padx=(0, self._s(12)))
        self._label(texts, title, 24, bold=True, height=self._s(30)).pack(anchor="w")
        state = self._label(texts, "Pendiente", 19, color=C.MUTED, height=self._s(24))
        state.pack(anchor="w")
        return state, action

    def _notify(self, message: str, color: str = C.MUTED) -> None:
        label = self._status if self._admin_key else self._login_message
        label.configure(text=message, text_color=color)

    def _refresh_controls(self) -> None:
        ready = bool(self._admin_key) and not self._busy
        self._password.configure(state="disabled" if self._busy else "normal")
        self._theme.set_enabled(self._sign_in_button, not self._busy)
        self._theme.set_enabled(self._card_button, ready and not self._card_uid)
        self._theme.set_enabled(self._face_button, ready and bool(self._card_uid) and not self._face_embedding)
        self._theme.set_enabled(self._finger_button, ready and bool(self._face_embedding) and self._fingerprint is None)
        self._theme.set_enabled(self._save, ready and self._fingerprint is not None)
        self._theme.set_enabled(self._clear, ready, "secondary")
        self._theme.set_enabled(self._logout, ready, "secondary")
        for field in self._entries:
            field.configure(state="normal" if ready and not self._card_uid else "disabled")
        if self._serial_port is not None:
            self._serial_port.configure(state="normal" if ready and self._fingerprint is None else "disabled")

    def _run(self, task: Callable[[], Any], finish: Callable[[Any], None], hint: str) -> None:
        if self._busy:
            return
        self._busy = True
        self._refresh_controls()
        self._notify(hint)

        def work() -> None:
            try:
                value = task()
            except EnrollmentError as exc:
                self._updates.put(partial(self._failed, str(exc)))
            except Exception:
                self._updates.put(partial(self._failed, "No se pudo completar la operación. Revisa la configuración."))
            else:
                self._updates.put(partial(self._finished, finish, value))

        threading.Thread(target=work, daemon=True, name="enrollment-worker").start()

    def _pump(self) -> None:
        while True:
            try:
                update = self._updates.get_nowait()
            except queue.Empty:
                break
            update()
        self.after(60, self._pump)

    def _failed(self, message: str) -> None:
        self._busy = False
        self._refresh_controls()
        self._notify(message, C.ERR)

    def _finished(self, finish: Callable[[Any], None], value: Any) -> None:
        self._busy = False
        finish(value)
        self._refresh_controls()

    def _sign_in(self) -> None:
        if self._busy or self._admin_key:
            return
        key = self._password.get().strip()
        if not key or not key.isascii():
            self._notify("Escribe la clave administrativa.", C.ERR)
            return
        self._password.delete(0, "end")

        def show_form(_):
            self._admin_key = key
            self._login.pack_forget()
            self._registration.pack(fill="both", expand=True)
            self._notify("Completa los datos del votante y escanea su tarjeta.")
            self.after_idle(self._name.focus_set)

        self._run(lambda: self._services.check(key), show_form, "Verificando la clave…")

    def _identity(self) -> tuple[str, str, str]:
        return self._name.get().strip(), self._state.get().strip(), self._municipality.get().strip()

    def _read_card(self) -> None:
        if not self._admin_key or self._card_uid or self._busy:
            return
        name, state, municipality = self._identity()
        if not all((name, state, municipality)):
            self._notify("Escribe el nombre completo, el estado y el municipio antes de escanear.", C.ERR)
            return
        if len(name) > 200 or max(len(state), len(municipality)) > 100:
            self._notify("El nombre admite 200 caracteres. El estado y el municipio admiten 100.", C.ERR)
            return
        key = self._admin_key

        def read():
            card = self._services.scan_card()
            self._services.check(key, card)
            return card

        def ready(card):
            self._card_uid = card
            self._card_text.configure(text=f"Tarjeta leída · final {card[-4:]}", text_color=C.OK)
            self._notify("Coloca a la misma persona frente a la cámara para capturar el rostro.")

        self._run(read, ready, "Acerca la tarjeta RFID/NFC al PN532…")

    def _read_face(self) -> None:
        if not self._card_uid or self._face_embedding or self._busy:
            return

        def ready(embedding):
            self._face_embedding = embedding
            label = "Captura simulada" if self._demo else "Capturado y cifrado"
            self._face_text.configure(text=label, text_color=C.OK)
            self._notify("Captura la huella de la misma persona.")

        self._run(self._services.capture_face, ready, "Pide a la persona que mire al frente. Capturando rostro…")

    def _read_finger(self) -> None:
        if not self._face_embedding or self._fingerprint is not None or self._busy:
            return
        port = self._serial_port.get() if self._serial_port is not None else ""
        key, card = self._admin_key, self._card_uid

        def read():
            used_slots = self._services.check(key, card)
            return self._services.capture_fingerprint(port, used_slots, self._progress)

        def ready(fingerprint):
            self._fingerprint = fingerprint
            label = "Verificada en el lector" if fingerprint.already_stored else "Captura completada"
            self._finger_text.configure(text=label, text_color=C.OK)
            self._notify("Revisa los datos y pulsa Guardar votante.")

        self._run(read, ready, "Preparando el lector de huellas…")

    def _progress(self, message: str) -> None:
        self._updates.put(partial(self._notify, message))

    def _save_voter(self) -> None:
        if self._fingerprint is None or not self._admin_key or self._busy:
            return
        name, state, municipality = self._identity()
        record = VoterEnrollment(name, state, municipality, self._card_uid,
                                 self._fingerprint.slot, self._face_embedding)
        key = self._admin_key

        def saved(voter_id):
            self._reset_record()
            noun = "Registro de demo" if self._demo else "Votante"
            self._notify(f"{noun} #{voter_id} guardado.", C.OK)

        self._run(lambda: self._services.save(key, record), saved, "Guardando votante…")

    def _reset_record(self) -> None:
        self._card_uid = self._face_embedding = ""
        self._fingerprint = None
        for field in self._entries:
            field.configure(state="normal")
            field.delete(0, "end")
        for label in (self._card_text, self._face_text, self._finger_text):
            label.configure(text="Pendiente", text_color=C.MUTED)

    def _can_discard(self) -> bool:
        if self._busy:
            return False
        return self._fingerprint is None or messagebox.askyesno(
            "Cerrar el registro actual",
            "La huella de este registro quedó en el lector. Puedes recuperarla presentando el mismo dedo. ¿Continuar?",
            parent=self,
        )

    def _clear_form(self) -> None:
        if self._can_discard():
            self._reset_record()
            self._refresh_controls()
            self._notify("Completa los datos del votante y escanea su tarjeta.")

    def _sign_out(self) -> None:
        if self._can_discard():
            self._reset_record()
            self._admin_key = ""
            self._registration.pack_forget()
            self._login.pack(fill="both", expand=True)
            self._notify("")
            self._refresh_controls()
            self._password.focus_set()

    def _close(self) -> None:
        if self._busy:
            self._notify("Espera a que termine la operación en curso.", C.WARN)
            return
        if self._can_discard():
            self._admin_key = ""
            self.destroy()
