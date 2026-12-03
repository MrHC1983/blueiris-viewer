"""Load the dependency-light viewer modules without starting Home Assistant."""

import importlib
from pathlib import Path
import sys
from types import ModuleType


def load_module(name):
    package_name = "_blueiris_viewer_test_target"
    if package_name not in sys.modules:
        package = ModuleType(package_name)
        package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components" / "blueiris_viewer")]
        sys.modules[package_name] = package
    return importlib.import_module(f"{package_name}.{name}")
