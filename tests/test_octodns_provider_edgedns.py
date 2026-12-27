#
#
#

from json import loads
from os.path import dirname, join
from unittest import TestCase, skipIf
from unittest.mock import patch

from requests import ConnectionError, HTTPError
from requests_mock import ANY
from requests_mock import mock as requests_mock

from octodns.provider import ProviderException, SupportsException
from octodns.provider.base import BaseProvider
from octodns.provider.plan import Plan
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

    def _provider(self, **kwargs):
        return AkamaiProvider(
            'test', 'secret', 'akam.com', 'atok', 'ctok', **kwargs
        )


# octoDNS core's DNSSEC support, unreleased at the time of writing
CORE_SUPPORTS_DNSSEC = hasattr(BaseProvider, '_dnssec_state')

BASE_URL = 'https://akam.com/config-dns/v2'
ZONE_URL = f'{BASE_URL}/zones/unit.tests'
STATUS_URL = f'{BASE_URL}/zones/dns-sec-status'
MATCHING_URL = f'{ZONE_URL}/matching-ds-record-key-tags'

# Real ECDSA P-256 KSKs for unit.tests. and their SHA-256 DS records,
# computed with dnspython
KSK_DNSKEY = (
    '257 3 13 mVxIKmC4lgNocgkaeczvaYRPyrCG/nTNbJHyWl/WfbXR7zhesk8Wbd3Lyro/'
    'W3POGqNOcfKE3+OjVgNdsi+r0Q=='
)
KSK_DS = '44357 13 2 bba9ea86427697a9114561c9e6de78d901a16a09032c1b525330cfa70f2cb806'
KSK_DS_SHA1 = '44357 13 1 0f292df73d7614e6c822d4ce51ca0739f273ab90'
KSK_DS_SHA384 = (
    '44357 13 4 bf3068d50153d4706398bd420774a4bbb9c1033cf8b26e7567f60cb3a86'
    '66fd8d91d28536667dd248bec65618ea856ee'
)
NEW_KSK_DNSKEY = (
    '257 3 13 ATmhqwCMleUE0kUk+e3XK/cF04BJMdf34PB2s5TzOY+wQZtzy4mFMH6n8klfUFoV'
    'VHvQU0JfKx9ty94lswQ1Dg=='
)
NEW_KSK_DS = '63331 13 2 afb388aa329024120027e07058956cfd08a6248179d982fddd9f562a0ee1c81d'


def _dnskey_record(rdata, owner='unit.tests.'):
    # Akamai's presentation: the full record with the key in parentheses
    flags, protocol, algorithm, key = rdata.split(' ')
    return (
        f'{owner} 7200 IN DNSKEY {flags} {protocol} {algorithm} '
        f'({key[:40]} {key[40:]})'
    )


def _ds_record(rdata, owner='unit.tests.'):
    key_tag, algorithm, digest_type, digest = rdata.split(' ')
    return (
        f'{owner} 86400 IN DS {key_tag} {algorithm} {digest_type} '
        f'({digest.upper()})'
    )


ZONE_SIGNED = {
    'activationState': 'ACTIVE',
    'contractId': 'cid',
    'comment': 'managed',
    'lastActivationDate': '2021-01-03T12:00:00Z',
    'lastModifiedBy': 'someone',
    'lastModifiedDate': '2021-01-03T12:00:00Z',
    'signAndServe': True,
    'signAndServeAlgorithm': 'ECDSA_P256_SHA256',
    'type': 'PRIMARY',
    'versionId': 'ae02357c-693d-4ac4-b33d-8352d9b7c786',
    'zone': 'unit.tests',
}

ZONE_UNSIGNED = dict(
    ZONE_SIGNED, signAndServe=False, signAndServeAlgorithm=None
)

CURRENT_RECORDS = {
    'dnskeyRecord': _dnskey_record(KSK_DNSKEY),
    'dsRecord': _ds_record(KSK_DS),
    'expectedTtl': 3600,
    'lastModifiedDate': '2021-06-02T17:42:35.456Z',
}

NEW_RECORDS = {
    'dnskeyRecord': _dnskey_record(NEW_KSK_DNSKEY),
    'dsRecord': _ds_record(NEW_KSK_DS),
    'expectedTtl': 3600,
    'lastModifiedDate': '2021-06-03T17:42:35.456Z',
}


def _status(alerts=[], zone='unit.tests', **records):
    status = {'zone': zone, 'alerts': alerts}
    status.update(records)
    return {'dnsSecStatuses': [status]}


