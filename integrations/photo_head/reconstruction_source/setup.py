"""Create an isolated environment; reuse compatible preinstalled CPU packages."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent


def main():
    python = ROOT / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.exists():
        venv.EnvBuilder(with_pip=True, system_site_packages=True).create(ROOT / '.venv')
    check = subprocess.run([str(python), '-c', 'import torch, numpy, scipy, cv2, PIL'], capture_output=True)
    if check.returncode:
        subprocess.run([str(python), '-m', 'pip', 'install', '-r', str(ROOT / 'requirements.txt')], check=True)
    subprocess.run([str(python), str(ROOT / 'assets_io.py')], check=True)
    print(f'Ready. Run: {python} {ROOT / "run.py"} --input {ROOT / "examples/sample.jpg"}')


if __name__ == '__main__':
    main()
