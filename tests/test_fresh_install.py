"""A new copy must initialize without development-machine .local files or model calls."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT.parent / 'AgentPlatformAgent'


class FreshInstallTests(unittest.TestCase):
    def test_clean_source_copy_provisions_and_loads_both_roles(self):
        with tempfile.TemporaryDirectory() as folder:
            center, collector = Path(folder) / 'server', Path(folder) / 'agent'
            for source, dest, module in ((ROOT, center, 'tracegrid_server'), (AGENT, collector, 'tracegrid')):
                for name in ('scripts', module):
                    shutil.copytree(source / name, dest / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
                self.assertFalse((dest / '.local').exists())
                result = subprocess.run([sys.executable, 'scripts/setup.py'], cwd=dest, capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            python = center / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
            profile = collector / '.local/worker.json'
            environment = {key: value for key, value in os.environ.items() if key not in ('OPENAI_API_KEY', 'TRACEGRID_SERVER_CONFIG', 'TRACEGRID_WORKER_CONFIG')}
            result = subprocess.run([str(python), 'scripts/bootstrap.py', '--no-model', '--worker-profile', str(profile)],
                                    cwd=center, env=environment, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            # Validate actual loaders in the new venvs; do not start HTTP services or scanners.
            for directory, code in ((center, 'from tracegrid_server.config import Settings; s=Settings.load(); assert not s.api_key'),
                                    (collector, 'from tracegrid.worker.config import WorkerSettings; s=WorkerSettings.load(); assert s.agent_id')):
                executable = directory / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
                result = subprocess.run([str(executable), '-c', code], cwd=directory, env=environment, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
