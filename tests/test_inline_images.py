"""Inline image placement, viewport clipping, and full-resolution payloads."""
import base64
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from gpty.inline_images import ImageEntry, image_layout, message_items, native_image


class InlineImageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'sample-image.png'
        Image.new('RGB', (512, 512), 'red').save(self.path)

    def test_images_stay_with_their_message(self):
        client = SimpleNamespace(archive_path=self.root, archive_manifest=[
            {'source': 'sediment://file_abc', 'status': 'saved', 'file': self.path.name}])
        message = {'author': {'role': 'tool'}, 'content': {'content_type': 'multimodal_text',
                    'parts': [{'asset_pointer': 'sediment://file_abc'}]}}
        text = {'author': {'role': 'assistant'}, 'content': {'parts': ['After the image']}}
        items = message_items([message, text], client)
        index = next(i for i, item in enumerate(items) if isinstance(item, ImageEntry))
        self.assertFalse(items[index].expanded)
        self.assertIn('After the image', items[-1])

    def test_native_partial_view_keeps_source_width(self):
        entry = ImageEntry(self.path, expanded=True)
        rows = image_layout(entry, 80, 10)
        self.assertEqual(len(rows), 10)
        with patch.dict('os.environ', {'TERM_PROGRAM': 'vscode'}, clear=True):
            output = native_image(rows[2], 5, {})
        data = output.split(':', 1)[1].rstrip('\x07')
        with Image.open(io.BytesIO(base64.b64decode(data))) as image:
            self.assertEqual(image.size, (512, 256))
        self.assertIn('height=5;', output)
