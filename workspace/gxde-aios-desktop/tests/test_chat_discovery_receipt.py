"""Display-free contract checks for the optional per-discovery peer classification."""
import unittest

from chat_discovery_receipt import discovery_receipt


def rejection(**fields):
    return {'ready': False, 'phase': 'model-discovery', 'discovery': {
        'stage': 'no-admission-observed', 'reason': 'decoder-peer-not-original',
        'admitted': 0, 'refused': 1, **fields,
    }}


class PeerClassProjection(unittest.TestCase):
    def test_each_reported_class_is_preserved_without_raw_ownership_data(self):
        previous = discovery_receipt(rejection())
        for category in ('zero', 'current-host', 'other-nonzero'):
            with self.subTest(category=category):
                projected = discovery_receipt(rejection(reverseOwnerClass=category, reverseOwnerPid=321))
                self.assertEqual(projected, {**previous, 'reverseOwnerClass': category})

    def test_unknown_is_absent_not_zero_or_null(self):
        for value in (None, False, True, 0, 321, '0', '321', 'unknown', 'ZERO', ['zero'], {'pid': 321}):
            with self.subTest(value=value):
                self.assertNotIn('reverseOwnerClass', discovery_receipt(rejection(reverseOwnerClass=value)))
        self.assertNotIn('reverseOwnerClass', discovery_receipt(rejection()))

    def test_success_other_failures_and_unconfirmed_refusals_do_not_gain_the_field(self):
        base = rejection(reverseOwnerClass='other-nonzero')
        for ready, updates in ((True, {'stage': 'model-matched', 'reason': None}), (True, {}),
                               (None, {}), (0, {}), (False, {'reason': 'decoder-peer-unproved'}),
                               (False, {'reason': 'DISCOVERY_FAILED'}), (False, {'reason': None}),
                               (False, {'refused': 0}), (False, {'refused': None}), (False, {'refused': True})):
            with self.subTest(ready=ready, updates=updates):
                projected = discovery_receipt({'ready': ready, 'discovery': {**base['discovery'], **updates}})
                self.assertNotIn('reverseOwnerClass', projected)

    def test_never_borrows_route_metadata_or_another_handle(self):
        aggregate = {'metadata': {'refused': 1, 'lastRefusal': 'decoder-peer-not-original',
                                  'reverseOwnerClass': 'other-nonzero'}}
        prior = discovery_receipt(rejection(reverseOwnerClass='current-host'))
        self.assertEqual(prior['reverseOwnerClass'], 'current-host')
        current = {**rejection(reverseOwnerPid=0), 'reverseOwnerClass': 'zero', 'decoderConnections': aggregate}
        self.assertNotIn('reverseOwnerClass', discovery_receipt(current))
        self.assertIsNone(discovery_receipt({'ready': False, 'decoderConnections': aggregate}))


if __name__ == '__main__':
    unittest.main()
