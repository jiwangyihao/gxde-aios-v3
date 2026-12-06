"""Deterministic in-memory privacy tests; no display, D-Bus, HTTP, or artifacts."""
import io
import json
from types import SimpleNamespace
import unittest

from balance_observation import (
    DECISION_KEYS, SAFE_PHASES, ObservationError, PrivacyGuard,
    collect_sample, make_decision, validate_decision, write_decision, capture_window_baseline, find_opened_window,
)


_NEEDLES = ['fixture-value-one', 'fixture-value-two', 'fixture-value-three', 'fixture-value-four']
_LAUNCH = ('http://fixture.invalid/open?first=fixture-query-value&second=fixture%2Fdecoded'
           '#entry=fixture-fragment-value')
_AREA = (0, 0, 900, 700)
_VISIBLE = (1 << 25) | (1 << 30)
_BUS = ':fixture'
_ROOT, _FRAME, _DIALOG, _GROUP, _LEAF, _CAPTION = (
    '/root', '/frame', '/dialog', '/group', '/leaf', '/caption',
)
_OUTSIDE, _FAR, _HIDDEN = '/outside', '/far', '/hidden'


def _entry(parent, children=(), *, role='label', name='', text=None,
           rect=(120, 140, 80, 20), states=_VISIBLE):
    return {'parent': parent, 'children': list(children), 'role': role,
            'name': name, 'text': text, 'rect': rect, 'states': states}


class _TransportError(RuntimeError):
    def __init__(self):
        super().__init__('private transport unavailable')


class _Transport:
    """Only the existing _root/_call protocol, with deterministic race hooks."""
    dbus = SimpleNamespace(DBusException=_TransportError, UInt32=int, Int32=int)

    def __init__(self):
        self.entries = {
            _ROOT: _entry(None, [_FRAME], role='application', rect=(0, 0, 900, 700)),
            _FRAME: _entry(_ROOT, [_DIALOG, _OUTSIDE, _FAR, _HIDDEN],
                           role='frame', rect=(0, 0, 900, 700)),
            _DIALOG: _entry(_FRAME, [_GROUP], role='dialog', name='Balance',
                            rect=(100, 100, 300, 300)),
            _GROUP: _entry(_DIALOG, [_LEAF, _CAPTION], role='panel', rect=(110, 120, 240, 200)),
            _LEAF: _entry(_GROUP, name='Total', text='42.00 CNY'),
            _CAPTION: _entry(_GROUP, name='Endpoint', text='source（https://fixture.invalid/balance）',
                             rect=(120, 180, 200, 20)),
            _OUTSIDE: _entry(_FRAME, name='Other pane', text='outside panel'),
            _FAR: _entry(_FRAME, name='Other area', text='off rectangle', rect=(600, 500, 100, 20)),
            _HIDDEN: _entry(_FRAME, name='Hidden', text='not rendered', states=0),
        }
        self.content_reads = set()
        self.calls = []
        self.root_calls = 0
        self.root_available = True
        self.before_call = None
        self.before_root = None
        self.text_override = None

    def __repr__(self):
        return '<private test transport>'

    def _root(self, pid):
        self.root_calls += 1
        if self.before_root is not None:
            self.before_root(self)
        return (_BUS, _ROOT) if self.root_available else None

    def _call(self, bus, path, interface, method, *args):
        self.calls.append((path, interface, method, args))
        if self.before_call is not None:
            self.before_call(self, path, method, args)
        if bus != _BUS or path not in self.entries:
            raise _TransportError()
        entry = self.entries[path]
        if method == 'GetChildren':
            return [(bus, child) for child in entry['children']]
        if method == 'GetRoleName':
            return entry['role']
        if method == 'GetInterfaces':
            return ['org.a11y.atspi.Accessible', 'org.a11y.atspi.Component',
                    *(['org.a11y.atspi.Text'] if entry['text'] is not None else [])]
        if method == 'GetState':
            return [entry['states'], 0]
        if method == 'GetExtents':
            return entry['rect']
        if method == 'Get' and args[-1] == 'Parent':
            return bus, entry['parent']
        if method == 'Get' and args[-1] == 'Name':
            self.content_reads.add(path)
            return entry['name']
        if method == 'Get' and args[-1] == 'CharacterCount':
            self.content_reads.add(path)
            return len(entry['text'])
        if method == 'GetText':
            self.content_reads.add(path)
            if self.text_override is not None:
                return self.text_override
            return entry['text'][int(args[0]):int(args[1])]
        raise _TransportError()


