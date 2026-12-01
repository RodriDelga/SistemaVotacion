"""Visor administrativo de la fotografía del incidente vigente."""
from __future__ import annotations

from io import BytesIO
from typing import Callable

import customtkinter as ctk
from PIL import Image, ImageOps

from kiosk_ui.core.controller import VotingController
from kiosk_ui.core.ports import IncidentPhotoError
from kiosk_ui.ui.theme import C, Theme

PHOTO_DISPLAY_MS = 30_000


class IncidentPhotoDialog(ctk.CTkFrame):
    def __init__(
        self, parent, theme: Theme, controller: VotingController,
        incident_id: str, close: Callable[[], None],
    ) -> None:
        super().__init__(parent, fg_color=C.NAVY, corner_radius=0)
        self.incident_id = incident_id
        self._theme = theme
        self._controller = controller
        self._close = close
        self._dismiss_job: str | None = None
        self.place(relwidth=1, relheight=1)
        self.lift()

        panel = ctk.CTkFrame(self, fg_color=C.SURFACE, corner_radius=theme.s(20))
        panel.place(relx=0.5, rely=0.5, anchor="center")
        ctk.CTkLabel(panel, text="Foto del incidente", font=theme.font(34, True), text_color=C.NAVY).pack(
            padx=theme.s(32), pady=(theme.s(20), theme.s(8)),
        )
        self._message = ctk.CTkLabel(
            panel, text="Ingrese la clave administrativa.", font=theme.font(22),
            text_color=C.MUTED, wraplength=theme.s(600),
        )
        self._message.pack(padx=theme.s(28), pady=(0, theme.s(10)))
        self._entry = ctk.CTkEntry(panel, show="*", width=theme.s(410), height=theme.s(60), font=theme.font(24))
        self._entry.pack(padx=theme.s(28))
        self._entry.bind("<Return>", lambda _event: self._submit())

        self._photo = ctk.CTkLabel(panel, text="")
        self._actions = ctk.CTkFrame(panel, fg_color="transparent")
        self._actions.pack(padx=theme.s(28), pady=theme.s(18))
        theme.button(self._actions, "Cerrar", close, "secondary", compact=True, width=theme.s(165)).pack(
            side="left", padx=theme.s(6),
        )
        self._view = theme.button(self._actions, "Ver foto", self._submit, compact=True, width=theme.s(165))
        self._view.pack(side="left", padx=theme.s(6))
        self._entry.focus_set()

    def _submit(self) -> None:
        if self._view.cget("state") == "disabled":
            return
        admin_key = self._entry.get()
        if not admin_key.strip():
            self._show_error("Escriba la clave administrativa.")
            return
        self._entry.delete(0, "end")
        if not self._controller.request_incident_photo(admin_key, self._show_result):
            self._show_error("La foto ya no está disponible.")
            return
        self._entry.configure(state="disabled")
        self._theme.set_enabled(self._view, False)
        self._message.configure(text="Cargando foto…", text_color=C.MUTED)

    def _show_error(self, message: str) -> None:
        self._message.configure(text=message, text_color=C.ERR)
        self._entry.configure(state="normal")
        self._theme.set_enabled(self._view, True)
        self._entry.focus_set()

    def _show_result(self, result: bytes | IncidentPhotoError) -> None:
        if not self.winfo_exists():
            return
        if isinstance(result, IncidentPhotoError):
            self._show_error(str(result))
            return

        width = self._reverse_widget_scaling(self.winfo_width())
        height = self._reverse_widget_scaling(self.winfo_height())
        bounds = (max(1, int(width * 0.8)), max(1, int(height * 0.55)))
        try:
            with Image.open(BytesIO(result), formats=["JPEG"]) as source:
                if source.width * source.height > 8_000_000:
                    raise ValueError("Resolución excesiva")
                preview = ImageOps.exif_transpose(source).convert("RGB")
                preview.thumbnail(bounds)
        except (OSError, ValueError, Image.DecompressionBombError):
            self._show_error("La foto del incidente está dañada o no se puede mostrar.")
            return

        self._entry.pack_forget()
        self._view.pack_forget()
        self._message.pack_forget()
        self._photo.configure(image=ctk.CTkImage(light_image=preview, size=preview.size))
        self._photo.pack(before=self._actions, padx=self._theme.s(20))
        self._dismiss_job = self.after(PHOTO_DISPLAY_MS, self._close)

    def destroy(self) -> None:
        if self._dismiss_job is not None:
            self.after_cancel(self._dismiss_job)
        super().destroy()
