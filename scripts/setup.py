"""Create the project virtual environment without credentials or starting services."""
import os
from pathlib import Path
import subprocess
import venv

ROOT = Path(__file__).resolve().parents[1]


def main():
    environment = ROOT / '.venv'
    python = environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.is_file():
        venv.EnvBuilder(with_pip=True).create(environment)
    subprocess.run([str(python), '-c', 'import tracegrid_server.config; print("Control center imports OK")'], cwd=ROOT, check=True)
    print('Environment ready. Next: ' + str(python) + ' scripts/bootstrap.py')
    print('No service started. No private settings copied.')


if __name__ == '__main__':
    main()
