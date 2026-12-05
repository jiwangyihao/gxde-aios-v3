"""Synthetic receipt/log/image edge cases; no GUI or product process is run."""
import copy
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
_names = ('launch_probe', 'check_first_screen')
_previous = {name: sys.modules.pop(name) for name in _names if name in sys.modules}
sys.path.insert(0, str(HERE))
try:
    from launch_probe import _read_receipt, assess_probe, capture_boundary, frame_evidence, frame_precedes_capture, frame_proof_report, identity
finally:
    sys.path.pop(0)
    for _name in _names:
        sys.modules.pop(_name, None)
    sys.modules.update(_previous)


class ProbeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.receipt = {'environment': {'renderer_request': 'default', 'child': {'QSG_INFO': '1'}},
                        'executable': {'pid': 104, 'identity_bound': True}, 'window': {'pid': 104, 'hwnd': '0x20'},
                        'capture': {'saved': True, 'file': 'window.bmp', 'background_captured_before_launch': True,
                                    'pixels': {'nonblank': True}},
                        'module_validation': {'ok': True, 'complete': True, 'errors': []}, 'probe_exit_code': 0}
        # A real tiny BMP, not a product screenshot. Content-qualified OCR is a
        # synthetic premise in these predicate tests; no OCR/GUI is executed.
        self.image = (struct.pack('<2sIHHI', b'BM', 70, 0, 0, 54)
                      + struct.pack('<IiiHHIIiiII', 40, 2, -2, 1, 32, 0, 16, 0, 0, 0, 0)
                      + b'\x00\x00\x00\xff\xff\xff\xff\xff' * 2)

    def evaluate(self, text, cutoff=None, *, image_data=None, runner_updates=None):
        if image_data is None:
            image_data = self.image
        image_hash = hashlib.sha256(image_data).hexdigest()
        size = len(text.encode('utf-8'))
        boundary = {'sha256': image_hash, 'stderr_bytes_before_png': size if cutoff is None else cutoff,
                    'stderr_bytes_after_png': size}
        runner = {'backend': {'capture_boundaries': {'window': boundary}}}
        if runner_updates:
            runner.update(runner_updates)
        with tempfile.TemporaryDirectory(prefix='frame predicate ') as temporary:
            directory = Path(temporary)
            (directory / 'stderr.log').write_bytes(text.encode('utf-8'))
            (directory / 'runner.json').write_text(json.dumps(runner), encoding='utf-8')
            (directory / 'window.bmp').write_bytes(image_data)
            evidence = frame_evidence(directory, self.receipt)
            recorded_boundary = capture_boundary(directory)
            artifact = identity(directory / 'window.bmp')
        renderer = self.receipt.get('environment', {}).get('renderer_request', 'default')
        return {**assess_probe(self.receipt, renderer), 'runnerExit': 0,
                'screen': {'status': 'passed', 'imageSha256': image_hash, 'clientPixels': [2, 2]},
                'artifacts': {'window.bmp': artifact}, 'backendConfirmation': evidence,
                'captureBoundary': recorded_boundary}

    def hook(self, **changes):
        event = {'event': 'firstFrameSwapped', 'pid': 104, 'hwnd': '0x20', 'qwindow': '0x100',
                 'graphicsApi': 'Direct3D11', **changes}
        return 'GXDE_PORTAL_FRAME ' + json.dumps(event, separators=(',', ':')) + '\n'

    def test_matching_signal_and_log_order_are_not_presentation_proof(self):
        for prefix in ('', '[gxde-witness pid=104 category=default type=info] '):
            with self.subTest(prefix=prefix):
                result = self.evaluate(prefix + self.hook())
                self.assertEqual(result['backendConfirmation']['status'], 'matched')
                self.assertTrue(frame_precedes_capture(result))
                report = frame_proof_report(result)
                self.assertTrue(report['supportedEvidenceConsistent'])
                self.assertEqual(report['status'], 'unconfirmed')
                self.assertIn('capture-qwindow-identity-unobserved', report['unobservedProof'])
                self.assertIn('present-capture-association-unproven', report['unobservedProof'])

    def test_missing_invalid_or_ambiguous_child_is_not_a_clean_environment(self):
        for child in ('absent', None, [], 'not a mapping', {'QSG_INFO': None},
                      {'QSG_RHI_BACKEND': 'software', 'qsg_rhi_backend': ''}):
            with self.subTest(child=child):
                self.receipt['environment'] = {'renderer_request': 'default'}
                if child != 'absent':
                    self.receipt['environment']['child'] = child
                result = self.evaluate(self.hook())
                self.assertFalse(result['childEnvironmentDeclarationValid'])
                self.assertIsNone(result['childOverrides'])
                self.assertIsNone(result['driverOverrides'])
                self.assertFalse(result['rendererOverridesValid'])
                report = frame_proof_report(result)
                self.assertFalse(report['supportedEvidenceConsistent'])
                self.assertIn('child-environment-missing-or-invalid', report['evidenceGaps'])
        self.receipt['environment']['child'] = {}
        result = self.evaluate(self.hook())
        self.assertTrue(result['childEnvironmentDeclarationValid'])
        self.assertEqual(result['childOverrides'], {})
        report = frame_proof_report(result)
        self.assertTrue(report['supportedEvidenceConsistent'])
        self.assertIn('child-effective-environment-unobserved', report['unobservedProof'])

    def test_missing_renderer_request_is_not_default_observation(self):
        del self.receipt['environment']['renderer_request']
        result = self.evaluate(self.hook())
        self.assertFalse(result['rendererOverridesValid'])
        report = frame_proof_report(result)
        self.assertFalse(report['supportedEvidenceConsistent'])
        self.assertIn('renderer-declaration-incompatible', report['evidenceGaps'])

    def test_missing_effective_host_environment_is_not_replaced_by_runner_summary(self):
        clean_summary = {'renderer_environment_verified': True, 'unexpected_renderer_variables': [],
                         'environment': {'LIBGL_ALWAYS_SOFTWARE': '0'},
                         'host_environment': {'LIBGL_ALWAYS_SOFTWARE': '0'},
                         'present_capture_association_verified': True, 'qwindow': '0x100'}
        for summary in (None, clean_summary):
            with self.subTest(summary=summary):
                result = self.evaluate(self.hook(), runner_updates=summary)
                self.assertTrue(result['rendererOverridesValid'])
                self.assertTrue(frame_precedes_capture(result))
                report = frame_proof_report(result)
                self.assertTrue(report['supportedEvidenceConsistent'])
                self.assertIn('wine-host-effective-environment-unobserved', report['unobservedProof'])
                self.assertIn('capture-qwindow-identity-unobserved', report['unobservedProof'])

    def test_old_or_unrelated_signal_cannot_certify_a_new_image(self):
        for qwindow in ('0x100', '0x900'):
            with self.subTest(qwindow=qwindow):
                text = self.hook(qwindow=qwindow) + 'Later unrelated content rendered before the new capture\n'
                result = self.evaluate(text, image_data=self.image[:-4] + b'\xff\x00\x00\xff')
                self.assertEqual(result['backendConfirmation']['status'], 'matched')
                self.assertEqual(result['backendConfirmation']['frames'][0]['event']['qwindow'], qwindow)
                self.assertTrue(result['windowOwnerBound'])
                self.assertTrue(frame_precedes_capture(result))
                report = frame_proof_report(result)
                self.assertTrue(report['supportedEvidenceConsistent'])
                self.assertIn('present-capture-association-unproven', report['unobservedProof'])

    def test_swap_after_capture_cannot_sign_an_earlier_valid_image(self):
        prefix = '已显示的合格图像\n'
        text = prefix + self.hook()
        for cutoff in (len(prefix.encode('utf-8')), len(text.encode('utf-8')) - 1):
            with self.subTest(cutoff=cutoff):
                result = self.evaluate(text, cutoff=cutoff)
                self.assertEqual(result['backendConfirmation']['status'], 'matched')
                self.assertFalse(frame_precedes_capture(result))
                report = frame_proof_report(result)
                self.assertFalse(report['supportedEvidenceConsistent'])
                self.assertIn('capture-log-order-unbound', report['evidenceGaps'])
        result = self.evaluate(text)
        frame = result['backendConfirmation']['frames'][0]
        self.assertEqual(frame['byte_start'], len(prefix.encode('utf-8')))
        self.assertEqual(frame['byte_end'], len(text.encode('utf-8')))
        self.assertTrue(frame_precedes_capture(result))

    def test_capture_cutoff_must_bind_this_image_and_real_log_bytes(self):
        for change in ('missing', 'other-image', 'missing-cutoff', 'past-log-end', 'boolean-cutoff',
                       'negative-cutoff', 'reversed-cutoffs', 'after-log-end'):
            with self.subTest(change=change):
                result = self.evaluate(self.hook())
                boundary = result['captureBoundary']
                if change == 'missing':
                    result['captureBoundary'] = None
                elif change == 'other-image':
                    boundary['sha256'] = '0' * 64
                elif change == 'missing-cutoff':
                    del boundary['stderr_bytes_before_png']
                elif change == 'past-log-end':
                    boundary['stderr_bytes_before_png'] += 1
                elif change == 'boolean-cutoff':
                    boundary['stderr_bytes_before_png'] = True
                elif change == 'negative-cutoff':
                    boundary['stderr_bytes_before_png'] = -1
                elif change == 'reversed-cutoffs':
                    boundary['stderr_bytes_after_png'] = boundary['stderr_bytes_before_png'] - 1
                else:
                    boundary['stderr_bytes_after_png'] += 1
                self.assertFalse(frame_precedes_capture(result))
                report = frame_proof_report(result)
                self.assertFalse(report['supportedEvidenceConsistent'])
                self.assertIn('capture-log-order-unbound', report['evidenceGaps'])

    def test_hash_and_cutoff_without_the_actual_nonempty_image_do_not_bind(self):
        for change in ('missing', 'other-image', 'empty', 'png-only'):
            with self.subTest(change=change):
                result = self.evaluate(self.hook(), image_data=b'' if change == 'empty' else None)
                if change == 'missing':
                    result['artifacts'] = {}
                elif change == 'other-image':
                    result['artifacts']['window.bmp']['sha256'] = hashlib.sha256(b'other image').hexdigest()
                elif change == 'png-only':
                    result['artifacts']['screen-window.png'] = result['artifacts'].pop('window.bmp')
                self.assertFalse(frame_precedes_capture(result))
                report = frame_proof_report(result)
                self.assertFalse(report['supportedEvidenceConsistent'])
                self.assertIn('capture-log-order-unbound', report['evidenceGaps'])

    def test_missing_wrong_pid_hwnd_event_or_api_cannot_pass_valid_pixels(self):
        cases = ('', self.hook(pid=108), self.hook(hwnd='0x21'), self.hook(event='created'),
                 self.hook(graphicsApi='Unknown'), self.hook(qwindow='0x0'), self.hook(pid=True),
                 self.hook(qwindow='0x10000000000000000'), self.hook(qwindow=256),
                 'GXDE_PORTAL_FRAME {bad json}\n', self.hook() + self.hook(), self.hook().rstrip('\n'),
                 self.hook().replace('"pid":104', '"pid":104,"pid":108'),
                 '[gxde-witness pid=108 category=default type=info] ' + self.hook(),
                 '[gxde-witness pid=104 category=default type=warning] ' + self.hook())
        for text in cases:
            with self.subTest(text=text):
                result = self.evaluate(text)
                self.assertEqual(result['backendConfirmation']['status'], 'unconfirmed')
                report = frame_proof_report(result)
                self.assertFalse(report['supportedEvidenceConsistent'])
                self.assertIn('frame-signal-unmatched', report['evidenceGaps'])

    def test_graphics_failure_rejects_even_a_matching_swap_and_valid_pixels(self):
        for failure in ('Failed to create RHI (backend 4)', 'Failed to end frame',
                        'Failed to create Direct Composition device: COM error 0x80004001: Not implemented.',
                        'DirectComposition E_NOTIMPL', 'DXGI_ERROR_DEVICE_REMOVED'):
            with self.subTest(failure=failure):
                text = self.hook() + '[gxde-witness pid=104 category=default type=warning] ' + failure + '\n'
                result = self.evaluate(text)
                self.assertTrue(result['backendConfirmation']['graphicsFailures'])
                report = frame_proof_report(result)
                self.assertFalse(report['supportedEvidenceConsistent'])
                self.assertIn('frame-signal-unmatched', report['evidenceGaps'])
        result = self.evaluate(self.hook() +
            '[gxde-witness pid=104 category=qt.tlsbackend.schannel type=warning] Failed to enumerate ciphers\n')
        self.assertEqual(result['backendConfirmation']['status'], 'matched')
        self.assertEqual(result['backendConfirmation']['graphicsFailures'], [])
        self.assertTrue(frame_proof_report(result)['supportedEvidenceConsistent'])

    def test_software_signal_is_not_default_lane_acceptance(self):
        result = self.evaluate(self.hook(graphicsApi='Software'))
        report = frame_proof_report(result)
        self.assertFalse(report['supportedEvidenceConsistent'])
        self.assertIn('renderer-lane-mismatch', report['evidenceGaps'])
        self.receipt['environment'] = {'renderer_request': 'software', 'child': {'QT_QUICK_BACKEND': 'software'}}
        result = self.evaluate(self.hook(graphicsApi='Software'))
        report = frame_proof_report(result)
        self.assertTrue(report['supportedEvidenceConsistent'])
        self.assertNotIn('renderer-lane-mismatch', report['evidenceGaps'])
        self.assertIn('wine-host-effective-environment-unobserved', report['unobservedProof'])
        result = self.evaluate(self.hook())
        report = frame_proof_report(result)
        self.assertFalse(report['supportedEvidenceConsistent'])
        self.assertIn('renderer-lane-mismatch', report['evidenceGaps'])

    def test_default_rejects_inherited_backend_even_with_a_captured_window(self):
        for variable in ('QT_QUICK_BACKEND', 'QSG_RHI_BACKEND', 'qsg_rhi_backend'):
            with self.subTest(variable=variable):
                receipt = copy.deepcopy(self.receipt)
                receipt['environment']['child'][variable] = 'software'
                result = assess_probe(receipt, 'default')
                self.assertFalse(result['rendererOverridesValid'])
                self.assertTrue(result['displayedClientCaptured'])

    def test_driver_environment_is_not_default_acceptance(self):
        for variable in ('LIBGL_ALWAYS_SOFTWARE', 'MESA_LOADER_DRIVER_OVERRIDE', 'GALLIUM_DRIVER',
                         'VK_ICD_FILENAMES', 'VK_DRIVER_FILES', 'QT_OPENGL'):
            with self.subTest(variable=variable):
                receipt = copy.deepcopy(self.receipt)
                receipt['environment']['child'][variable] = 'forced'
                result = assess_probe(receipt, 'default')
                self.assertFalse(result['rendererOverridesValid'])
                self.assertEqual(result['driverOverrides'], {variable: 'forced'})

    def test_software_is_separately_labeled_and_rhi_override_is_rejected(self):
        self.receipt['environment'] = {'renderer_request': 'software', 'child': {'QT_QUICK_BACKEND': 'software'}}
        self.assertTrue(assess_probe(self.receipt, 'software')['rendererOverridesValid'])
        self.assertFalse(assess_probe(self.receipt, 'default')['rendererOverridesValid'])
        self.receipt['environment']['child']['QSG_RHI_BACKEND'] = 'opengl'
        self.assertFalse(assess_probe(self.receipt, 'software')['rendererOverridesValid'])

    def test_window_identity_must_be_exact_and_bound_to_the_consumer(self):
        for window in ({'pid': 108, 'hwnd': '0x20'}, {'pid': 104, 'hwnd': '0x0'},
                       {'pid': 104.0, 'hwnd': '0x20'}, {'pid': 104}):
            with self.subTest(window=window):
                receipt = copy.deepcopy(self.receipt)
                receipt['window'] = window
                self.assertFalse(assess_probe(receipt, 'default')['windowOwnerBound'])
        self.receipt['executable']['identity_bound'] = False
        self.assertFalse(assess_probe(self.receipt, 'default')['windowOwnerBound'])

    def test_saved_blank_or_unqualified_client_is_not_content_evidence(self):
        for change in ('missing-pixels', 'blank', 'no-background', 'other-file', 'no-dimensions', 'zero-dimensions'):
            with self.subTest(change=change):
                receipt = copy.deepcopy(self.receipt)
                if change == 'missing-pixels':
                    del receipt['capture']['pixels']
                elif change == 'blank':
                    receipt['capture']['pixels']['nonblank'] = False
                elif change == 'no-background':
                    del receipt['capture']['background_captured_before_launch']
                elif change == 'other-file':
                    receipt['capture']['file'] = 'screen-window.png'
                result = self.evaluate(self.hook())
                result.update(assess_probe(receipt, 'default'))
                if change == 'no-dimensions':
                    del result['screen']['clientPixels']
                elif change == 'zero-dimensions':
                    result['screen']['clientPixels'] = [0, 2]
                report = frame_proof_report(result)
                self.assertFalse(report['supportedEvidenceConsistent'])
                self.assertIn('client-content-unconfirmed', report['evidenceGaps'])

    def test_incomplete_or_failed_module_snapshot_cannot_bind_owned_image(self):
        for validation in ({'ok': True}, {'ok': True, 'complete': False, 'errors': []},
                           {'ok': True, 'complete': True, 'errors': ['Qt module resolved outside release']},
                           {'ok': False, 'complete': True, 'errors': []}):
            with self.subTest(validation=validation):
                self.receipt['module_validation'] = validation
                result = self.evaluate(self.hook())
                self.assertFalse(result['modulesBound'])
                report = frame_proof_report(result)
                self.assertFalse(report['supportedEvidenceConsistent'])
                self.assertIn('stage-modules-unbound', report['evidenceGaps'])

    def test_missing_probe_receipt_cannot_prove_environment_window_or_pixels(self):
        result = assess_probe({}, 'default')
        for field in ('rendererOverridesValid', 'windowOwnerBound', 'displayedClientCaptured',
                      'nonblankClientCaptured', 'modulesBound'):
            self.assertFalse(result[field], field)

    def test_creation_attempt_is_not_reported_as_initialized_backend(self):
        result = self.evaluate('qt.scenegraph.general: Creating QRhi with backend D3D11 for window\n'
                               'Failed to create RHI backend\nQT_QUICK_BACKEND=software\n')
        self.assertEqual(result['backendConfirmation']['selections'], [
            {'file': 'stderr.log', 'line': 1, 'backend': 'D3D11', 'phase': 'creation-attempt',
             'text': 'qt.scenegraph.general: Creating QRhi with backend D3D11 for window'}])
        report = frame_proof_report(result)
        self.assertFalse(report['supportedEvidenceConsistent'])
        self.assertIn('frame-signal-unmatched', report['evidenceGaps'])

    def test_created_rhi_without_frame_witness_cannot_accept_valid_capture(self):
        result = self.evaluate('qt.scenegraph.general: Creating QRhi with backend D3D11 for window 0x100\n'
                               'qt.scenegraph.general: Created QRhi 0x200 for window 0x100\n'
                               'qt.scenegraph.general: Using QRhi with backend D3D11\n')
        report = frame_proof_report(result)
        self.assertFalse(report['supportedEvidenceConsistent'])
        self.assertIn('frame-signal-unmatched', report['evidenceGaps'])

    def test_runner_cli_rejects_each_out_of_grant_path_before_launch(self):
        with tempfile.TemporaryDirectory(prefix='probe authorization edges ') as temporary:
            root = Path(temporary)
            evidence, runtime = root / 'caller evidence', root / 'runner'
            granted, outside = evidence / 'permitted', evidence / 'not permitted'
            runtime.mkdir()
            for directory in (granted, outside):
                (directory / 'Release').mkdir(parents=True)
                (directory / 'Release/gxde-aios-desktop.exe').write_bytes(b'not executable; must never launch')
                (directory / 'boot-probe.exe').write_bytes(b'not executable; must never launch')
            marker = runtime / 'launch-reached'
            runner = runtime / 'run-gui.py'
            # Synthetic runner-owned CLI grant, independent of --evidence-root.
            # Directly importing run() would bypass it and write the marker.
            runner.write_text('import argparse\nfrom pathlib import Path\n'
                              f'GRANTED = Path({str(granted)!r})\nMARKER = Path({str(marker)!r})\n'
                              'def run(options, out, session):\n'
                              '    MARKER.write_text("launch reached")\n'
                              '    return 0\n'
                              'if __name__ == "__main__":\n'
                              '    parser = argparse.ArgumentParser()\n'
                              '    for name in ("release", "probe", "out", "intent", "renderer", "timeout", "init-timeout"):\n'
                              '        parser.add_argument("--" + name, required=True)\n'
                              '    options = parser.parse_args()\n'
                              '    for name in ("release", "probe", "out"):\n'
                              '        path = Path(getattr(options, name)).resolve(strict=True)\n'
                              '        if path == GRANTED or not path.is_relative_to(GRANTED):\n'
                              '            parser.error(name + " outside runner permitted roots")\n'
                              '    raise SystemExit(run(options, options.out, None))\n', encoding='utf-8')
            for rejected in ('release', 'probe', 'out'):
                with self.subTest(rejected=rejected):
                    release = (outside if rejected == 'release' else granted) / 'Release'
                    probe = (outside if rejected == 'probe' else granted) / 'boot-probe.exe'
                    out = (outside if rejected == 'out' else granted) / ('capture-' + rejected)
                    result = subprocess.run([sys.executable, '-B', str(HERE / 'launch_probe.py'),
                                             '--runner', str(runner), '--evidence-root', str(evidence),
                                             '--release', str(release), '--probe', str(probe),
                                             '--intent', 'portal', '--out', str(out)],
                                            capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertFalse(marker.exists(), 'Out-of-grant input reached the runner launch function')
                    self.assertIn(rejected + ' outside runner permitted roots',
                                  (out / 'adapter.stderr.log').read_text(encoding='utf-8'))
                    receipt = json.loads((out / 'result.json').read_text(encoding='utf-8'))
                    self.assertEqual(receipt['runnerExit'], 2)
                    self.assertEqual(receipt['frameAssessment']['status'], 'unconfirmed')
                    self.assertIn('runner-or-probe-failed', receipt['frameAssessment']['evidenceGaps'])

    def test_raw_probe_receipt_cannot_overwrite_renderer_declarations(self):
        cases = (
            ('{"environment":{"renderer_request":"default","child":{"QT_QUICK_BACKEND":"software"},"child":{}}}', 'child'),
            ('{"environment":{"renderer_request":"software","renderer_request":"default","child":{}}}', 'renderer_request'),
            ('{"environment":{"child":{"QT_QUICK_BACKEND":"software","QT_QUICK_BACKEND":""}}}', 'QT_QUICK_BACKEND'),
            ('{"environment":{"child":{"QT_QUICK_BACKEND":"software"}},"environment":{"child":{}}}', 'environment'),
        )
        with tempfile.TemporaryDirectory(prefix='duplicate probe receipt ') as temporary:
            path = Path(temporary) / 'receipt.json'
            for raw, key in cases:
                with self.subTest(key=key):
                    path.write_text(raw, encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'duplicate JSON field ' + key):
                        _read_receipt(path)

    def test_raw_runner_receipt_cannot_overwrite_capture_bindings(self):
        cases = (
            ('{"backend":{"capture_boundaries":{"window":{"sha256":"old","sha256":"new"}}}}', 'sha256'),
            ('{"backend":{"capture_boundaries":{"window":{"stderr_bytes_before_png":0,"stderr_bytes_before_png":128}}}}',
             'stderr_bytes_before_png'),
            ('{"backend":{"capture_boundaries":{"window":{"sha256":"old"},"window":{"sha256":"new"}}}}', 'window'),
            ('{"backend":{"capture_boundaries":{}},"backend":{}}', 'backend'),
        )
        with tempfile.TemporaryDirectory(prefix='duplicate runner receipt ') as temporary:
            directory = Path(temporary)
            for raw, key in cases:
                with self.subTest(key=key):
                    (directory / 'runner.json').write_text(raw, encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'duplicate JSON field ' + key):
                        capture_boundary(directory)


if __name__ == '__main__':
    unittest.main()
