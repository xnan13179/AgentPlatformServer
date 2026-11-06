import ast
import unittest
from pathlib import Path


class BoundaryTests(unittest.TestCase):
    def test_center_and_collector_derive_the_same_networks_without_accepting_default_routes(self):
        from tracegrid_server.domain.network.scopes import interface_scopes
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'AgentPlatformAgent'))
        from tracegrid.domain.network.scopes import interface_scopes as collector_scopes
        report = {'available': True, 'interfaces': [
            {'cidr': '10.236.194.0/24', 'ip': '10.236.194.90'},
            {'cidr': '192.168.1.0/24', 'ip': '10.0.0.1'},
            {'cidr': '0.0.0.0/0'}, {'cidr': '8.8.8.0/24'}, {'cidr': 'invalid'}]}
        self.assertEqual(interface_scopes(report), ['10.236.194.0/24'])
        self.assertEqual(interface_scopes(report), collector_scopes(report))
        self.assertEqual(interface_scopes({'available': False, 'interfaces': report['interfaces']}), [])

    def test_center_and_collector_validate_the_same_versioned_operator_contract(self):
        from tracegrid_server.domain.network.plan import SPECS, default_plan
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'AgentPlatformAgent'))
        from tracegrid.domain.network.plan import SPECS as collector_specs, validate_plan
        self.assertEqual(SPECS, collector_specs)
        self.assertEqual(validate_plan(default_plan()), default_plan())

    def test_center_never_imports_collectors_or_spawns_scanners(self):
        root = Path(__file__).resolve().parents[1] / 'tracegrid_server'
        for path in root.rglob('*.py'):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or '']
                else:
                    continue
                self.assertFalse(any(name == 'tracegrid' or name.startswith(('tracegrid.', 'subprocess')) for name in names), path)


if __name__ == '__main__':
    unittest.main()
