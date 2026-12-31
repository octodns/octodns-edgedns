#
#
#

from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

from helpers import UNMANAGED, with_managed_by, without_managed_by

from octodns.provider import SupportsException
from octodns.record import Record
from octodns.zone import Zone

from octodns_edgedns import AkamaiProvider

MANAGED = ({}, {'included': ['test']})
MSG = 'empty TXT values not supported'
SOME_EMPTY = ['', 'foo']
ALL_EMPTY = ['']


class TestEdgeDnsProviderUnmanaged(TestCase):
    def _provider(self, strict_supports):
        provider = AkamaiProvider(
            'test',
            'secret',
            'akam.com',
            'atok',
            'ctok',
            strict_supports=strict_supports,
        )
        client = Mock()
        # a live, differing copy of the record
        client.zone_recordset_get.return_value.json.return_value = {
            'recordsets': [
                {
                    'name': f'{name}.unit.tests',
                    'type': 'TXT',
                    'ttl': 600,
                    'rdata': ['"live"'],
                }
                for name in ('txt', 'sub')
            ]
        }
        provider._dns_client = client
        return provider

    def _desired(self, octodns, values, name='txt', sub_zones=[]):
        zone = Zone('unit.tests.', sub_zones)
        record = Record.new(
            zone,
            name,
            {'ttl': 600, 'type': 'TXT', 'values': values, 'octodns': octodns},
            lenient=True,
        )
        zone.add_record(record, lenient=True)
        # something for the target to do regardless
        zone.add_record(
            Record.new(
                zone, 'other', {'ttl': 300, 'type': 'A', 'value': '2.3.4.5'}
            )
        )
        return zone, record

    def _plan(self, provider, zone):
        with patch.object(provider.log, 'warning') as warning:
            plan = provider.plan(zone)
        return plan, [c.args for c in warning.call_args_list]

    def _changes(self, plan):
        return sorted(
            (c.__class__.__name__, c.record.name) for c in plan.changes
        )

    @with_managed_by()
    def test_unmanaged(self):
        for octodns in UNMANAGED:
            for values in (SOME_EMPTY, ALL_EMPTY):
                with self.subTest(octodns=octodns, values=values):
                    provider = self._provider(strict_supports=True)
                    zone, record = self._desired(octodns, values)
                    before = deepcopy(record.data)

                    plan, warnings = self._plan(provider, zone)

                    self.assertEqual([], warnings)
                    # sub isn't in this desired zone, so it's deleted, txt is
                    # left
                    self.assertEqual(
                        [('Create', 'other'), ('Delete', 'sub')],
                        self._changes(plan),
                    )
                    self.assertIn('txt', [r.name for r in plan.desired.records])
                    provider.apply(plan)
                    client = provider._dns_client
                    client.record_delete.assert_called_once_with(
                        'unit.tests', 'sub.unit.tests', 'TXT'
                    )
                    client.record_replace.assert_not_called()
                    client.record_create.assert_called_once()
                    self.assertEqual(
                        'other.unit.tests',
                        client.record_create.call_args.args[1],
                    )
                    self.assertEqual(before, record.data)

    @with_managed_by()
    def test_managed_some_empty(self):
        for octodns in MANAGED:
            with self.subTest(octodns=octodns):
                provider = self._provider(strict_supports=False)
                zone, record = self._desired(octodns, SOME_EMPTY)
                before = deepcopy(record.data)

                plan, warnings = self._plan(provider, zone)

                self.assertEqual(1, len(warnings))
                self.assertIn(MSG, warnings[0][1])
                self.assertEqual('omitting them', warnings[0][2])
                provider.apply(plan)
                content = provider._dns_client.record_replace.call_args.args[3]
                self.assertEqual(['"foo"'], content['rdata'])
                self.assertEqual(before, record.data)

                provider = self._provider(strict_supports=True)
                with self.assertRaises(SupportsException) as ctx:
                    provider.plan(zone)
                self.assertIn(MSG, str(ctx.exception))

    @with_managed_by()
    def test_managed_all_empty(self):
        for octodns in MANAGED:
            with self.subTest(octodns=octodns):
                provider = self._provider(strict_supports=False)
                zone, record = self._desired(octodns, ALL_EMPTY)
                before = deepcopy(record.data)

                plan, warnings = self._plan(provider, zone)

                self.assertEqual(1, len(warnings))
                self.assertIn(MSG, warnings[0][1])
                self.assertEqual('omitting record', warnings[0][2])
                self.assertIn(('Delete', 'txt'), self._changes(plan))
                self.assertEqual(before, record.data)

                provider = self._provider(strict_supports=True)
                with self.assertRaises(SupportsException) as ctx:
                    provider.plan(zone)
                self.assertIn(MSG, str(ctx.exception))

    @with_managed_by()
    def test_sub_zone_name(self):
        for strict_supports, octodns in [(True, c) for c in UNMANAGED] + [
            (False, c) for c in MANAGED
        ]:
            with self.subTest(octodns=octodns):
                provider = self._provider(strict_supports)
                zone, _ = self._desired(
                    octodns, SOME_EMPTY, name='sub', sub_zones=['sub']
                )

                plan, _ = self._plan(provider, zone)

                record = next(
                    r for r in plan.desired.records if r.name == 'sub'
                )
                self.assertEqual(['foo'], record.values)

    def test_old_core(self):
        with without_managed_by():
            for octodns in UNMANAGED:
                for values in (SOME_EMPTY, ALL_EMPTY):
                    with self.subTest(octodns=octodns, values=values):
                        zone, _ = self._desired(octodns, values)

                        provider = self._provider(strict_supports=True)
                        with self.assertRaises(SupportsException) as ctx:
                            provider.plan(zone)
                        self.assertIn(MSG, str(ctx.exception))

                        provider = self._provider(strict_supports=False)
                        plan, warnings = self._plan(provider, zone)
                        self.assertEqual(1, len(warnings))
                        self.assertIn(MSG, warnings[0][1])
                        self.assertEqual(
                            values == SOME_EMPTY,
                            'txt' in [r.name for r in plan.desired.records],
                        )
