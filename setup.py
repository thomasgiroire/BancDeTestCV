from pathlib import Path
import re

from setuptools import find_packages, setup

# Source unique de la version : banc_test/__init__.py (fixée aussi par packaging/set_version.py).
_INIT = Path(__file__).resolve().parent / "banc_test" / "__init__.py"
_MATCH = re.search(r'^__version__\s*=\s*"([^"]+)"', _INIT.read_text(encoding="utf-8"), re.MULTILINE)
if _MATCH is None:
    raise RuntimeError(f"__version__ introuvable dans {_INIT}")

setup(
    name="banc-test-cv",
    version=_MATCH.group(1),
    description="Architecture modulaire de pilotage du banc de test lecteur de carte à puce (SESAM-Vitale / CPS)",
    packages=find_packages(include=["banc_test", "banc_test.*"]),
    # Le firmware Arduino est embarqué dans le paquet (pip / pipx / wheel) : `banc-cv flash-firmware` en a besoin.
    package_data={"banc_test": ["firmware/banc_test_servo/*.ino"]},
    python_requires=">=3.9",
    install_requires=[
        "pyserial>=3.5",
        "pyscard>=2.0",
    ],
    extras_require={
        "packaging": ["pyinstaller>=6.0"],
    },
    entry_points={
        "console_scripts": [
            "banc-cv=banc_test.cli:main",
        ],
    },
)
