import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch


class BootstrapTests(unittest.TestCase):
    def test_enrollment_has_no_fixed_network_and_can_be_repeated(self):
        source = Path(__file__).resolve().parents[1] / 'scripts/bootstrap.py'
        spec = importlib.util.spec_from_file_location('bootstrap_fixture', source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            module.ROOT = Path(folder)
            with patch('sys.argv', ['bootstrap.py']), patch.dict('os.environ', {'OPENAI_API_KEY': 'fixture-key'}), redirect_stdout(io.StringIO()):
                module.main()
                original = (module.ROOT / '.local/settings.json').read_bytes()
                module.main()
            self.assertEqual((module.ROOT / '.local/settings.json').read_bytes(), original)
            center = json.loads(original)
            worker = json.loads((module.ROOT / '.local/provision/local-agent.json').read_text())
            self.assertNotIn('allowedScopes', center['agents']['local-agent'])
            self.assertNotIn('allowedScopes', worker)
            self.assertNotIn('apiKey', worker)


if __name__ == '__main__':
    unittest.main()
