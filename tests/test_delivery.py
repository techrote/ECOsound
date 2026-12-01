from pathlib import Path
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import numpy as np
from ecosound.audio import read_wav, write_wav
from ecosound.server import make_server
from ecosound.storage import compress_record, read_json, write_json


class DeliveryTests(unittest.TestCase):
    def test_pcm_rejects_nonfinite_out_of_range_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            for samples in (np.array([0., np.nan]), np.array([1.1]), np.array([])):
                with self.assertRaises(ValueError):
                    write_wav(Path(folder) / 'x.wav', samples, 16000)

    def test_pcm_and_compressed_json_round_trips(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            signal = np.sin(np.arange(1024) * .3) * .4
            write_wav(root / 'x.wav', signal, 16000)
            decoded, sr = read_wav(root / 'x.wav')
            self.assertEqual(sr, 16000)
            self.assertLessEqual(float(np.max(np.abs(signal - decoded))), .5 / 32767 + 1e-12)
            record = {'values': list(range(100))}
            write_json(root / 'record.json', record)
            compress_record(root / 'record.json')
            self.assertFalse((root / 'record.json').exists())
            self.assertEqual(read_json(root / 'record.json'), record)

    def test_http_status_content_and_bounded_actions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            server = make_server(root / 'archive', root / 'local', port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            try:
                with urllib.request.urlopen(base + '/api/status') as response:
                    self.assertTrue(json.load(response)['mutable'])
                with urllib.request.urlopen(base + '/') as response:
                    self.assertIn(b'ECOSOUND', response.read())
                for path, body, status in (('/api/render', b'{"id":"missing"}', 404),
                                            ('/api/campaign', b'{"evaluations":999999}', 400)):
                    request = urllib.request.Request(base + path, data=body, headers={'Content-Type': 'application/json'})
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(request)
                    self.assertEqual(error.exception.code, status)
                request = urllib.request.Request(base + '/api/campaign', data=b'{}', headers={'Origin': 'https://example.invalid'})
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request)
                self.assertEqual(error.exception.code, 403)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)
