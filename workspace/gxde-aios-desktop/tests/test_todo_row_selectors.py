"""Narrow, display-free regressions for the existing Todo row selectors."""
from dataclasses import replace
from types import SimpleNamespace
import unittest

from todo_edit_conflict.ui import UI
from todo_authority.actor import CHECKED, ENABLED, SENSITIVE, SHOWING, VISIBLE, Client, Node
from todo_search_x11 import Todo


_VISIBLE = SHOWING | VISIBLE
_ENABLED = ENABLED | SENSITIVE


def row_nodes(ident, top, *, text='Same task', done=False, revision=1, enabled=True):
    states = _VISIBLE | (_ENABLED if enabled else 0)
    row = Node('共享待办：' + text + ('，已完成' if done else '，未完成'), '',
               (10, top, 360, 40), states, f'ID={ident}; revision={revision}')
    check = Node(('标为未完成：' if done else '完成：') + text, '',
                 (20, top + 8, 24, 24), states | (CHECKED if done else 0), '')
    menu = Node('管理待办：' + text, '', (330, top + 8, 24, 24), states, '')
    return row, check, menu


def readers(nodes):
    authority = Client.__new__(Client)
    search = Todo.__new__(Todo)
    search.access = SimpleNamespace(descriptions={(node.name, node.rect): node.description
                                                  for node in nodes if node.description})
    search.view = search.ui_window = (0, 0, 500, 400)
    search.sx = search.sy = 1
    return ((authority, authority.rows), (search, search.business_rows))