def _clean_record():
    return make_decision('render-nonzero', value_gate_rejected=False,
                         shape_gate_rejected=False, all_nodes_in_dialog=True, panel_ok=True)


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.guard = PrivacyGuard(list(_NEEDLES), _LAUNCH)

    def test_all_original_denylist_and_launch_values_remain_rejections(self):
        values = [*_NEEDLES, _LAUNCH, 'fixture-query-value', 'fixture/decoded',
                  'entry=fixture-fragment-value', 'fixture-fragment-value']
        for value in values:
            self.assertTrue(self.guard.check('prefix ' + value + ' suffix') == (True, None))
        self.assertTrue(self.guard.check(_NEEDLES[0].upper()) == (False, False))

    def test_auth_key_predicates_are_unchanged(self):
        for key in ('authorization', 'cookie', 'credentialRef', 'apiKey', 'launchUrl', 'token'):
            self.assertTrue(self.guard.check({key.upper(): 'fixture-public'}) == (False, True))
        self.assertTrue(self.guard.check('"TOKEN" \t : "fixture-public"') == (False, True))
        # Escaped quotes inside a JSON string are not a new auth-key rule.
        self.assertTrue(self.guard.check({'text': '"token": "literal"'}) == (False, False))

    def test_bearer_shape_and_value_first_short_circuit(self):
        for value in ('Bearer fixture-public', 'bearer\tfixture-public', 'prefix BEARER fixture-public'):
            self.assertTrue(self.guard.check(value) == (False, True))
        for value in ('Bearer', 'bearership fixture-public', 'unrelated public text'):
            self.assertTrue(self.guard.check(value) == (False, False))
        self.assertTrue(self.guard.check('Bearer ' + _NEEDLES[0]) == (True, None))
        self.assertTrue(self.guard.check({'token': _NEEDLES[1]}) == (True, None))

    def test_only_strict_panel_success_can_authorize_clean_render(self):
        for phase in ('render-nonzero', 'render-zero', 'render-refused', 'render-unsupported', 'render-missing'):
            record = make_decision(phase, value_gate_rejected=False,
                                   shape_gate_rejected=False, all_nodes_in_dialog=True, panel_ok=True)
            self.assertTrue(record['allowed'] is True)
            self.assertTrue(type(record) is dict and tuple(record) == DECISION_KEYS)
            self.assertTrue(all(value is None or type(value) is bool
                                for key, value in record.items() if key != 'phase'))
        for result in (False, None):
            record = make_decision('render-nonzero', value_gate_rejected=False,
                                   shape_gate_rejected=False, all_nodes_in_dialog=True, panel_ok=result)
            self.assertTrue(record['allowed'] is False)
        for result in (0, 1, 'true', [], {}):
            with self.assertRaises(ObservationError):
                make_decision('render-nonzero', panel_ok=result)

    def test_unknown_gate_or_scope_always_denies(self):
        cases = ((None, None, True), (False, None, True), (False, False, None), (False, False, False))
        for value, shape, membership in cases:
            record = make_decision('render-nonzero', value_gate_rejected=value,
                                   shape_gate_rejected=shape, all_nodes_in_dialog=membership, panel_ok=True)
            self.assertTrue(record['allowed'] is False)
            self.assertTrue(record['all_nodes_in_dialog'] is membership)
            self.assertTrue(record['value_gate_rejected'] is value)
            self.assertTrue(record['shape_gate_rejected'] is shape)

    def test_diagnostic_and_negative_records_never_authorize(self):
        for phase in SAFE_PHASES:
            if phase.startswith('render-'):
                continue
            record = make_decision(phase, value_gate_rejected=False,
                                   shape_gate_rejected=False, all_nodes_in_dialog=True, panel_ok=True)
            self.assertTrue(record['allowed'] is False)

    def test_writer_serializes_only_positive_typed_records(self):
        record = _clean_record()
        stream = io.StringIO()
        write_decision(stream, record)
        encoded = stream.getvalue()
        self.assertTrue(encoded.endswith('\n') and encoded.count('\n') == 1)
        decoded = json.loads(encoded)
        self.assertTrue(decoded == record)
        self.assertTrue(validate_decision(record) is not record)

    def test_output_schema_injection_fails_before_first_byte(self):
        records = []
        for key in ('nodes', 'text', 'matches', 'credential', _NEEDLES[0]):
            record = _clean_record()
            record[key] = _NEEDLES[1]
            records.append(record)
        for key in DECISION_KEYS:
            record = _clean_record()
            del record[key]
            records.append(record)
        for key in DECISION_KEYS[1:5]:
            for value in (0, 1, 'false', [], {}, _NEEDLES[0]):
                record = _clean_record()
                record[key] = value
                records.append(record)
        for value in (None, 1, 'true', _NEEDLES[0]):
            record = _clean_record()
            record['allowed'] = value
            records.append(record)
        for value in (None, 1, 'render-nonzero\n' + _NEEDLES[0]):
            record = _clean_record()
            record['phase'] = value
            records.append(record)
        records.extend(([], None, _NEEDLES[0]))
        for record in records:
            stream = io.StringIO()
            with self.assertRaises(ObservationError) as caught:
                write_decision(stream, record)
            self.assertTrue(stream.getvalue() == '')
            self.assertTrue(str(caught.exception) == 'output-boundary')

    def test_schema_subclasses_and_private_objects_are_not_formatted(self):
        class UnsafeDisplay:
            def __repr__(self):
                raise AssertionError('unsafe representation attempted')

        class DerivedDict(dict):
            pass

        class DerivedString(str):
            pass

        records = [DerivedDict(_clean_record())]
        for key, value in (('phase', DerivedString('render-nonzero')),
                           ('all_nodes_in_dialog', UnsafeDisplay())):
            record = _clean_record()
            record[key] = value
            records.append(record)
        for record in records:
            stream = io.StringIO()
            with self.assertRaises(ObservationError):
                write_decision(stream, record)
            self.assertTrue(stream.getvalue() == '')

    def test_forged_allow_and_impossible_gate_order_are_refused(self):
        records = [
            make_decision('render-nonzero', value_gate_rejected=True, all_nodes_in_dialog=True,
                          rejecting_nodes_in_dialog=True),
            make_decision('render-nonzero', value_gate_rejected=False, shape_gate_rejected=True,
                          all_nodes_in_dialog=True, rejecting_nodes_in_dialog=True),
            make_decision('render-nonzero'),
            make_decision('diagnose-dialog-only', value_gate_rejected=False,
                          shape_gate_rejected=False, all_nodes_in_dialog=True),
        ]
        for record in records:
            record['allowed'] = True
            with self.assertRaises(ObservationError):
                validate_decision(record)
        for value in (None, True):
            with self.assertRaises(ObservationError):
                make_decision('negative-unknown', value_gate_rejected=value, shape_gate_rejected=False)
        with self.assertRaises(ObservationError):
            make_decision('negative-unknown', value_gate_rejected=False, shape_gate_rejected=False,
                          rejecting_nodes_in_dialog=False)

    def test_output_errors_have_fixed_payload(self):
        class BrokenStream:
            def write(self, value):
                raise OSError('private sink unavailable')

        with self.assertRaises(ObservationError) as caught:
            write_decision(BrokenStream(), _clean_record())
        self.assertTrue(str(caught.exception) == 'output-boundary')
        self.assertTrue(caught.exception.__suppress_context__ is True)


