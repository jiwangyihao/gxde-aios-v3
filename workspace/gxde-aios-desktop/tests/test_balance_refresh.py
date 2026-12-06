"""Refresh authority tests over synthetic accessibility windows; no display or data output."""
import unittest

from balance_observation import capture_window_baseline, find_opened_window
from balance_refresh import RefreshWitness, RefreshRefused, locate_refresh, activate_refresh
from test_balance_observation import _Transport, _entry, _BUS, _ROOT, _FRAME, _DIALOG, _GROUP, _OUTSIDE, _VISIBLE

_ACTION = 'org.a11y.atspi.Action'
_PROPERTIES = 'org.freedesktop.DBus.Properties'
_TEXT = 'org.a11y.atspi.Text'
_ENABLED = (1 << 8) | (1 << 24)
_BUTTON = '/refresh-button'


class _Actions(_Transport):
    def __init__(self):
        super().__init__()
        self.actions = []
        self.action_names = {}

    def _call(self, bus, path, interface, method, *args):
        if interface == _ACTION or (interface == _PROPERTIES and args == (_ACTION, 'NActions')):
            self.calls.append((path, interface, method, args))
            names = self.action_names.get(path, ['Press'])
            if method == 'Get':
                return len(names)
            if method == 'GetName':
                return names[int(args[0])]
            if method == 'DoAction':
                self.actions.append(path)
                return True
        value = super()._call(bus, path, interface, method, *args)
        if method == 'GetInterfaces' and self.entries[path]['role'] == 'push button':
            return [*value, _ACTION]
        return value


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.access = _Actions()
        entries = self.access.entries
        entries[_FRAME]['children'].remove(_DIALOG)
        entries[_ROOT]['children'].append(_DIALOG)
        entries[_DIALOG].update(parent=_ROOT, role='frame', states=0)
        before = capture_window_baseline(self.access, 17)
        entries[_DIALOG]['states'] = _VISIBLE
        self.window = find_opened_window(self.access, 17, before)
        entries[_GROUP]['children'].append(_BUTTON)
        entries[_BUTTON] = _entry(_GROUP, role='push button', name='Refresh extension',
                                  rect=(120, 350, 180, 30), states=_VISIBLE | _ENABLED)
        # An overlapping main-window control has the same name and unreadable body.
        entries[_OUTSIDE].update(role='push button', name='Refresh extension',
                                 text='synthetic outside body', states=_VISIBLE | _ENABLED,
                                 rect=entries[_BUTTON]['rect'])

    def assert_no_body_read(self):
        self.assertFalse(any(method == 'GetText' for _, _, method, _ in self.access.calls))
        self.assertNotIn(_OUTSIDE, self.access.content_reads)
        self.assertNotIn(_FRAME, self.access.content_reads)

    def test_valid_refresh_invokes_only_the_bound_button_without_body_reads(self):
        with RefreshWitness(self.access, 17, self.window) as witness:
            target = locate_refresh(witness)
            self.assertIsNotNone(target)
            activate_refresh(witness, target)
            witness.require_clean(1)
        self.assertEqual(self.access.actions, [_BUTTON])
        self.assertEqual(self.access.content_reads, {_BUTTON})
        self.assert_no_body_read()

    def test_guard_refuses_and_counts_outside_get_text_before_dispatch(self):
        with RefreshWitness(self.access, 17, self.window) as witness:
            witness.scan()
            with self.assertRaises(RefreshRefused):
                self.access._call(_BUS, _OUTSIDE, _TEXT, 'GetText', 0, 100)
            self.assertEqual(witness.text_gets, 1)
            self.assertEqual(witness.outside_text_gets, 1)
        self.assert_no_body_read()
        self.assertFalse(self.access.actions)

    def test_guard_refuses_outside_name_without_reading_it(self):
        with RefreshWitness(self.access, 17, self.window) as witness:
            witness.scan()
            with self.assertRaises(RefreshRefused):
                self.access._call(_BUS, _OUTSIDE, _PROPERTIES, 'Get', 'org.a11y.atspi.Accessible', 'Name')
            self.assertEqual(witness.outside_names, 1)
        self.assert_no_body_read()
        self.assertFalse(self.access.actions)

    def test_duplicate_panel_buttons_refuse_without_click_or_outside_read(self):
        self.access.entries[_GROUP]['children'].append('/duplicate')
        self.access.entries['/duplicate'] = _entry(_GROUP, role='push button', name='Refresh extension',
                                                  rect=(120, 380, 180, 30), states=_VISIBLE | _ENABLED)
        with RefreshWitness(self.access, 17, self.window) as witness:
            with self.assertRaises(RefreshRefused) as caught:
                locate_refresh(witness)
            self.assertEqual(caught.exception.reason, 'ambiguous')
            witness.require_clean(0)
        self.assertFalse(self.access.actions)
        self.assert_no_body_read()

    def test_unavailable_button_never_dispatches(self):
        self.access.entries[_BUTTON]['states'] = _VISIBLE
        with RefreshWitness(self.access, 17, self.window) as witness:
            self.assertIsNone(locate_refresh(witness))
            witness.require_clean(0)
        self.assertFalse(self.access.actions)
        self.assert_no_body_read()

    def test_window_or_button_change_between_location_and_action_refuses(self):
        for change in ('hidden', 'reparented', 'replaced', 'moved', 'disabled', 'action-changed'):
            with self.subTest(change=change):
                self.setUp()
                with RefreshWitness(self.access, 17, self.window) as witness:
                    target = locate_refresh(witness)
                    if change == 'hidden':
                        self.access.entries[_DIALOG]['states'] = 0
                    elif change == 'reparented':
                        self.access.entries[_GROUP]['children'].remove(_BUTTON)
                        self.access.entries[_FRAME]['children'].append(_BUTTON)
                        self.access.entries[_BUTTON]['parent'] = _FRAME
                    elif change == 'replaced':
                        self.access.entries[_GROUP]['children'].remove(_BUTTON)
                        self.access.entries[_GROUP]['children'].append('/replacement')
                        self.access.entries['/replacement'] = self.access.entries.pop(_BUTTON)
                    elif change == 'moved':
                        self.access.entries[_BUTTON]['rect'] = (121, 350, 180, 30)
                    elif change == 'disabled':
                        self.access.entries[_BUTTON]['states'] = _VISIBLE
                    else:
                        self.access.action_names[_BUTTON] = ['SetFocus']
                    with self.assertRaises(RefreshRefused):
                        activate_refresh(witness, target)
                    witness.require_clean(0)
                self.assertFalse(self.access.actions)
                self.assert_no_body_read()


if __name__ == '__main__':
    unittest.main()