class TodoRowSelectors(unittest.TestCase):
    def test_same_text_controls_follow_real_ids_and_revisions(self):
        first, first_check, first_menu = row_nodes('first-id', 100, revision=7)
        second, second_check, second_menu = row_nodes('second-id', 20, revision=43)
        nodes = [second_menu, first_check, first, second, first_menu, second_check]
        for ui, read_rows in readers(nodes):
            with self.subTest(reader=type(ui).__name__):
                self.assertIs(ui.row_control('first-id', 'checkbox', nodes=nodes), first_check)
                self.assertIs(ui.row_control('second-id', 'checkbox', nodes=nodes), second_check)
                self.assertIs(ui.row_control('first-id', 'menu', nodes=nodes), first_menu)
                self.assertIs(ui.row_control('second-id', 'menu', nodes=nodes), second_menu)
                self.assertEqual([(row['id'], row['revision']) for row in read_rows(nodes)],
                                 [('second-id', 43), ('first-id', 7)])

    def test_filtered_or_removed_id_never_falls_back_to_same_text(self):
        nodes = row_nodes('remaining-id', 20, revision=9)
        for ui, read_rows in readers(nodes):
            with self.subTest(reader=type(ui).__name__):
                self.assertIsNone(ui.row_control('absent-id', 'checkbox', nodes=nodes))
                self.assertIsNone(ui.row_control('absent-id', 'menu', nodes=nodes))
                self.assertIs(ui.row_control('remaining-id', 'checkbox', nodes=nodes), nodes[1])
                self.assertEqual([row['id'] for row in read_rows(nodes)], ['remaining-id'])

    def test_disabled_controls_keep_native_readback(self):
        nodes = row_nodes('disabled-id', 20, done=True, enabled=False)
        for ui, read_rows in readers(nodes):
            with self.subTest(reader=type(ui).__name__):
                for kind, control in (('checkbox', nodes[1]), ('menu', nodes[2])):
                    self.assertIs(ui.row_control('disabled-id', kind, nodes=nodes), control)
                    self.assertFalse(control.enabled)
                    self.assertIsNone(ui.row_control('disabled-id', kind, nodes=nodes, enabled=True))
                row, = read_rows(nodes)
                self.assertTrue(row['done'])
                self.assertTrue(row['checked'])
                self.assertEqual(row['checkboxAccessibleName'], '标为未完成：Same task')

    def test_localized_actions_preserve_the_full_task_text(self):
        nodes = (*row_nodes('open-id', 20, text='同名\nTask： spaced  text'),
                 *row_nodes('done-id', 100, text='同名\nTask： spaced  text', done=True))
        for ui, read_rows in readers(nodes):
            with self.subTest(reader=type(ui).__name__):
                self.assertEqual([(row['checkboxAccessibleName'], row['checked']) for row in read_rows(nodes)],
                                 [('完成：同名\nTask： spaced  text', False),
                                  ('标为未完成：同名\nTask： spaced  text', True)])

    def test_wrong_checkbox_names_cannot_satisfy_the_row(self):
        row, check, menu = row_nodes('original-id', 20)
        for name in ('切换完成状态：original-id', '完成：Same', '标为未完成：Same task',
                     'Mark as complete: Same task'):
            nodes = (row, replace(check, name=name), menu)
            for ui, read_rows in readers(nodes):
                with self.subTest(reader=type(ui).__name__, name=name):
                    with self.assertRaises(AssertionError):
                        read_rows(nodes)
                    with self.assertRaises(AssertionError):
                        ui.row_control('original-id', 'checkbox', nodes=nodes)

    def test_native_checked_bit_is_not_inferred_from_the_label(self):
        row, check, menu = row_nodes('done-id', 20, done=True)
        nodes = (row, replace(check, states=check.states & ~CHECKED), menu)
        for ui, read_rows in readers(nodes):
            with self.subTest(reader=type(ui).__name__):
                observed, = read_rows(nodes)
                self.assertTrue(observed['done'])
                self.assertFalse(observed['checked'])
        with self.assertRaisesRegex(AssertionError, 'physical checkbox disagree'):
            UI.__new__(UI).rows(nodes)

    def test_missing_or_malformed_description_cannot_supply_identity(self):
        row, check, menu = row_nodes('original-id', 20)
        for description in ('', 'ID=original-id', 'ID=original-id; revision=not-a-version'):
            nodes = (replace(row, description=description), check, menu)
            for ui, read_rows in readers(nodes):
                with self.subTest(reader=type(ui).__name__, description=description):
                    with self.assertRaises(AssertionError):
                        read_rows(nodes)
                    self.assertIsNone(ui.row_control('original-id', 'checkbox', nodes=nodes))

    def test_neighbor_checkbox_cannot_replace_a_missing_child(self):
        row, _, menu = row_nodes('missing-child-id', 20)
        nodes = (row, menu, *row_nodes('neighbor-id', 100))
        for ui, read_rows in readers(nodes):
            with self.subTest(reader=type(ui).__name__):
                with self.assertRaises(AssertionError):
                    read_rows(nodes)
                with self.assertRaises(AssertionError):
                    ui.row_control('missing-child-id', 'checkbox', nodes=nodes)

    def test_overlapping_row_geometry_is_rejected(self):
        row, check, menu = row_nodes('overlap-id', 20)
        nodes = (replace(row, rect=(10, 20, 360, 80)), replace(check, rect=(20, 58, 24, 24)),
                 menu, *row_nodes('other-id', 50, text='Other task'))
        for ui, read_rows in readers(nodes):
            with self.subTest(reader=type(ui).__name__):
                with self.assertRaisesRegex(AssertionError, 'more than one Todo row'):
                    read_rows(nodes)
                with self.assertRaisesRegex(AssertionError, 'more than one Todo row'):
                    ui.row_control('overlap-id', 'checkbox', nodes=nodes)

    def test_duplicate_stable_ids_are_rejected(self):
        nodes = (*row_nodes('duplicate-id', 20), *row_nodes('duplicate-id', 100))
        for ui, read_rows in readers(nodes):
            with self.subTest(reader=type(ui).__name__):
                with self.assertRaises(AssertionError):
                    read_rows(nodes)
                with self.assertRaises(AssertionError):
                    ui.row_control('duplicate-id', 'checkbox', nodes=nodes)


if __name__ == '__main__':
    unittest.main()
