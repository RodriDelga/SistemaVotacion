"""Regresiones del alta USB, sin placas conectadas."""
import unittest
from unittest.mock import Mock

from voter_enrollment.fingerprint_serial import _capture
from voter_enrollment.services import EnrollmentError, FingerprintCapture, RealEnrollment


class VoterEnrollmentSerialTest(unittest.TestCase):
    def stream(self, *status_lines):
        device = Mock()
        device.readline.side_effect = [b"ALTA1 READY\r\n", *status_lines]
        return device

    def test_chooses_slot_free_in_both_the_sensor_and_registry(self):
        device = self.stream(
            b"ALTA1 SLOTS 10 1 3", b"\r\n", b"ALTA1 FIRST\r\n",
            b"ALTA1 REMOVE\r\n", b"ALTA1 SECOND\r\n", b"ALTA1 STORED 4\r\n",
        )
        status = Mock()
        self.assertEqual(_capture(device, {2}, status), FingerprintCapture(4))
        self.assertEqual([call.args[0] for call in device.write.call_args_list], [b"g\n", b"n\n", b"4\n"])
        self.assertEqual(status.call_count, 3)

    def test_recovers_only_an_unassigned_template_confirmed_by_the_sensor(self):
        for busy, existing, expected_error in (({1}, 1, "asignada"), (set(), 4, "inventario"), (set(), 1, None)):
            with self.subTest(busy=busy, existing=existing):
                device = self.stream(b"ALTA1 SLOTS 10 1\n", f"ALTA1 EXISTING {existing}\n".encode("ascii"))
                if expected_error:
                    with self.assertRaisesRegex(EnrollmentError, expected_error):
                        _capture(device, busy, Mock())
                else:
                    self.assertEqual(_capture(device, busy, Mock()), FingerprintCapture(existing, already_stored=True))

    def test_never_accepts_a_different_slot_or_incomplete_sensor_inventory(self):
        for frames in (
            (b"ALTA1 SLOTS 8 1\n", b"ALTA1 STORED 9\n"),
            (b"ALTA1 ERROR INVENTORY\n",),
        ):
            with self.subTest(frames=frames), self.assertRaises(EnrollmentError):
                _capture(self.stream(*frames), set(), Mock())

    def test_remote_admin_url_requires_https(self):
        with self.assertRaisesRegex(EnrollmentError, "HTTPS"):
            RealEnrollment("http://backend.test:8000")
