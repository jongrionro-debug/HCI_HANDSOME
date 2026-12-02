"""Image-byte cache identity, local files only; no model download or GPU."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import build_image_embeddings as embeddings


@unittest.skipUnless(importlib.util.find_spec('numpy'), 'numpy is not installed')
class EmbeddingCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def cache(self, name, **metadata):
        import numpy as np
        path = self.root / name
        np.savez(path, keys=['image@1'], vectors=[[1., 0.]], model='model-a', **metadata)
        return path

    def test_same_version_with_changed_bytes_is_never_reused(self):
        cache = self.cache('cache.npz', image_sha256=['old-bytes'])
        self.assertEqual(embeddings.reusable_vectors([cache], {'image@1': 'new-bytes'}, 'model-a'), {})

    def test_same_bytes_can_reuse_across_new_catalog_versions_and_ids(self):
        cache = self.cache('cache.npz', image_sha256=['same-bytes'])
        result = embeddings.reusable_vectors([cache], {'new-image@7': 'same-bytes'}, 'model-a')
        self.assertEqual(result['new-image@7'].tolist(), [1., 0.])
        self.assertEqual(embeddings.reusable_vectors([cache], {'new-image@7': 'same-bytes'}, 'model-b'), {})

    def test_legacy_cache_requires_its_original_catalog_and_matching_hash(self):
        cache = self.cache('legacy.npz')
        self.assertEqual(embeddings.reusable_vectors([cache], {'image@1': 'same-bytes'}, 'model-a'), {})
        db = self.root / 'old.sqlite3'
        with closing(sqlite3.connect(db)) as connection:
            connection.execute('CREATE TABLE catalog_images (image_id,version,source_json,active)')
            connection.execute('INSERT INTO catalog_images VALUES (?,?,?,?)', ('image', 1, json.dumps({'sha256':'same-bytes'}), 1))
            connection.commit()
        self.assertIn('image@1', embeddings.reusable_vectors([cache], {'image@1':'same-bytes'}, 'model-a', db))
        self.assertEqual(embeddings.reusable_vectors([cache], {'image@1':'changed'}, 'model-a', db), {})
        with closing(sqlite3.connect(db)) as connection:
            connection.execute('UPDATE catalog_images SET version=2')
            connection.commit()
        self.assertEqual(embeddings.reusable_vectors([cache], {'image@1':'same-bytes'}, 'model-a', db), {})

    def test_atomic_checkpoint_keeps_only_available_vectors_and_their_fingerprints(self):
        import numpy as np
        path = self.root / 'embeddings.npz'
        shape = embeddings.save_vectors(path, [('a@1', None), ('b@1', None), ('missing@1', None)],
                    {'a@1': [1., 0.]}, {'b@1': [0., 1.]}, {'a@1':'a', 'b@1':'b'}, 'model-a', 12.)
        self.assertEqual(shape, (2, 2))
        self.assertFalse(path.with_name(path.name+'.tmp').exists())
        with np.load(path, allow_pickle=False) as cache:
            self.assertEqual(cache['keys'].tolist(), ['a@1', 'b@1'])
            self.assertEqual(cache['image_sha256'].tolist(), ['a', 'b'])
            self.assertEqual(float(cache['logit_scale']), 12.)
        self.assertEqual(set(embeddings.reusable_vectors([path], {'new@1':'b'}, 'model-a')), {'new@1'})
