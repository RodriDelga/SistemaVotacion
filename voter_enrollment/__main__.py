"""Ejecute python -m voter_enrollment o python -m voter_enrollment --demo."""
from __future__ import annotations

import argparse
import os

import customtkinter as ctk

from voter_enrollment.services import DemoEnrollment, EnrollmentError, RealEnrollment
from voter_enrollment.window import EnrollmentApp


def main() -> None:
    parser = argparse.ArgumentParser(description="Alta administrativa de votantes")
    parser.add_argument("--demo", action="store_true", help="usar capturas y un padrón ficticios en memoria")
    parser.add_argument("--serial-port", default=os.getenv("FINGERPRINT_SERIAL_PORT", ""),
                        help="puerto USB del ESP32 de huellas, por ejemplo /dev/ttyUSB0 o COM3")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000",
                        help="URL de FastAPI")
    args = parser.parse_args()

    try:
        services = DemoEnrollment() if args.demo else RealEnrollment(args.api_url)
    except (EnrollmentError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")

    ctk.set_appearance_mode("light")
    ctk.set_default_color_theme("blue")
    EnrollmentApp(services, demo=args.demo, serial_port=args.serial_port).mainloop()


if __name__ == "__main__":
    main()
