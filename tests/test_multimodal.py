"""Photo wire formats and safe error boundary, without network."""
import base64
import unittest
from stylemate_memory.errors import StyleMateError
from stylemate_memory.llm import OpenAIResponsesGateway
from tests.test_opencode_go import FakeTransport, gateway, SCHEMA

PHOTO = {'product_id': 'p1', 'data_url': 'data:image/jpeg;base64,' + base64.b64encode(b'jpeg-fixture').decode()}


class MultimodalTests(unittest.TestCase):
    def test_chat_attaches_labeled_photos_and_preserves_json_mode(self):
        t = FakeTransport()
        g = gateway(t)
        self.assertEqual(g.complete_with_images('compare', {'products': ['p1']}, SCHEMA, [PHOTO]), {'ok': True})
        p = t.calls[0][2]
        self.assertEqual(p['messages'][1]['content'][-1], {'type': 'image_url', 'image_url': {'url': PHOTO['data_url']}})
        self.assertEqual(p['messages'][1]['content'][-2]['text'], 'Product photo: p1')
        self.assertEqual(p['response_format'], {'type': 'json_object'})

    def test_responses_attaches_input_images_and_disables_storage(self):
        t = FakeTransport(response={'status': 'completed', 'output_text': '{"ok":true}'})
        g = OpenAIResponsesGateway(model='m', api_key='test-key', transport=t)
        g.complete_with_images('compare', {}, SCHEMA, [PHOTO])
        p = t.calls[0][2]
        self.assertFalse(p['store'])
        self.assertEqual(p['input'][0]['content'][-1], {'type': 'input_image', 'image_url': PHOTO['data_url']})

    def test_remote_urls_invalid_base64_and_excess_images_never_reach_transport(self):
        for images in ([PHOTO | {'data_url': 'https://example.invalid/x.jpg'}],
                       [PHOTO | {'data_url': 'data:image/jpeg;base64,%%%'}], [PHOTO] * 9):
            t = FakeTransport()
            with self.subTest(images=str(images)[:80]), self.assertRaises(StyleMateError) as error:
                gateway(t).complete_with_images('', {}, SCHEMA, images)
            self.assertEqual(error.exception.code, 'invalid_input')
            self.assertFalse(t.calls)