class NativeWindowTests(unittest.TestCase):
    def setUp(self):
        self.transport = _Transport()
        self.guard = PrivacyGuard(list(_NEEDLES), _LAUNCH)
        entries = self.transport.entries
        entries[_FRAME]['children'].remove(_DIALOG)
        entries[_ROOT]['children'].append(_DIALOG)
        entries[_DIALOG].update(parent=_ROOT, role='frame', states=0)
        self.before = capture_window_baseline(self.transport, 17)
        self.assertIsNotNone(self.before)

    def open(self):
        self.transport.entries[_DIALOG]['states'] = _VISIBLE
        return find_opened_window(self.transport, 17, self.before)

    def test_native_window_never_reads_overlapping_main_window_content(self):
        self.transport.entries[_OUTSIDE]['text'] = _NEEDLES[0]
        window = self.open()
        self.assertFalse(self.transport.content_reads)
        sample = collect_sample(self.transport, 17, _AREA, native_window=window)
        record = sample.decide('render-unsupported', self.guard,
                               panel_check=lambda nodes, bounds: any(node.is_text('42.00 CNY') for node in nodes))
        self.assertTrue(record['allowed'])
        self.assertEqual(self.transport.content_reads, {_DIALOG, _GROUP, _LEAF, _CAPTION})
        self.assertEqual(str(window), '<private balance observation>')

    def test_existing_main_window_cannot_become_the_new_panel(self):
        self.assertIsNone(find_opened_window(self.transport, 17, self.before))
        self.assertFalse(self.transport.content_reads)

    def test_two_new_windows_refuse_without_reading_content(self):
        self.transport.entries[_DIALOG]['states'] = _VISIBLE
        self.transport.entries[_ROOT]['children'].append('/second-window')
        self.transport.entries['/second-window'] = _entry(_ROOT, role='frame', name=_NEEDLES[0])
        with self.assertRaises(ObservationError):
            find_opened_window(self.transport, 17, self.before)
        self.assertFalse(self.transport.content_reads)

    def test_hidden_or_reparented_native_window_cannot_be_read(self):
        for change in ('hidden', 'reparented'):
            self.setUp()
            window = self.open()
            if change == 'hidden':
                self.transport.entries[_DIALOG]['states'] = 0
            else:
                self.transport.entries[_ROOT]['children'].remove(_DIALOG)
                self.transport.entries[_FRAME]['children'].append(_DIALOG)
                self.transport.entries[_DIALOG]['parent'] = _FRAME
            sample = collect_sample(self.transport, 17, _AREA, native_window=window)
            record = sample.decide('render-unsupported', self.guard, panel_ok=True)
            self.assertFalse(record['allowed'])
            self.assertIsNone(record['all_nodes_in_dialog'])
            self.assertFalse(self.transport.content_reads)

    def test_native_reparent_after_a_hit_keeps_the_refusal(self):
        window = self.open()
        self.transport.entries[_LEAF]['text'] = _NEEDLES[0]
        def race(transport, path, method, args):
            if path == _LEAF and method == 'GetText':
                transport.entries[_ROOT]['children'].remove(_DIALOG)
                transport.entries[_FRAME]['children'].append(_DIALOG)
                transport.entries[_DIALOG]['parent'] = _FRAME
        self.transport.before_call = race
        sample = collect_sample(self.transport, 17, _AREA, native_window=window)
        record = sample.decide('render-unsupported', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'])
        self.assertIsNone(record['all_nodes_in_dialog'])
        self.assertFalse(record['allowed'])


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.transport = _Transport()
        self.guard = PrivacyGuard(list(_NEEDLES), _LAUNCH)

    def collect(self, *, mode='dialog'):
        return collect_sample(self.transport, 17, _AREA, mode=mode)

    def test_scoped_collection_never_reads_overlapping_outside_content(self):
        self.transport.entries[_OUTSIDE]['text'] = _NEEDLES[0]
        self.transport.entries[_FAR]['text'] = 'Bearer fixture-public'
        sample = self.collect()

        def panel(nodes, bounds):
            return (bounds == (100, 100, 400, 400)
                    and any(node.is_text('42.00 CNY') for node in nodes)
                    and all(node.in_dialog is True for node in nodes)
                    and any(node.caption_urls_equal(['https://fixture.invalid/balance']) for node in nodes))

        record = sample.decide('render-nonzero', self.guard, panel_check=panel)
        self.assertTrue(record['allowed'] is True)
        self.assertTrue(record['value_gate_rejected'] is False)
        self.assertTrue(record['shape_gate_rejected'] is False)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is None)
        self.assertTrue(self.transport.content_reads == {_DIALOG, _GROUP, _LEAF, _CAPTION})
        self.assertTrue(all(type(node.name) is str and type(node.text) is str
                            and type(node.states) is int for node in sample.nodes))

    def test_inside_dialog_value_hit_cannot_be_overridden_by_parent(self):
        self.transport.entries[_LEAF]['text'] = _NEEDLES[0]
        invoked = []
        record = self.collect().decide('render-nonzero', self.guard,
                                       panel_ok=True, panel_check=lambda *_: invoked.append(True))
        self.assertTrue(record['value_gate_rejected'] is True)
        self.assertTrue(record['shape_gate_rejected'] is None)
        self.assertTrue(record['all_nodes_in_dialog'] is True)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is True)
        self.assertTrue(record['allowed'] is False and not invoked)

    def test_visible_subtree_hit_outside_dialog_rectangle_is_not_dropped(self):
        self.transport.entries[_LEAF]['rect'] = (410, 140, 100, 20)
        self.transport.entries[_LEAF]['text'] = _NEEDLES[0]
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is True)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is True)
        self.assertTrue(record['allowed'] is False)

    def test_inside_dialog_auth_shape_is_refused(self):
        self.transport.entries[_LEAF]['text'] = 'Bearer fixture-public'
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is False)
        self.assertTrue(record['shape_gate_rejected'] is True)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is True)
        self.assertTrue(record['allowed'] is False)

    def test_auth_shape_attribution_handles_last_node_list_suffix(self):
        for path, mode, membership in ((_CAPTION, 'dialog', True), (_OUTSIDE, 'legacy', False)):
            self.transport = _Transport()
            self.transport.entries[path]['text'] = 'Bearer fixture-public'
            phase = 'render-nonzero' if mode == 'dialog' else 'diagnose-render-nonzero'
            record = self.collect(mode=mode).decide(phase, self.guard, panel_ok=True)
            self.assertTrue(record['value_gate_rejected'] is False)
            self.assertTrue(record['shape_gate_rejected'] is True)
            self.assertTrue(record['rejecting_nodes_in_dialog'] is membership)
            self.assertTrue(record['allowed'] is False)

    def test_mixed_auth_shape_hits_still_have_unknown_membership(self):
        self.transport.entries[_LEAF]['text'] = 'Bearer fixture-public'
        self.transport.entries[_OUTSIDE]['text'] = 'Bearer fixture-public'
        record = self.collect(mode='legacy').decide('diagnose-render-nonzero', self.guard)
        self.assertTrue(record['value_gate_rejected'] is False)
        self.assertTrue(record['shape_gate_rejected'] is True)
        self.assertTrue(record['all_nodes_in_dialog'] is False)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)

    def test_legacy_outside_hit_is_still_genuine_refusal(self):
        self.transport.entries[_OUTSIDE]['text'] = _NEEDLES[0]
        sample = self.collect(mode='legacy')
        record = sample.decide('diagnose-render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is True)
        self.assertTrue(record['shape_gate_rejected'] is None)
        self.assertTrue(record['all_nodes_in_dialog'] is False)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is False)
        self.assertTrue(record['allowed'] is False)
        self.assertTrue(self.transport.content_reads == {_DIALOG, _GROUP, _LEAF, _CAPTION, _OUTSIDE})
        with self.assertRaises(ObservationError):
            sample.decide('render-nonzero', self.guard, panel_ok=True)

    def test_legacy_clean_sample_cannot_authorize(self):
        record = self.collect(mode='legacy').decide('diagnose-render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is False)
        self.assertTrue(record['shape_gate_rejected'] is False)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)

    def test_mixed_hits_have_unknown_rejecting_membership(self):
        self.transport.entries[_LEAF]['text'] = _NEEDLES[0]
        self.transport.entries[_OUTSIDE]['text'] = _NEEDLES[1]
        record = self.collect(mode='legacy').decide('diagnose-render-nonzero', self.guard)
        self.assertTrue(record['value_gate_rejected'] is True)
        self.assertTrue(record['all_nodes_in_dialog'] is False)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)

    def test_cross_node_only_hit_remains_rejection_with_unknown_attribution(self):
        self.transport.entries[_LEAF]['text'] = 'tail-anchor'
        self.transport.entries[_CAPTION]['name'] = 'head-anchor'
        crossing = 'tail-anchor"}, {"name": "head-anchor'
        guard = PrivacyGuard([*_NEEDLES, crossing], _LAUNCH)
        record = self.collect().decide('render-nonzero', guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is True)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is None)
        self.assertTrue(record['all_nodes_in_dialog'] is True)
        self.assertTrue(record['allowed'] is False)
        # An additional identifiable hit must not conceal the crossing hit.
        self.transport.entries[_DIALOG]['name'] = _NEEDLES[0]
        record = self.collect().decide('render-nonzero', guard, panel_ok=True)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)

    def test_legacy_serialization_preserves_the_original_gate_input(self):
        self.transport.entries[_LEAF]['name'] = 'quote " and backslash \\ and 中文'
        self.transport.entries[_LEAF]['text'] = _NEEDLES[0]
        sample = self.collect(mode='legacy')
        original = self.guard.check([{'name': node.name, 'text': node.text} for node in sample.nodes])
        record = sample.decide('diagnose-render-nonzero', self.guard)
        self.assertTrue((record['value_gate_rejected'], record['shape_gate_rejected']) == original)

    def test_projection_uses_same_sample_without_authorizing_or_rereading(self):
        self.transport.entries[_OUTSIDE]['text'] = _NEEDLES[0]
        sample = self.collect(mode='legacy')
        record = sample.decide('diagnose-render-nonzero', self.guard)
        before = len(self.transport.calls)
        self.transport.entries[_LEAF]['text'] = _NEEDLES[1]
        projection = sample.dialog_projection(self.guard)
        self.assertTrue(len(self.transport.calls) == before)
        self.assertTrue(projection['phase'] == 'diagnose-dialog-only')
        self.assertTrue(projection['value_gate_rejected'] is False)
        self.assertTrue(projection['shape_gate_rejected'] is False)
        self.assertTrue(projection['all_nodes_in_dialog'] is True)
        self.assertTrue(projection['allowed'] is False)
        self.assertTrue(record['value_gate_rejected'] is True and record['allowed'] is False)

    def test_projection_does_not_remove_a_real_inside_hit(self):
        self.transport.entries[_LEAF]['text'] = _NEEDLES[0]
        self.transport.entries[_OUTSIDE]['text'] = _NEEDLES[1]
        projection = self.collect(mode='legacy').dialog_projection(self.guard)
        self.assertTrue(projection['value_gate_rejected'] is True)
        self.assertTrue(projection['rejecting_nodes_in_dialog'] is True)
        self.assertTrue(projection['allowed'] is False)

    def test_no_root_or_no_unique_dialog_is_unknown_without_content_reads(self):
        self.transport.root_available = False
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is None)
        self.assertTrue(record['all_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False and not self.transport.content_reads)
        self.transport.root_available = True
        self.transport.entries[_DIALOG]['role'] = 'panel'
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['all_nodes_in_dialog'] is None and not self.transport.content_reads)
        self.transport.entries[_DIALOG]['role'] = 'dialog'
        self.transport.entries[_OUTSIDE]['role'] = 'dialog'
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['all_nodes_in_dialog'] is None and not self.transport.content_reads)

    def test_ambiguous_or_incomplete_graph_cannot_select_content(self):
        for change in ('duplicate', 'cycle', 'parent-disagreement', 'missing-child'):
            self.transport = _Transport()
            if change == 'duplicate':
                self.transport.entries[_FRAME]['children'].append(_LEAF)
            elif change == 'cycle':
                self.transport.entries[_GROUP]['children'].append(_DIALOG)
            elif change == 'parent-disagreement':
                self.transport.entries[_LEAF]['parent'] = _FRAME
            else:
                self.transport.entries[_GROUP]['children'].append('/unavailable')
            sample = self.collect(mode='legacy')
            record = sample.decide('diagnose-render-nonzero', self.guard)
            projection = sample.dialog_projection(self.guard)
            self.assertTrue(record['value_gate_rejected'] is None)
            self.assertTrue(record['all_nodes_in_dialog'] is None)
            self.assertTrue(record['allowed'] is False and not self.transport.content_reads)
            self.assertTrue(projection['value_gate_rejected'] is None)
            self.assertTrue(projection['all_nodes_in_dialog'] is None and projection['allowed'] is False)

    def test_reparent_before_content_read_stops_without_reading_moved_node(self):
        parent_reads = 0

        def race(transport, path, method, args):
            nonlocal parent_reads
            if path == _LEAF and method == 'Get' and args[-1] == 'Parent':
                parent_reads += 1
                if parent_reads == 2:
                    transport.entries[_LEAF]['parent'] = _FRAME

        self.transport.before_call = race
        sample = self.collect()
        record = sample.decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(_LEAF not in self.transport.content_reads)
        self.assertTrue(record['all_nodes_in_dialog'] is None)
        self.assertTrue(record['value_gate_rejected'] is None)
        self.assertTrue(record['allowed'] is False)
        self.assertTrue(all(node.in_dialog is None for node in sample.nodes))

    def test_reparent_after_real_hit_keeps_refusal_and_unknown_membership(self):
        self.transport.entries[_LEAF]['text'] = _NEEDLES[0]

        def race(transport, path, method, args):
            if path == _LEAF and method == 'GetText':
                transport.entries[_LEAF]['parent'] = _FRAME

        self.transport.before_call = race
        sample = self.collect(mode='legacy')
        record = sample.decide('diagnose-render-nonzero', self.guard)
        self.assertTrue(record['value_gate_rejected'] is True)
        self.assertTrue(record['all_nodes_in_dialog'] is None)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)
        self.assertTrue(all(node.in_dialog is None for node in sample.nodes))
        projection = sample.dialog_projection(self.guard)
        self.assertTrue(projection['value_gate_rejected'] is None)
        self.assertTrue(projection['all_nodes_in_dialog'] is None and projection['allowed'] is False)

    def test_new_descendant_invalidates_scope_instead_of_silently_omitting_it(self):
        def race(transport):
            if transport.root_calls == 2:
                transport.entries[_GROUP]['children'].append('/late')
                transport.entries['/late'] = _entry(_GROUP, text=_NEEDLES[0])

        self.transport.before_root = race
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['all_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)
        self.assertTrue('/late' not in self.transport.content_reads)

    def test_partial_read_does_not_erase_already_observed_name_hit(self):
        self.transport.entries[_LEAF]['name'] = _NEEDLES[0]

        def fail(transport, path, method, args):
            if path == _LEAF and method == 'GetText':
                raise _TransportError()

        self.transport.before_call = fail
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is True)
        self.assertTrue(record['shape_gate_rejected'] is None)
        self.assertTrue(record['all_nodes_in_dialog'] is None)
        self.assertTrue(record['rejecting_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)

    def test_partial_read_without_known_hit_stays_unknown_not_false(self):
        def fail(transport, path, method, args):
            if path == _LEAF and method == 'GetText':
                raise _TransportError()

        self.transport.before_call = fail
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is None)
        self.assertTrue(record['shape_gate_rejected'] is None)
        self.assertTrue(record['all_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)

    def test_short_text_response_is_incomplete_not_a_clean_sample(self):
        self.transport.text_override = ''
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is None)
        self.assertTrue(record['all_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)

    def test_changing_character_count_is_unknown(self):
        count_reads = 0

        def race(transport, path, method, args):
            nonlocal count_reads
            if path == _LEAF and method == 'Get' and args[-1] == 'CharacterCount':
                count_reads += 1
                if count_reads == 2:
                    transport.entries[_LEAF]['text'] += ' more'

        self.transport.before_call = race
        record = self.collect().decide('render-nonzero', self.guard, panel_ok=True)
        self.assertTrue(record['value_gate_rejected'] is None)
        self.assertTrue(record['all_nodes_in_dialog'] is None)
        self.assertTrue(record['allowed'] is False)

    def test_parent_callback_must_return_actual_bool_and_cannot_export_errors(self):
        sample = self.collect()
        for value in (None, False, 1, 'true', {'allowed': True}):
            record = sample.decide('render-nonzero', self.guard, panel_check=lambda *_: value)
            self.assertTrue(record['allowed'] is False)

        def fail(*args):
            raise RuntimeError('private assertion unavailable')

        record = sample.decide('render-nonzero', self.guard, panel_check=fail)
        self.assertTrue(record['allowed'] is False)
        self.assertTrue(sample.decide('render-nonzero', self.guard, panel_ok=True)['allowed'] is True)

    def test_private_objects_have_no_content_or_remote_reference_repr(self):
        self.transport.entries[_LEAF]['text'] = _NEEDLES[0]
        sample = self.collect()
        for value in (sample, self.guard, sample.nodes, *sample.nodes):
            display = repr(value)
            self.assertTrue(all(needle not in display for needle in (*_NEEDLES, _BUS, _LAUNCH)))
        self.assertTrue(all(not hasattr(node, 'ref') and not hasattr(node, 'path')
                            and not hasattr(node, 'bus') for node in sample.nodes))


if __name__ == '__main__':
    unittest.main()
