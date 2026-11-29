import ast
from pathlib import Path
import unittest
from openapi_spec_validator import validate
from jsonschema import Draft202012Validator
from app.contracts import document
from app.service import SCHEMAS,READONLY


class ContractTests(unittest.TestCase):
    def test_openapi_validates_and_covers_every_implemented_literal_route(self):
        spec=document();validate(spec)
        tree=ast.parse((Path(__file__).resolve().parents[1]/'app/server.py').read_text(encoding='utf8'))
        routes={node.value for node in ast.walk(tree) if isinstance(node,ast.Constant) and isinstance(node.value,str) and node.value.startswith('/api/') and not node.value.endswith('/')}
        gateway=ast.parse((Path(__file__).resolve().parents[1]/'app/auth_gateway.py').read_text(encoding='utf8'))
        routes|={node.value for node in ast.walk(gateway) if isinstance(node,ast.Constant) and isinstance(node.value,str) and node.value.startswith('/api/mfa/') and not node.value.endswith('/')}
        self.assertEqual(routes,set(spec['paths'])-{'/api/records/{kind}','/api/records-page/{kind}'})
        self.assertNotIn('/api/webhooks/douyin',spec['paths'])
        for path,methods in spec['paths'].items():
            for method,operation in methods.items():
                if path not in ('/api/login','/api/setup','/api/status'):
                    self.assertEqual(operation['security'][0]['sessionCookie'],[])
                    if method=='post':self.assertIn('csrfHeader',operation['security'][0])
        kind=spec['paths']['/api/records/{kind}']['post']['parameters'][-1]['schema']['enum']
        self.assertEqual(set(kind),set(SCHEMAS)-READONLY)
    def test_writable_record_shapes_reject_missing_required_and_nonfinite_amount(self):
        schemas=document()['components']['schemas']
        validate_cost=Draft202012Validator(schemas['Write_cost'])
        self.assertFalse(validate_cost.is_valid({'account_id':'a','amount':10}))
        self.assertFalse(validate_cost.is_valid({'account_id':'a','amount':float('inf'),'currency':'CNY','category':'模型','occurred_at':'2026-10-30T00:00:00Z','evidence':'实际账单'}))
        self.assertTrue(validate_cost.is_valid({'account_id':'a','amount':10,'currency':'CNY','category':'模型','occurred_at':'2026-10-30T00:00:00Z','evidence':'实际账单'}))
