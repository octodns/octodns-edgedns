#
#
#

from os.path import dirname, join
from unittest import TestCase
from unittest.mock import patch

from requests import HTTPError
from requests_mock import ANY
from requests_mock import mock as requests_mock

from octodns.provider import SupportsException
from octodns.provider.yaml import YamlProvider
from octodns.record import Record
from octodns.zone import Zone

from octodns_edgedns import AkamaiProvider


class TestEdgeDnsProvider(TestCase):
    expected = Zone('unit.tests.', [])
    source = YamlProvider(
        'test', join(dirname(__file__), 'config'), escaped_semicolons=False
    )
    source.populate(expected)

    # Our test suite differs a bit, add our NS and remove the simple one
    expected.add_record(
        Record.new(
            expected,
            'under',
            {
                'ttl': 3600,
                'type': 'NS',
                'values': ['ns1.unit.tests.', 'ns2.unit.tests.'],
            },
        )
    )
    for record in list(expected.records):
        if record.name == 'sub' and record._type == 'NS':
            expected.remove_record(record)
            break

    def test_populate(self):
        provider = AkamaiProvider("test", "secret", "akam.com", "atok", "ctok")

        # Bad Auth
        with requests_mock() as mock:
            mock.get(ANY, status_code=401, text='{"message": "Unauthorized"}')

            with self.assertRaises(Exception) as ctx:
                zone = Zone('unit.tests.', [])
                provider.populate(zone)

            self.assertEqual(401, ctx.exception.response.status_code)

        # general error
        with requests_mock() as mock:
            mock.get(ANY, status_code=502, text='Things caught fire')

            with self.assertRaises(HTTPError) as ctx:
                zone = Zone('unit.tests.', [])
                provider.populate(zone)
            self.assertEqual(502, ctx.exception.response.status_code)

        # Non-existant zone doesn't populate anything
        with requests_mock() as mock:
            mock.get(
                ANY,
                status_code=404,
                text='{"message": "Domain `foo.bar` not found"}',
            )

            zone = Zone('unit.tests.', [])
            provider.populate(zone)
            self.assertEqual(set(), zone.records)

        # No diffs == no changes
        with requests_mock() as mock:
            with open('tests/fixtures/edgedns-records.json') as fh:
                mock.get(ANY, text=fh.read())

            zone = Zone('unit.tests.', [])
            provider.populate(zone)
            self.assertEqual(23, len(zone.records))
            changes = self.expected.changes(zone, provider)
            self.assertEqual(0, len(changes))

        # 2nd populate makes no network calls/all from cache
        again = Zone('unit.tests.', [])
        provider.populate(again)
        self.assertEqual(23, len(again.records))

        # bust the cache
        del provider._zone_records[zone.name]

    def test_apply(self):
        provider = AkamaiProvider(
            "test",
            "s",
            "akam.com",
            "atok",
            "ctok",
            "cid",
            "gid",
            strict_supports=False,
        )

        # tests create update delete through previous state config json
        with requests_mock() as mock:
            with open('tests/fixtures/edgedns-records-prev.json') as fh:
                mock.get(ANY, text=fh.read())

            plan = provider.plan(self.expected)
            mock.post(ANY, status_code=201)
            mock.put(ANY, status_code=200)
            mock.delete(ANY, status_code=204)

            changes = provider.apply(plan)
            self.assertEqual(35, changes)

        # Test against a zone that doesn't exist yet
        with requests_mock() as mock:
            with open('tests/fixtures/edgedns-records-prev-other.json') as fh:
                mock.get(ANY, status_code=404)

            plan = provider.plan(self.expected)
            mock.post(ANY, status_code=201)
            mock.put(ANY, status_code=200)
            mock.delete(ANY, status_code=204)

            changes = provider.apply(plan)
            self.assertEqual(21, changes)

        # Test against a zone that doesn't exist yet, but gid not provided
        with requests_mock() as mock:
            with open('tests/fixtures/edgedns-records-prev-other.json') as fh:
                mock.get(ANY, status_code=404)
            provider = AkamaiProvider(
                "test",
                "s",
                "akam.com",
                "atok",
                "ctok",
                "cid",
                strict_supports=False,
            )
            plan = provider.plan(self.expected)
            mock.post(ANY, status_code=201)
            mock.put(ANY, status_code=200)
            mock.delete(ANY, status_code=204)

            changes = provider.apply(plan)
            self.assertEqual(21, changes)

        # Test against a zone that doesn't exist, but cid not provided

        with requests_mock() as mock:
            mock.get(ANY, status_code=404)

            provider = AkamaiProvider(
                "test", "s", "akam.com", "atok", "ctok", strict_supports=False
            )
            plan = provider.plan(self.expected)
            mock.post(ANY, status_code=201)
            mock.put(ANY, status_code=200)
            mock.delete(ANY, status_code=204)

            try:
                changes = provider.apply(plan)
            except NameError as e:
                expected = "contractId not specified to create zone"
                self.assertEqual(str(e), expected)

    def test_zone_changelist_submit_with_comment(self):
        comment = "Managed by OctoDNS."
        provider = AkamaiProvider(
            "test",
            "s",
            "akam.com",
            "atok",
            "ctok",
            "cid",
            "gid",
            comment,
            strict_supports=False,
        )

        with patch.object(provider._dns_client, '_request') as mock_request:
            provider._dns_client.zone_changelist_submit("foo.bar.test.com")

            mock_request.assert_called_once_with(
                'POST',
                'changelists/foo.bar.test.com/submit',
                data={},
                params={"comment": comment},
            )

    def test_apply_method_calls_zone_changelist_submit(self):
        comment = "Managed by OctoDNS."
        provider = AkamaiProvider(
            "test",
            "s",
            "akam.com",
            "atok",
            "ctok",
            "cid",
            "gid",
            comment,
            strict_supports=False,
        )

        with requests_mock() as mock:
            mock.get(ANY, status_code=404)
            mock.post(ANY, status_code=201)
            mock.put(ANY, status_code=200)
            mock.delete(ANY, status_code=204)

            with patch.object(
                provider._dns_client, 'zone_changelist_submit'
            ) as mock_zone_submit:
                plan = provider.plan(self.expected)
                provider._apply(plan)
                mock_zone_submit.assert_called_once()

    def test_process_desired_zone_empty_txt_values(self):
        provider = self._provider(strict_supports=False)
        original = Zone('unit.tests.', [])
        for name, values in (
            ('only', ['']),
            ('mixed', ['', 'foo', '""quoted""']),
            ('normal', ['foo']),
        ):
            original.add_record(
                Record.new(
                    original, name, {'ttl': 60, 'type': 'TXT', 'values': values}
                )
            )

        with self.assertLogs(provider.log, level='WARNING') as logs:
            got = provider._process_desired_zone(original.copy())
        self.assertEqual(
            {'mixed': ['"quoted"', 'foo'], 'normal': ['foo']},
            {r.name: r.values for r in got.records},
        )
        output = '\n'.join(logs.output)
        self.assertIn(
            'empty TXT values not supported for only.unit.tests.; '
            'omitting record',
            output,
        )
        self.assertIn(
            'empty TXT values not supported for mixed.unit.tests.; '
            'omitting them',
            output,
        )
        # the source's records weren't modified
        self.assertEqual(
            ['', '"quoted"', 'foo'],
            next(r for r in original.records if r.name == 'mixed').values,
        )

        provider = self._provider(strict_supports=True)
        with self.assertRaises(SupportsException) as ctx:
            provider._process_desired_zone(original.copy())
        self.assertIn('empty TXT values not supported for', str(ctx.exception))

    def test_plan_empty_txt_values_unmanaged(self):
        # would raise if the empty values were checked
        provider = self._provider(strict_supports=True)

        def populate(zone, target=False, lenient=False):
            zone.add_record(
                Record.new(
                    zone, 'txt', {'ttl': 60, 'type': 'TXT', 'value': 'live'}
                )
            )
            return True

        def desired(octodns):
            zone = Zone('unit.tests.', [])
            zone.add_record(
                Record.new(
                    zone,
                    'txt',
                    {'ttl': 60, 'type': 'TXT', 'value': '', 'octodns': octodns},
                )
            )
            return zone

        for octodns in (
            {'ignored': True},
            {'excluded': [provider.id]},
            {'included': ['other']},
        ):
            with patch.object(provider, 'populate', side_effect=populate):
                # the live record is left alone
                self.assertIsNone(provider.plan(desired(octodns)))

        # included records are still checked
        with self.assertRaises(SupportsException):
            provider._process_desired_zone(desired({'included': [provider.id]}))

    def _provider(self, **kwargs):
        return AkamaiProvider(
            'test', 'secret', 'akam.com', 'atok', 'ctok', **kwargs
        )
