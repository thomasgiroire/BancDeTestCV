"""Package modulaire de pilotage du banc de test lecteur de carte à puce (SESAM-Vitale / CPS)."""

from banc_test.bench import ActionResult, BenchController
from banc_test.config import CalibrationStore, SlotCalibration, resolve_calibration_path
from banc_test.hardware.reader import CardState, ReaderNotFoundError, SmartCardReader
from banc_test.hardware.servo import REST_ANGLE, ServoDriver, ServoError, find_arduino_port

__version__ = "0.3.0"

__all__ = [
    "ActionResult",
    "BenchController",
    "CalibrationStore",
    "CardState",
    "REST_ANGLE",
    "ReaderNotFoundError",
    "ServoDriver",
    "ServoError",
    "SlotCalibration",
    "SmartCardReader",
    "__version__",
    "find_arduino_port",
    "resolve_calibration_path",
]
