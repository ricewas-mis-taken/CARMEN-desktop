"""No tiny text: nothing in the app asks for letters under 14px."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_text_under_14px():
    files = [*ROOT.glob("*.py"), *ROOT.glob("qt_ui/*.py"), *ROOT.glob("mac-os/mac_os/*.py"), ROOT / "styles.qss"]
    found = []
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            sizes = [float(n) for n in re.findall(r"font-size: *([0-9.]+)px", line)]
            sizes += [float(n) for n in re.findall(r"setPixelSize\((\d+)\)", line)]
            found += [f"{path.name}:{number}" for n in sizes if n < 14]
    assert not found