class TestEdgeDnsProviderDnssec(TestCase):
    def _provider(self, **kwargs):
        return AkamaiProvider(
            'test',
            's',
            'akam.com',
            'atok',
            'ctok',
            'cid',
            'gid',
            strict_supports=False,
            **kwargs,
        )

    def _mock_signed(self, mock, zone=ZONE_SIGNED, status=None, matching=[]):
        mock.get(ZONE_URL, json=zone)
        if status is None:
            status = _status(currentRecords=CURRENT_RECORDS)
        mock.post(STATUS_URL, json=status)
        mock.get(MATCHING_URL, json={'matchingKeyTags': matching})

    def _history(self, mock):
        return [
            (r.method, r.path.split('/config-dns/v2/')[1])
            for r in mock.request_history
        ]

    def test_supports_dnssec(self):
        self.assertTrue(AkamaiProvider.SUPPORTS_DNSSEC)

    def test_dnssec_algorithm(self):
        self.assertEqual(
            'ECDSA_P256_SHA256', self._provider()._dnssec_algorithm
        )
        self.assertEqual(
            'RSA_SHA256',
            self._provider(dnssec_algorithm='RSA_SHA256')._dnssec_algorithm,
        )
        with self.assertRaises(ProviderException) as ctx:
            self._provider(dnssec_algorithm='ECDSAP256SHA256')
        self.assertIn(
            'unsupported dnssec_algorithm "ECDSAP256SHA256"', str(ctx.exception)
        )

    def test_client(self):
        client = self._provider()._dns_client
        with requests_mock() as mock:
            mock.put(ZONE_URL, json={'zone': 'unit.tests'})
            mock.post(STATUS_URL, json={'dnsSecStatuses': []})
            mock.get(MATCHING_URL, json={'matchingKeyTags': [1]})

            client.zone_update('unit.tests', {'signAndServe': True})
            client.zone_dnssec_status('unit.tests')
            resp = client.zone_matching_ds_key_tags('unit.tests')

            self.assertEqual({'matchingKeyTags': [1]}, resp.json())
            put, post, get = mock.request_history
        self.assertEqual({'signAndServe': True}, put.json())
        self.assertEqual({'zones': ['unit.tests']}, post.json())
        self.assertEqual('GET', get.method)

    def test_dnssec_state_missing_zone(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        with requests_mock() as mock:
            mock.get(ZONE_URL, status_code=404)
            self.assertEqual({'signing': False}, provider._dnssec_state(zone))

    def test_dnssec_state_alias(self):
        # never signing, not an error, see _process_desired_zone
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        for config in (
            dict(ZONE_UNSIGNED, type='ALIAS'),
            dict(ZONE_SIGNED, type='alias'),
        ):
            with requests_mock() as mock:
                mock.get(ZONE_URL, json=config)
                state = provider._dnssec_state(zone)
                self.assertEqual(
                    [('GET', 'zones/unit.tests')], self._history(mock)
                )
            self.assertIs(False, state['signing'])
            self.assertTrue(
                state['provider_state'].startswith('type=ALIAS, '), state
            )
            self.assertIn('keys=none', state['provider_state'])
            self.assertNotIn('parent_ds_seen', state)

    def test_dnssec_state_unsigned(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=ZONE_UNSIGNED)
            state = provider._dnssec_state(zone)
            # no DNSSEC status lookups for an unsigned zone
            self.assertEqual([('GET', 'zones/unit.tests')], self._history(mock))
        self.assertEqual(
            {
                'signing': False,
                'provider_state': 'type=PRIMARY, signAndServe=false, '
                'algorithm=none, keys=none, alerts=none',
            },
            state,
        )

        # signAndServe left out
        unset = dict(ZONE_UNSIGNED)
        del unset['signAndServe']
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=unset)
            self.assertIs(False, provider._dnssec_state(zone)['signing'])

    def test_dnssec_state_signed(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        with requests_mock() as mock:
            self._mock_signed(mock, matching=[44357])
            state = provider._dnssec_state(zone)
            history = self._history(mock)
        self.assertEqual(
            {
                'signing': True,
                'parent_ds_seen': True,
                'provider_state': 'type=PRIMARY, signAndServe=true, '
                'algorithm=ECDSA_P256_SHA256, keys=ready, alerts=none',
            },
            state,
        )
        self.assertEqual(
            [
                ('GET', 'zones/unit.tests'),
                ('POST', 'zones/dns-sec-status'),
                ('GET', 'zones/unit.tests/matching-ds-record-key-tags'),
            ],
            history,
        )

    def test_dnssec_state_parent_ds_seen(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        for alerts, expected in (
            # the parent has a DS, but for a different key
            (['WRONG_DNSKEY'], True),
            (['OLD_DNSKEY'], True),
            (['PARENT_DS_MISSING'], False),
            (['NON_AKAMAI_AUTHORITIES', 'PARENT_DS_MISSING'], False),
            ([], None),
            (['NON_AKAMAI_AUTHORITIES'], None),
        ):
            with requests_mock() as mock:
                self._mock_signed(
                    mock, status=_status(alerts, currentRecords=CURRENT_RECORDS)
                )
                state = provider._dnssec_state(zone)
            self.assertIs(expected, state['parent_ds_seen'], alerts)
            self.assertIn(
                f'alerts={",".join(alerts) or "none"}', state['provider_state']
            )

        # a missing matchingKeyTags is empty
        with requests_mock() as mock:
            self._mock_signed(mock)
            mock.get(MATCHING_URL, json={})
            self.assertIsNone(provider._dnssec_state(zone)['parent_ds_seen'])

    def test_dnssec_state_matching_errors(self):
        # matching key tags that can't be read are unknown, the alerts still
        # decide, and the plan carries on
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        for alerts, expected in (
            (['WRONG_DNSKEY'], True),
            (['OLD_DNSKEY'], True),
            (['PARENT_DS_MISSING'], False),
            ([], None),
        ):
            status = _status(alerts, currentRecords=CURRENT_RECORDS)
            # 404, quietly
            with requests_mock() as mock:
                self._mock_signed(mock, status=status)
                mock.get(MATCHING_URL, status_code=404)
                with self.assertNoLogs(provider.log, 'WARNING'):
                    state = provider._dnssec_state(zone)
            self.assertIs(expected, state['parent_ds_seen'], alerts)

            # other errors with a warning
            for status_code in (401, 403, 500):
                with requests_mock() as mock:
                    self._mock_signed(mock, status=status)
                    mock.get(MATCHING_URL, status_code=status_code)
                    with self.assertLogs(provider.log, 'WARNING') as logs:
                        state = provider._dnssec_state(zone)
                self.assertIs(expected, state['parent_ds_seen'], alerts)
                self.assertIn('unit.tests', logs.output[0])
                self.assertIn(str(status_code), logs.output[0])

        # connection errors too
        with requests_mock() as mock:
            self._mock_signed(mock)
            mock.get(MATCHING_URL, exc=ConnectionError('refused'))
            with self.assertLogs(provider.log, 'WARNING') as logs:
                self.assertIsNone(
                    provider._dnssec_state(zone)['parent_ds_seen']
                )
        self.assertIn('refused', logs.output[0])

    def test_dnssec_state_keys_pending(self):
        # Akamai has no documented pending indicator, so in_progress is never
        # reported, missing keys only show in provider_state
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        for status in (
            # no status for the zone, or only for another zone
            {'dnsSecStatuses': []},
            {},
            _status(zone='other.tests', currentRecords=CURRENT_RECORDS),
            # a status without keys
            _status(),
            _status(currentRecords={}),
            _status(currentRecords={'dnskeyRecord': None}),
        ):
            with requests_mock() as mock:
                self._mock_signed(mock, status=status)
                state = provider._dnssec_state(zone)
            self.assertNotIn('in_progress', state, status)
            self.assertIs(True, state['signing'])
            self.assertIsNone(state['parent_ds_seen'])
            self.assertIn('keys=pending', state['provider_state'])

        # dns-sec-status 404
        with requests_mock() as mock:
            self._mock_signed(mock)
            mock.post(STATUS_URL, status_code=404)
            state = provider._dnssec_state(zone)
        self.assertNotIn('in_progress', state)
        self.assertIn('keys=pending', state['provider_state'])

        # the status zone name is matched without case or trailing dot
        with requests_mock() as mock:
            self._mock_signed(
                mock,
                status=_status(
                    zone='Unit.Tests.', currentRecords=CURRENT_RECORDS
                ),
            )
            state = provider._dnssec_state(zone)
        self.assertIn('keys=ready', state['provider_state'])

    def test_dnssec_state_errors(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        with requests_mock() as mock:
            mock.get(ZONE_URL, status_code=500)
            with self.assertRaises(HTTPError):
                provider._dnssec_state(zone)

        with requests_mock() as mock:
            self._mock_signed(mock)
            mock.post(STATUS_URL, status_code=500)
            with self.assertRaises(HTTPError):
                provider._dnssec_state(zone)

    def test_dnssec_keys(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        with requests_mock() as mock:
            self._mock_signed(mock)
            keys = provider._dnssec_keys(zone)
        # the DNSKEY and Akamai's DS as rdata, the DS as Akamai presents it
        digest = KSK_DS.split(' ')[3].upper()
        self.assertEqual(
            [
                {
                    'dnskey': KSK_DNSKEY,
                    'ds': [f'44357 13 2 {digest}'],
                    'state': 'active',
                }
            ],
            keys,
        )

    def test_dnssec_keys_rotation(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        with requests_mock() as mock:
            self._mock_signed(
                mock,
                status=_status(
                    ['OLD_DNSKEY'],
                    currentRecords=CURRENT_RECORDS,
                    newRecords=NEW_RECORDS,
                ),
            )
            keys = provider._dnssec_keys(zone)
        # the new KSK may not be in the DNSKEY set yet
        self.assertEqual(
            [(KSK_DNSKEY, 'active'), (NEW_KSK_DNSKEY, 'unpublished')],
            [(k['dnskey'], k['state']) for k in keys],
        )
        self.assertEqual(
            [['44357'], ['63331']],
            [[ds.split(' ')[0] for ds in k['ds']] for k in keys],
        )
        # nothing but the contract's keys
        for key in keys:
            self.assertEqual({'dnskey', 'ds', 'state'}, set(key))

    def test_dnssec_keys_none(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        # missing zone
        with requests_mock() as mock:
            mock.get(ZONE_URL, status_code=404)
            self.assertEqual([], provider._dnssec_keys(zone))

        # unsigned and alias zones, no status lookup
        for config in (
            ZONE_UNSIGNED,
            dict(ZONE_SIGNED, type='ALIAS'),
            dict(ZONE_SIGNED, signAndServe=None),
        ):
            with requests_mock() as mock:
                mock.get(ZONE_URL, json=config)
                self.assertEqual([], provider._dnssec_keys(zone))
                self.assertEqual(
                    [('GET', 'zones/unit.tests')], self._history(mock)
                )

        # no status for the zone
        for status in (
            {'dnsSecStatuses': []},
            _status(zone='other.tests', currentRecords=CURRENT_RECORDS),
        ):
            with requests_mock() as mock:
                self._mock_signed(mock, status=status)
                self.assertEqual([], provider._dnssec_keys(zone))
        with requests_mock() as mock:
            self._mock_signed(mock)
            mock.post(STATUS_URL, status_code=404)
            self.assertEqual([], provider._dnssec_keys(zone))

        # no keys yet
        with requests_mock() as mock:
            self._mock_signed(mock, status=_status())
            self.assertEqual([], provider._dnssec_keys(zone))

    def _keys(self, provider, **records):
        zone = Zone('unit.tests.', [])
        with requests_mock() as mock:
            self._mock_signed(mock, status=_status(**records))
            return provider._dnssec_keys(zone)

    def test_dnssec_keys_unparseable(self):
        provider = self._provider()
        # the unparseable DNSKEY's key is skipped, the unparseable DS is left
        # out of its key
        with self.assertLogs(provider.log, 'WARNING') as logs:
            keys = self._keys(
                provider,
                currentRecords={
                    'dnskeyRecord': 'unit.tests. 7200 IN DNSKEY garbage',
                    'dsRecord': _ds_record(KSK_DS),
                },
                newRecords={
                    'dnskeyRecord': NEW_KSK_DNSKEY,
                    'dsRecord': 'unit.tests. 86400 IN DS 1 2',
                },
            )
        self.assertEqual(
            [{'dnskey': NEW_KSK_DNSKEY, 'state': 'unpublished'}], keys
        )
        self.assertEqual(2, len(logs.output))
        self.assertIn('DNSKEY garbage', logs.output[0])
        self.assertIn('DS 1 2', logs.output[1])

        # two DNSKEY records, or none, in one string, the key is skipped
        for value in (
            f'{_dnskey_record(KSK_DNSKEY)}\n{_dnskey_record(NEW_KSK_DNSKEY)}',
            '; only a comment',
        ):
            with self.assertLogs(provider.log, 'WARNING') as logs:
                keys = self._keys(
                    provider,
                    currentRecords={
                        'dnskeyRecord': value,
                        'dsRecord': _ds_record(KSK_DS),
                    },
                )
            self.assertEqual([], keys)
            self.assertIn('expected one DNSKEY record', logs.output[0])

        # a good DS with a bad one, ds is left out, core computes it
        with self.assertLogs(provider.log, 'WARNING'):
            keys = self._keys(
                provider,
                currentRecords={
                    'dnskeyRecord': _dnskey_record(KSK_DNSKEY),
                    'dsRecord': f'{_ds_record(KSK_DS)}\nunit.tests. IN DS 1',
                },
            )
        self.assertEqual([{'dnskey': KSK_DNSKEY, 'state': 'active'}], keys)

    def test_dnssec_keys_multiple_ds(self):
        provider = self._provider()
        keys = self._keys(
            provider,
            currentRecords={
                'dnskeyRecord': _dnskey_record(KSK_DNSKEY),
                'dsRecord': f'{_ds_record(KSK_DS_SHA1)}\n'
                f'{_ds_record(KSK_DS)}',
            },
        )
        self.assertEqual(
            [KSK_DS_SHA1.upper(), KSK_DS.upper()],
            [ds.upper() for ds in keys[0]['ds']],
        )

    def test_dnssec_rdata(self):
        provider = self._provider()
        rdata = provider._dnssec_rdata
        for value, _type, expected in (
            # single line with parentheses
            (_dnskey_record(KSK_DNSKEY), 'DNSKEY', [KSK_DNSKEY]),
            # bare rdata
            (KSK_DNSKEY, 'DNSKEY', [KSK_DNSKEY]),
            (KSK_DS, 'DS', [KSK_DS]),
            # multi-line parenthesised
            (
                'unit.tests. 7200 IN DNSKEY 257 3 8 (\n  AwEAAa\n  bcd= )',
                'DNSKEY',
                ['257 3 8 AwEAAabcd='],
            ),
            ('257 3 8 (AwEAAa bcd=)', 'DNSKEY', ['257 3 8 AwEAAabcd=']),
            # BIND comments, inside and outside the parentheses
            (
                '; the KSK\n'
                'unit.tests. 7200 IN DNSKEY 257 3 8 ( ; KSK\n'
                '  AwEAAa ; first part\n'
                '  bcd= ) ; key id = 1\n',
                'DNSKEY',
                ['257 3 8 AwEAAabcd='],
            ),
            # lower case type
            (
                'unit.tests. 86400 in ds 1 13 2 (' + 'AB' * 32 + ')',
                'DS',
                ['1 13 2 ' + 'AB' * 32],
            ),
            # two DS records
            (
                f'{_ds_record(KSK_DS_SHA1)}\n\n{_ds_record(KSK_DS)}',
                'DS',
                [
                    '44357 13 1 ' + KSK_DS_SHA1.split(' ')[3].upper(),
                    '44357 13 2 ' + KSK_DS.split(' ')[3].upper(),
                ],
            ),
            # SHA-384, and a digest type core can't check with any length
            (KSK_DS_SHA384, 'DS', [KSK_DS_SHA384]),
            ('1 13 3 abcd', 'DS', ['1 13 3 abcd']),
            (None, 'DS', []),
            ('', 'DS', []),
            ('; nothing\n\n', 'DS', []),
        ):
            self.assertEqual(expected, rdata(value, _type), value)

        for value, _type in (
            # too few fields
            ('unit.tests. 86400 IN DS 1 13 2', 'DS'),
            ('nonsense', 'DS'),
            ('unit.tests. 86400 IN DS a 13 2 abcd', 'DS'),
            # wrong digest lengths
            ('1 13 2 abcd', 'DS'),
            (KSK_DS_SHA1 + '00', 'DS'),
            (KSK_DS[:-2], 'DS'),
            (KSK_DS_SHA384[:-2], 'DS'),
            # not hex
            ('1 13 3 xyz', 'DS'),
            # a good DS followed by a bad one
            (f'{_ds_record(KSK_DS)}\nunit.tests. IN DS 1 13 2 zz', 'DS'),
            # not base64
            ('257 3 13 abc!def', 'DNSKEY'),
            # unbalanced or nested parentheses
            ('257 3 13 (abcd', 'DNSKEY'),
            ('257 3 13 abcd)', 'DNSKEY'),
            ('257 3 13 ((abcd))', 'DNSKEY'),
            ('257 3 13 (\nabcd\n', 'DNSKEY'),
        ):
            with self.assertLogs(provider.log, 'WARNING'):
                self.assertIsNone(rdata(value, _type), value)

    def test_process_desired_zone_alias(self):
        provider = self._provider()

        def desired(dnssec):
            zone = Zone('unit.tests.', [])
            # set directly, cores without DNSSEC support don't have it
            zone.dnssec = dnssec
            return zone

        # an ALIAS zone can't be signed, enabling is refused
        for _type in ('ALIAS', 'alias'):
            zone = desired({'enabled': True})
            with requests_mock() as mock:
                mock.get(ZONE_URL, json=dict(ZONE_UNSIGNED, type=_type))
                with self.assertLogs(provider.log, 'WARNING') as logs:
                    got = provider._process_desired_zone(zone)
            self.assertEqual({}, got.dnssec)
            self.assertIn(
                'DNSSEC not supported for ALIAS zone unit.tests.; '
                'ignoring dnssec config',
                logs.output[0],
            )

        strict = AkamaiProvider(
            'test', 's', 'akam.com', 'atok', 'ctok', strict_supports=True
        )
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=dict(ZONE_UNSIGNED, type='ALIAS'))
            with self.assertRaises(SupportsException):
                strict._process_desired_zone(desired({'enabled': True}))

        # missing and other zones are fine
        for kwargs in ({'status_code': 404}, {'json': ZONE_UNSIGNED}):
            zone = desired({'enabled': True})
            with requests_mock() as mock:
                mock.get(ZONE_URL, **kwargs)
                got = provider._process_desired_zone(zone)
            self.assertEqual({'enabled': True}, got.dnssec)

        # disabling, or no dnssec config, doesn't look the zone up
        for dnssec in ({'enabled': False}, {}):
            zone = desired(dnssec)
            with requests_mock() as mock:
                got = provider._process_desired_zone(zone)
                self.assertEqual([], mock.request_history)
            self.assertEqual(dnssec, got.dnssec)
        with requests_mock() as mock:
            provider._process_desired_zone(Zone('unit.tests.', []))
            self.assertEqual([], mock.request_history)

    def test_dnssec_operations_aliases(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        state = {'signing': False}
        # core's _dnssec_operations, created so this runs on cores without it
        with patch.object(
            BaseProvider, '_dnssec_operations', create=True
        ) as ops:
            # a zone with alias zones can't be signed
            ops.return_value = ['enable']
            with requests_mock() as mock:
                mock.get(ZONE_URL, json=dict(ZONE_UNSIGNED, aliasCount=2))
                with self.assertRaises(ProviderException) as ctx:
                    provider._dnssec_operations(zone, state, True)
            self.assertIn('alias zones', str(ctx.exception))
            self.assertIn('has 2', str(ctx.exception))
            ops.assert_called_once_with(zone, state, True)

            # no alias zones, or no zone yet
            for kwargs in (
                {'json': dict(ZONE_UNSIGNED, aliasCount=0)},
                {'json': ZONE_UNSIGNED},
                {'status_code': 404},
            ):
                with requests_mock() as mock:
                    mock.get(ZONE_URL, **kwargs)
                    self.assertEqual(
                        ['enable'],
                        provider._dnssec_operations(zone, state, True),
                    )

            # nothing to check when not enabling
            for operations in ([], ['stop_signing']):
                ops.return_value = operations
                with requests_mock() as mock:
                    self.assertEqual(
                        operations,
                        provider._dnssec_operations(zone, state, False),
                    )
                    self.assertEqual([], mock.request_history)

    def _plan(self, operations, exists=True, meta=True, dnssec=True):
        # Plan.dnssec_meta only has the operations when the desired zone
        # configures dnssec.enabled, a Zone argument cores without DNSSEC
        # support don't have
        kwargs = (
            {'dnssec': {'enabled': True}}
            if dnssec and CORE_SUPPORTS_DNSSEC
            else {}
        )
        zone = Zone('unit.tests.', [], **kwargs)
        plan = Plan(
            existing=zone,
            desired=zone,
            changes=[],
            exists=exists,
            meta=(
                {
                    'dnssec': {
                        'state': {'signing': False},
                        'enabled': True,
                        'operations': operations,
                    }
                }
                if meta
                else None
            ),
        )
        if not hasattr(Plan, 'dnssec_meta'):
            # TODO(dnssec): remove this stand-in once octodns core with DNSSEC
            # support is released. Released cores have no Plan.dnssec_meta and
            # never plan DNSSEC operations, this lets the apply tests cover
            # the provider's DNSSEC operations there too.
            plan.dnssec_meta = (
                {'dnssec': plan.meta['dnssec']}
                if dnssec and meta and operations
                else None
            )
        return plan

    def test_apply_enable(self):
        provider = self._provider(dnssec_algorithm='ECDSA_P384_SHA384')
        plan = self._plan(['enable'])
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=ZONE_UNSIGNED)
            mock.put(ZONE_URL, json={})
            provider._apply(plan)
            history = self._history(mock)
            put = mock.request_history[-1]
        self.assertEqual(
            [
                ('GET', 'zones/unit.tests'),
                ('GET', 'zones/unit.tests'),
                ('PUT', 'zones/unit.tests'),
            ],
            history,
        )
        # only the writable properties
        self.assertEqual(
            {
                'comment': 'managed',
                'contractId': 'cid',
                'signAndServe': True,
                'signAndServeAlgorithm': 'ECDSA_P384_SHA384',
                'type': 'PRIMARY',
                'zone': 'unit.tests',
            },
            loads(put.body),
        )
        # never skip Akamai's safety check
        self.assertEqual('', put.query)

    def test_apply_enable_new_zone(self):
        provider = self._provider()
        plan = self._plan(['enable'], exists=False)
        with requests_mock() as mock:
            mock.get(ZONE_URL, status_code=404)
            mock.post(f'{BASE_URL}/zones', status_code=201)
            mock.post(f'{BASE_URL}/changelists', status_code=201)
            mock.post(
                f'{BASE_URL}/changelists/unit.tests/submit', status_code=204
            )
            provider._apply(plan)
            history = self._history(mock)
            create = mock.request_history[1]
        # signed when created, no PUT
        self.assertEqual(
            [
                ('GET', 'zones/unit.tests'),
                ('POST', 'zones'),
                ('POST', 'changelists'),
                ('POST', 'changelists/unit.tests/submit'),
            ],
            history,
        )
        self.assertEqual(
            {
                'zone': 'unit.tests',
                'type': 'primary',
                'comment': None,
                'masters': [],
                'signAndServe': True,
                'signAndServeAlgorithm': 'ECDSA_P256_SHA256',
            },
            loads(create.body),
        )

    def test_apply_new_zone_without_dnssec(self):
        provider = self._provider()
        for plan in (
            self._plan([], exists=False),
            self._plan(None, exists=False, meta=False),
        ):
            with requests_mock() as mock:
                mock.get(ZONE_URL, status_code=404)
                mock.post(ANY, status_code=201)
                provider._apply(plan)
                create = mock.request_history[1]
            # the create body is unchanged
            self.assertEqual(
                {
                    'zone': 'unit.tests',
                    'type': 'primary',
                    'comment': None,
                    'masters': [],
                },
                loads(create.body),
            )

    def test_apply_stop_signing(self):
        provider = self._provider()
        plan = self._plan(['stop_signing'])
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=ZONE_SIGNED)
            mock.put(ZONE_URL, json={})
            with self.assertLogs(provider.log, 'WARNING') as logs:
                provider._apply(plan)
            put = mock.request_history[-1]
        self.assertEqual('PUT', put.method)
        self.assertEqual('', put.query)
        self.assertEqual(
            {
                'comment': 'managed',
                'contractId': 'cid',
                'signAndServe': False,
                'signAndServeAlgorithm': 'ECDSA_P256_SHA256',
                'type': 'PRIMARY',
                'zone': 'unit.tests',
            },
            loads(put.body),
        )
        self.assertIn('discards its keys', logs.output[0])

    def test_apply_unsupported_operation(self):
        provider = self._provider()
        plan = self._plan(['withdraw_ds'])
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=ZONE_SIGNED)
            with self.assertRaises(ProviderException) as ctx:
                provider._apply(plan)
            self.assertEqual(1, len(mock.request_history))
        self.assertIn(
            'unsupported DNSSEC operation withdraw_ds', str(ctx.exception)
        )

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not CORE_SUPPORTS_DNSSEC, 'octoDNS core without DNSSEC support')
    def test_apply_ignores_operations_without_dnssec_config(self):
        # operations in meta are only acted on when the desired zone
        # configures dnssec.enabled, which is what Plan.dnssec_meta checks
        provider = self._provider()
        plan = self._plan(['enable'], dnssec=False)
        self.assertIsNone(plan.dnssec_meta)
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=ZONE_UNSIGNED)
            provider._apply(plan)
            self.assertEqual([('GET', 'zones/unit.tests')], self._history(mock))

    def test_apply_without_dnssec(self):
        provider = self._provider()
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=ZONE_SIGNED)
            provider._apply(self._plan(None, meta=False))
            provider._apply(self._plan([]))
            self.assertEqual(
                [('GET', 'zones/unit.tests')] * 2, self._history(mock)
            )

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not CORE_SUPPORTS_DNSSEC, 'octoDNS core without DNSSEC support')
    def test_dnssec_keys_core(self):
        # passes core's validation, which computes the key tags and DS and
        # checks Akamai's DS against them
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        with requests_mock() as mock:
            self._mock_signed(
                mock,
                status=_status(
                    ['OLD_DNSKEY'],
                    currentRecords=dict(
                        CURRENT_RECORDS,
                        dsRecord=f'{_ds_record(KSK_DS_SHA1)}\n'
                        f'{_ds_record(KSK_DS)}',
                    ),
                    newRecords=NEW_RECORDS,
                ),
            )
            keys = provider.dnssec_keys(zone)
        self.assertEqual(
            [(44357, 'ksk', 'active'), (63331, 'ksk', 'unpublished')],
            [(k['key_tag'], k['role'], k['state']) for k in keys],
        )
        self.assertEqual(
            [[KSK_DS], [NEW_KSK_DS]],
            [[ds.to_rdata_text() for ds in k['ds']] for k in keys],
        )

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not CORE_SUPPORTS_DNSSEC, 'octoDNS core without DNSSEC support')
    def test_dnssec_keys_core_ds_mismatch(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        with requests_mock() as mock:
            self._mock_signed(
                mock,
                status=_status(
                    currentRecords=dict(
                        CURRENT_RECORDS, dsRecord=_ds_record(NEW_KSK_DS)
                    )
                ),
            )
            with self.assertRaises(ProviderException) as ctx:
                provider.dnssec_keys(zone)
        self.assertIn("doesn't match its dnskey", str(ctx.exception))

    def _plan_zone(self, mock, **kwargs):
        mock.get(f'{ZONE_URL}/recordsets', json={'recordsets': []})
        self._mock_signed(mock, **kwargs)

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not CORE_SUPPORTS_DNSSEC, 'octoDNS core without DNSSEC support')
    def test_plan_enable(self):
        provider = self._provider()
        desired = Zone('unit.tests.', [], dnssec={'enabled': True})
        with requests_mock() as mock:
            # the zone doesn't exist yet
            mock.get(ANY, status_code=404)
            plan = provider.plan(desired)
        self.assertFalse(plan.exists)
        self.assertEqual(['enable'], plan.meta['dnssec']['operations'])
        self.assertIs(False, plan.meta['dnssec']['state']['signing'])

        # an existing, unsigned zone
        with requests_mock() as mock:
            self._plan_zone(mock, zone=ZONE_UNSIGNED)
            plan = provider.plan(desired)
        self.assertEqual(['enable'], plan.meta['dnssec']['operations'])

        # a signed zone with nothing to do, keys ready or not
        for status in (None, _status()):
            with requests_mock() as mock:
                self._plan_zone(mock, status=status, matching=[44357])
                self.assertIsNone(provider.plan(desired))

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not CORE_SUPPORTS_DNSSEC, 'octoDNS core without DNSSEC support')
    def test_plan_enable_refused(self):
        provider = self._provider()
        desired = Zone('unit.tests.', [], dnssec={'enabled': True})
        # a zone with alias zones
        with requests_mock() as mock:
            self._plan_zone(mock, zone=dict(ZONE_UNSIGNED, aliasCount=1))
            with self.assertRaises(ProviderException) as ctx:
                provider.plan(desired)
        self.assertIn('alias zones', str(ctx.exception))

        # an ALIAS zone, nothing planned
        with requests_mock() as mock:
            self._plan_zone(mock, zone=dict(ZONE_UNSIGNED, type='ALIAS'))
            with self.assertLogs(provider.log, 'WARNING') as logs:
                self.assertIsNone(provider.plan(desired))
        self.assertIn('DNSSEC not supported for ALIAS zone', logs.output[0])

        # and disabling it is a no-op
        desired = Zone('unit.tests.', [], dnssec={'enabled': False})
        with requests_mock() as mock:
            self._plan_zone(mock, zone=dict(ZONE_SIGNED, type='ALIAS'))
            self.assertIsNone(provider.plan(desired))

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not CORE_SUPPORTS_DNSSEC, 'octoDNS core without DNSSEC support')
    def test_plan_stop_signing(self):
        provider = self._provider()
        desired = Zone('unit.tests.', [], dnssec={'enabled': False})
        # held while Akamai sees a DS at the parent, for the current key or
        # an old or wrong one
        for matching, alerts in (
            ([44357], []),
            ([], ['WRONG_DNSKEY']),
            ([], ['OLD_DNSKEY']),
        ):
            with requests_mock() as mock:
                self._plan_zone(
                    mock,
                    status=_status(alerts, currentRecords=CURRENT_RECORDS),
                    matching=matching,
                )
                with self.assertLogs(provider.log, 'WARNING') as logs:
                    self.assertIsNone(provider.plan(desired))
            self.assertIn(
                'Not stopping DNSSEC signing for unit.tests.', logs.output[0]
            )

        # planned once it's gone, or Akamai can't tell
        for alerts, expected in ((['PARENT_DS_MISSING'], False), ([], None)):
            with requests_mock() as mock:
                self._plan_zone(
                    mock, status=_status(alerts, currentRecords=CURRENT_RECORDS)
                )
                plan = provider.plan(desired)
            dnssec = plan.meta['dnssec']
            self.assertEqual(['stop_signing'], dnssec['operations'])
            self.assertIs(expected, dnssec['state']['parent_ds_seen'])

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not CORE_SUPPORTS_DNSSEC, 'octoDNS core without DNSSEC support')
    def test_dnssec_state_core(self):
        # core accepts the states as they are
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        for status in (
            _status(currentRecords=CURRENT_RECORDS),
            _status(['PARENT_DS_MISSING'], currentRecords=CURRENT_RECORDS),
            _status(),
        ):
            with requests_mock() as mock:
                self._mock_signed(mock, status=status)
                state = provider._dnssec_normalize_state(
                    zone, provider._dnssec_state(zone)
                )
            self.assertIs(True, state['signing'])
            self.assertIs(False, state['in_progress'])
            self.assertIs(True, state['can_stop_signing'])
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=dict(ZONE_SIGNED, type='ALIAS'))
            state = provider._dnssec_normalize_state(
                zone, provider._dnssec_state(zone)
            )
        self.assertIs(False, state['signing'])

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not CORE_SUPPORTS_DNSSEC, 'octoDNS core without DNSSEC support')
    def test_dnssec_operations_core(self):
        provider = self._provider()
        zone = Zone('unit.tests.', [])
        state = provider._dnssec_normalize_state(zone, {'signing': False})
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=dict(ZONE_UNSIGNED, aliasCount=1))
            with self.assertRaises(ProviderException):
                provider._dnssec_operations(zone, state, True)
            mock.get(ZONE_URL, json=ZONE_UNSIGNED)
            self.assertEqual(
                ['enable'], provider._dnssec_operations(zone, state, True)
            )

    def test_apply_enable_logs_no_ds(self):
        # core points the operator at octodns-dnssec after an enable, the
        # provider doesn't look up or log the DS itself
        provider = self._provider()
        plan = self._plan(['enable'])
        with requests_mock() as mock:
            mock.get(ZONE_URL, json=ZONE_UNSIGNED)
            mock.put(ZONE_URL, json={})
            with self.assertLogs(provider.log, 'DEBUG') as logs:
                provider._apply(plan)
            self.assertEqual(
                [
                    ('GET', 'zones/unit.tests'),
                    ('GET', 'zones/unit.tests'),
                    ('PUT', 'zones/unit.tests'),
                ],
                self._history(mock),
            )
        output = '\n'.join(logs.output)
        self.assertNotIn(' DS ', output)
        self.assertNotIn(KSK_DS, output)
