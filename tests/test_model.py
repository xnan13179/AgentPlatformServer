import io
import json
import unittest
import urllib.error
from tracegrid_server.config import Settings
from tracegrid_server.model.responses import ResponsesModel, ModelError, NoRedirect


class ModelTests(unittest.TestCase):
    def test_provider_payload_uses_responses_and_never_persists_prompt(self):
        model = ResponsesModel(Settings(token='fixture-local-token-' * 3, api_key='fixture-key-not-real'))
        class Opener:
            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return io.BytesIO(json.dumps({'status': 'completed', 'output': [
                    {'type': 'message', 'content': [{'type': 'output_text', 'text': 'fixture'}]}]}).encode())
        opener = model.opener = Opener()
        model.respond([{'role': 'user', 'content': 'fixture'}], [])
        body = json.loads(opener.request.data)
        self.assertEqual(opener.request.full_url, 'https://api.ovooo.cfd/v1/responses')
        self.assertEqual(body['model'], 'gpt-6.1-sol')
        self.assertEqual(body['reasoning'], {'effort': 'high'})
        self.assertFalse(body['store'])
        self.assertIn('reasoning.encrypted_content', body['include'])
        self.assertEqual(opener.timeout, 90)

    def test_provider_error_does_not_expose_body_or_key(self):
        model = ResponsesModel(Settings(token='fixture-token', api_key='fixture-sensitive-key'))
        class Opener:
            def open(self, request, timeout):
                raise urllib.error.HTTPError(request.full_url, 401, 'private details', {}, io.BytesIO(b'private provider body'))
        model.opener = Opener()
        with self.assertRaises(ModelError) as error:
            model.respond([], [])
        self.assertIn('401', str(error.exception))
        self.assertNotIn('private', str(error.exception))
        self.assertNotIn('fixture-sensitive-key', str(error.exception))

    def test_redirects_are_never_followed(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.invalid'))


if __name__ == '__main__':
    unittest.main()
