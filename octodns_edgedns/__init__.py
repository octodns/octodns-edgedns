#
#
#
from collections import defaultdict
from logging import getLogger
from re import compile as re_compile
from urllib.parse import urljoin

from akamai.edgegrid import EdgeGridAuth
from requests import Session
from requests.exceptions import RequestException

from octodns import __VERSION__ as octodns_version
from octodns.provider import ProviderException
from octodns.provider.base import BaseProvider
from octodns.record import Record

# TODO: remove __VERSION__ with the next major version release
__version__ = __VERSION__ = '1.1.0'


class AkamaiClientNotFound(ProviderException):
    def __init__(self, resp):
        message = "404: Resource not found"
        super().__init__(message)


class AkamaiClient(object):
    '''
    Client for making calls to Akamai Fast DNS API using Python Requests

    Edge DNS Zone Management API V2, found here:
    https://developer.akamai.com/api/cloud_security/edge_dns_zone_management/v2.html

    Info on Python Requests library:
    https://2.python-requests.org/en/master/

    '''

    def __init__(
        self, client_secret, host, access_token, client_token, comment
    ):
        self.base = "https://" + host + "/config-dns/v2/"

        sess = Session()
        sess.headers.update(
            {
                'User-Agent': f'octodns/{octodns_version} octodns-edgedns/{__VERSION__}'
            }
        )
        sess.auth = EdgeGridAuth(
            client_token=client_token,
            client_secret=client_secret,
            access_token=access_token,
        )
        self._sess = sess
        self.comment = comment

    def _request(self, method, path, params=None, data=None, v1=False):
        url = urljoin(self.base, path)
        resp = self._sess.request(method, url, params=params, json=data)

        if resp.status_code == 404:
            raise AkamaiClientNotFound(resp)
        resp.raise_for_status()

        return resp

    def record_create(self, zone, name, record_type, content):
        path = f'zones/{zone}/names/{name}/types/{record_type}'
        result = self._request('POST', path, data=content)

        return result

    def record_delete(self, zone, name, record_type):
        path = f'zones/{zone}/names/{name}/types/{record_type}'
        result = self._request('DELETE', path)

        return result

    def record_replace(self, zone, name, record_type, content):
        path = f'zones/{zone}/names/{name}/types/{record_type}'
        result = self._request('PUT', path, data=content)

        return result

    def zone_get(self, zone):
        path = f'zones/{zone}'
        result = self._request('GET', path)

        return result

    def zone_create(self, contractId, params, gid=None):
        path = f'zones?contractId={contractId}'

        if gid is not None:
            path += f'&gid={gid}'

        result = self._request('POST', path, data=params)

        return result

    def zone_update(self, zone, params):
        path = f'zones/{zone}'
        result = self._request('PUT', path, data=params)

        return result

    def zone_dnssec_status(self, zone):
        path = 'zones/dns-sec-status'
        result = self._request('POST', path, data={'zones': [zone]})

        return result

    def zone_matching_ds_key_tags(self, zone):
        path = f'zones/{zone}/matching-ds-record-key-tags'
        result = self._request('GET', path)

        return result

    def zone_changelist_create(self, zone):
        path = f'changelists?zone={zone}'
        result = self._request('POST', path, data={})

        return result

    def zone_changelist_submit(self, zone):
        path = f'changelists/{zone}/submit'

        result = self._request(
            'POST', path, data={}, params={"comment": self.comment}
        )

        return result

    def zone_recordset_get(
        self,
        zone,
        page=None,
        pageSize=None,
        search=None,
        showAll="true",
        sortBy="name",
        types=None,
    ):
        params = {
            'page': page,
            'pageSize': pageSize,
            'search': search,
            'showAll': showAll,
            'sortBy': sortBy,
            'types': types,
        }

        path = f'zones/{zone}/recordsets'
        result = self._request('GET', path, params=params)

        return result


class AkamaiProvider(BaseProvider):
    '''
    Akamai Edge DNS provider

    DNSSEC signing uses Edge DNS Sign and Serve. ``dnssec_algorithm`` is the
    Sign and Serve algorithm used when octoDNS turns signing on, one of
    RSA_SHA1, RSA_SHA256, RSA_SHA512, ECDSA_P256_SHA256 (the default) or
    ECDSA_P384_SHA384.
    '''

    SUPPORTS_GEO = False
    SUPPORTS_DYNAMIC = False
    SUPPORTS_MULTIVALUE_PTR = True
    SUPPORTS_DNSSEC = True
    # The values of core's DnssecOperation members, which are str enums that
    # compare equal to these, spelled out so that applying a plan doesn't
    # depend on a core version that has them
    DNSSEC_OPERATION_ENABLE = 'enable'
    DNSSEC_OPERATION_STOP_SIGNING = 'stop_signing'

    DNSSEC_ALGORITHMS = (
        'RSA_SHA1',
        'RSA_SHA256',
        'RSA_SHA512',
        'ECDSA_P256_SHA256',
        'ECDSA_P384_SHA384',
    )

    # The digest lengths of the DS digest types core can check, in hex
    # characters
    DS_DIGEST_LENGTHS = {1: 40, 2: 64, 4: 96}
    _HEX_RE = re_compile(r'[0-9A-Fa-f]+')
    _BASE64_RE = re_compile(r'[A-Za-z0-9+/=]+')

    # The zone properties a PUT to zones/{zone} accepts, the API rejects any
    # others, e.g. the read-only ones a GET returns
    ZONE_WRITABLE_PROPERTIES = (
        'comment',
        'contractId',
        'endCustomerId',
        'masters',
        'multiProviderDnssec',
        'outboundZoneTransfer',
        'signAndServe',
        'signAndServeAlgorithm',
        'subzoneGrants',
        'target',
        'tsigKey',
        'type',
        'zone',
    )

    SUPPORTS = set(
        (
            'A',
            'AAAA',
            'CAA',
            'CNAME',
            'DS',
            'HTTPS',
            'LOC',
            'MX',
            'NAPTR',
            'NS',
            'PTR',
            'SRV',
            'SSHFP',
            'SVCB',
            'TLSA',
            'TXT',
        )
    )

    def __init__(
        self,
        id,
        client_secret,
        host,
        access_token,
        client_token,
        contract_id=None,
        gid=None,
        comment=None,
        *args,
        dnssec_algorithm='ECDSA_P256_SHA256',
        **kwargs,
    ):
        self.log = getLogger(f'AkamaiProvider[{id}]')
        self.log.debug('__init__: id=%s, ')
        super().__init__(id, *args, **kwargs)

        if dnssec_algorithm not in self.DNSSEC_ALGORITHMS:
            raise ProviderException(
                f'{id}: unsupported dnssec_algorithm "{dnssec_algorithm}", '
                f'must be one of {", ".join(self.DNSSEC_ALGORITHMS)}'
            )
        self._dnssec_algorithm = dnssec_algorithm

        self._dns_client = AkamaiClient(
            client_secret, host, access_token, client_token, comment
        )

        self._zone_records = {}
        self._contractId = contract_id
        self._gid = gid

    def zone_records(self, zone):
        """returns records for a zone, looks for it if not present, or
        returns empty [] if can't find a match
        """
        if zone.name not in self._zone_records:
            try:
                name = zone.name[:-1]
                response = self._dns_client.zone_recordset_get(name)
                self._zone_records[zone.name] = response.json()["recordsets"]

            except (AkamaiClientNotFound, KeyError):
                return []

        return self._zone_records[zone.name]

    def populate(self, zone, target=False, lenient=False):
        self.log.debug('populate: name=%s', zone.name)

        values = defaultdict(lambda: defaultdict(list))
        for record in self.zone_records(zone):
            _type = record.get('type')
            # Akamai sends down prefix.zonename., while octodns expects prefix
            _name = record.get('name').split("." + zone.name[:-1], 1)[0]
            if _name == zone.name[:-1]:
                _name = ''  # root / @

            if _type not in self.SUPPORTS:
                continue
            values[_name][_type].append(record)

        before = len(zone.records)
        for name, types in values.items():
            for _type, records in types.items():
                data_for = getattr(self, f'_data_for_{_type}')
                record = Record.new(
                    zone,
                    name,
                    data_for(_type, records[0]),
                    source=self,
                    lenient=lenient,
                )
                zone.add_record(record, lenient=lenient)

        exists = zone.name in self._zone_records
        found = len(zone.records) - before
        self.log.info('populate:   found %s records, exists=%s', found, exists)

        return exists

    def _process_desired_zone(self, desired):
        for record in desired.records:
            if record._type == 'TXT' and '' in record.values:
                # Unconfirmed whether the API accepts empty values, if it does
                # this can be removed
                msg = f'empty TXT values not supported for {record.fqdn}'
                values = [v for v in record.values if v]
                if values:
                    self.supports_warn_or_except(msg, 'omitting them')
                    record = record.copy()
                    record.values = values
                    desired.add_record(record, replace=True)
                else:
                    self.supports_warn_or_except(msg, 'omitting record')
                    desired.remove_record(record)

        desired = super()._process_desired_zone(desired)

        # desired.dnssec only exists in octoDNS cores with DNSSEC support
        dnssec = getattr(desired, 'dnssec', None) or {}
        if dnssec.get('enabled') is True:
            config = self._zone_get_or_none(desired.name[:-1])
            if config is not None and self._is_alias(config):
                # Akamai: "Alias zones are not compatible with DNSSEC."
                self.supports_warn_or_except(
                    f'DNSSEC not supported for ALIAS zone {desired.decoded_name}',
                    'ignoring dnssec config',
                )
                desired.dnssec = {}

        return desired

    def _apply(self, plan):
        desired = plan.desired
        changes = plan.changes
        self.log.debug('apply: zone=%s, chnges=%d', desired.name, len(changes))

        # Plan.dnssec_meta only exists in octoDNS cores with DNSSEC support,
        # the only ones that plan DNSSEC operations. It's None unless the
        # desired zone configures dnssec.enabled and there are operations.
        dnssec_meta = getattr(plan, 'dnssec_meta', None)
        operations = dnssec_meta['dnssec']['operations'] if dnssec_meta else []
        enabled_on_create = False

        zone_name = desired.name[:-1]
        try:
            self._dns_client.zone_get(zone_name)

        except AkamaiClientNotFound:
            self.log.info("zone not found, creating zone")
            # a new zone is signed from the start rather than turned on with
            # a second request
            enabled_on_create = self.DNSSEC_OPERATION_ENABLE in operations
            params = self._build_zone_config(
                zone_name, sign_and_serve=enabled_on_create
            )
            self._dns_client.zone_create(self._contractId, params, self._gid)
            self.log.info(
                "zone created, generating SOA and NS records (required)."
            )
            self._dns_client.zone_changelist_create(zone_name)
            self._dns_client.zone_changelist_submit(zone_name)

        for change in changes:
            class_name = change.__class__.__name__
            getattr(self, f'_apply_{class_name}')(change)

        # DNSSEC operations come after the records, a zone that doesn't
        # exist yet has been created above
        for operation in operations:
            if operation == self.DNSSEC_OPERATION_ENABLE and enabled_on_create:
                self.log.info(
                    '_apply: DNSSEC enabled for %s when it was created',
                    desired.decoded_name,
                )
                continue
            self._apply_dnssec_operation(desired, zone_name, operation)

        # Clear out the cache if any
        self._zone_records.pop(desired.name, None)

    def _apply_dnssec_operation(self, desired, zone_name, operation):
        name = desired.decoded_name
        if operation == self.DNSSEC_OPERATION_ENABLE:
            self.log.info(
                '_apply: enabling DNSSEC Sign and Serve for %s with %s',
                name,
                self._dnssec_algorithm,
            )
            sign_and_serve = True
        elif operation == self.DNSSEC_OPERATION_STOP_SIGNING:
            self.log.warning(
                '_apply: disabling DNSSEC Sign and Serve for %s, Akamai '
                'discards its keys; enabling it again generates new keys and '
                'needs a new DS at the parent. Akamai may refuse while a DS '
                'for the zone is still published at the parent',
                name,
            )
            sign_and_serve = False
        else:
            # withdraw_ds isn't planned, SUPPORTS_DNSSEC_DS_WITHDRAWAL is
            # False
            raise ProviderException(
                f'{name}: unsupported DNSSEC operation {operation}'
            )

        config = self._dns_client.zone_get(zone_name).json()
        params = {
            k: v
            for k, v in config.items()
            if k in self.ZONE_WRITABLE_PROPERTIES
        }
        params['signAndServe'] = sign_and_serve
        if sign_and_serve:
            params['signAndServeAlgorithm'] = self._dnssec_algorithm
        self._dns_client.zone_update(zone_name, params)

    def _dnssec_operations(self, zone, state, enabled):
        operations = super()._dnssec_operations(zone, state, enabled)
        if self.DNSSEC_OPERATION_ENABLE in operations:
            config = self._zone_get_or_none(zone.name[:-1]) or {}
            alias_count = config.get('aliasCount') or 0
            if alias_count > 0:
                # Akamai: "Base zones with DNSSEC enabled can't have any
                # aliases."
                raise ProviderException(
                    f'{zone.decoded_name}: unable to enable DNSSEC, Akamai '
                    f"doesn't allow DNSSEC on a zone with alias zones and it "
                    f'has {alias_count}, remove the alias zones or point them '
                    'at another zone first'
                )
        return operations

    def _is_alias(self, config):
        return str(config.get('type', '')).upper() == 'ALIAS'

    def _zone_get_or_none(self, zone_name):
        try:
            return self._dns_client.zone_get(zone_name).json()
        except AkamaiClientNotFound:
            return None

    def _dnssec_status(self, zone_name):
        try:
            resp = self._dns_client.zone_dnssec_status(zone_name)
        except AkamaiClientNotFound:
            return None
        want = zone_name.rstrip('.').lower()
        for status in resp.json().get('dnsSecStatuses') or []:
            if str(status.get('zone', '')).rstrip('.').lower() == want:
                return status
        return None

    def _dnssec_parent_ds_seen(self, zone_name, alerts):
        try:
            resp = self._dns_client.zone_matching_ds_key_tags(zone_name)
            matching = resp.json().get('matchingKeyTags') or []
        except AkamaiClientNotFound:
            self.log.debug(
                '_dnssec_parent_ds_seen: no matching DS key tags for %s',
                zone_name,
            )
            matching = []
        except RequestException as e:
            # not worth failing the plan over, the alerts below come from
            # Akamai's DNSSEC status and still apply
            self.log.warning(
                'unable to get the matching DS key tags for %s, relying on '
                'its DNSSEC alerts: %s',
                zone_name,
                e,
            )
            matching = []
        if matching:
            return True
        if 'WRONG_DNSKEY' in alerts or 'OLD_DNSKEY' in alerts:
            # the parent has a DS, just not for the current key, turning
            # signing off would still break resolution
            return True
        if 'PARENT_DS_MISSING' in alerts:
            return False
        return None

    def _dnssec_rdata(self, value, _type):
        '''
        Turn one of Akamai's DNSSEC record strings into a list of rdata
        presentation texts, one per record. Each record is a full record such
        as ``example.com. 7200 IN DNSKEY 257 3 8 (AwEAA...)`` or just its
        rdata, in zone file syntax: ``;`` comments, and parentheses that
        group lines into one record. e.g. ``257 3 8 AwEAA...``

        Returns None, with a warning, when any record can't be parsed, and an
        empty list when there's no value.
        '''
        if not value:
            return []
        lines = []
        current = []
        depth = 0
        for line in str(value).splitlines():
            # drop comments
            line = line.split(';', 1)[0]
            for char in line:
                if char in '()':
                    depth += 1 if char == '(' else -1
                    # nested or unopened parentheses
                    if depth not in (0, 1):
                        break
            if depth not in (0, 1):
                break
            # lines inside parentheses are one record
            current.append(line.replace('(', ' ').replace(')', ' '))
            if depth == 0:
                lines.append(' '.join(current))
                current = []
        if depth != 0:
            self.log.warning(
                '_dnssec_rdata: unbalanced parentheses in %s records "%s", '
                'skipping them',
                _type,
                value,
            )
            return None

        rdatas = []
        for line in lines:
            tokens = line.split()
            if not tokens:
                continue
            upper = [t.upper() for t in tokens]
            if _type in upper:
                tokens = tokens[upper.index(_type) + 1 :]
            rdata = self._dnssec_rdata_text(tokens, _type)
            if rdata is None:
                self.log.warning(
                    '_dnssec_rdata: unable to parse %s record "%s" in "%s", '
                    'skipping them',
                    _type,
                    line.strip(),
                    value,
                )
                return None
            rdatas.append(rdata)
        return rdatas

    def _dnssec_rdata_text(self, tokens, _type):
        if len(tokens) < 4 or not all(t.isdigit() for t in tokens[:3]):
            return None
        data = ''.join(tokens[3:])
        if _type == 'DS':
            if not self._HEX_RE.fullmatch(data):
                return None
            length = self.DS_DIGEST_LENGTHS.get(int(tokens[2]))
            if length is not None and len(data) != length:
                return None
        elif not self._BASE64_RE.fullmatch(data):
            return None
        return ' '.join(tokens[:3] + [data])

    def _dnssec_state(self, zone):
        self.log.debug('_dnssec_state: zone=%s', zone.decoded_name)
        zone_name = zone.name[:-1]
        config = self._zone_get_or_none(zone_name)
        if config is None:
            # a zone that doesn't exist yet isn't signed
            return {'signing': False}
        _type = str(config.get('type', '')).upper()
        # Akamai: "Alias zones are not compatible with DNSSEC.",
        # _process_desired_zone refuses enabling it
        sign_and_serve = config.get('signAndServe') is True
        signing = sign_and_serve and _type != 'ALIAS'
        algorithm = config.get('signAndServeAlgorithm') or 'none'
        state = {'signing': signing}
        alerts = []
        keys = 'none'
        if signing:
            status = self._dnssec_status(zone_name) or {}
            current = status.get('currentRecords') or {}
            # Akamai has no documented indicator for keys still being
            # generated, and a zone that isn't signing is simply left out of
            # its DNSSEC status, so in_progress is never reported, it could
            # hold the zone forever. Missing keys are only shown here.
            keys = 'ready' if current.get('dnskeyRecord') else 'pending'
            alerts = status.get('alerts') or []
            state['parent_ds_seen'] = self._dnssec_parent_ds_seen(
                zone_name, alerts
            )
        state['provider_state'] = (
            f'type={_type}, signAndServe={str(sign_and_serve).lower()}, '
            f'algorithm={algorithm}, keys={keys}, '
            f'alerts={",".join(alerts) or "none"}'
        )
        self.log.debug('_dnssec_state:   state=%s', state)
        return state

    def _dnssec_keys(self, zone):
        # Akamai's DNSSEC status only reports the KSK, the current one and
        # during a rotation the new one waiting for its DS at the parent
        self.log.debug('_dnssec_keys: zone=%s', zone.decoded_name)
        zone_name = zone.name[:-1]
        config = self._zone_get_or_none(zone_name)
        if (
            config is None
            or self._is_alias(config)
            or config.get('signAndServe') is not True
        ):
            return []
        status = self._dnssec_status(zone_name)
        if status is None:
            return []
        keys = []
        for field, state in (
            ('currentRecords', 'active'),
            # Akamai doesn't document whether the new KSK of a rotation is
            # in the zone's DNSKEY set yet, unpublished is the safe
            # assumption, its DS isn't offered for publishing
            ('newRecords', 'unpublished'),
        ):
            records = status.get(field) or {}
            value = records.get('dnskeyRecord')
            dnskeys = self._dnssec_rdata(value, 'DNSKEY')
            if dnskeys is None or not value:
                # no key, or one that can't be parsed, already logged
                continue
            if len(dnskeys) != 1:
                self.log.warning(
                    '_dnssec_keys: expected one DNSKEY record in "%s" for %s, '
                    'found %d, skipping it',
                    value,
                    zone.decoded_name,
                    len(dnskeys),
                )
                continue
            key = {'dnskey': dnskeys[0], 'state': state}
            # Akamai's own DS records, core checks them against the DNSKEY,
            # when any can't be parsed core computes the DS itself
            ds = self._dnssec_rdata(records.get('dsRecord'), 'DS')
            if ds:
                key['ds'] = ds
            keys.append(key)
        return keys

    def _apply_Create(self, change):
        new = change.new
        record_type = new._type

        params_for = getattr(self, f'_params_for_{record_type}')
        values = self._get_values(new.data)
        rdata = params_for(values)

        zone = new.zone.name[:-1]
        name = self._set_full_name(new.name, zone)

        content = {
            "name": name,
            "type": record_type,
            "ttl": new.ttl,
            "rdata": rdata,
        }

        self._dns_client.record_create(zone, name, record_type, content)

        return

    def _apply_Delete(self, change):
        zone = change.existing.zone.name[:-1]
        name = self._set_full_name(change.existing.name, zone)
        record_type = change.existing._type

        self._dns_client.record_delete(zone, name, record_type)

        return

    def _apply_Update(self, change):
        new = change.new
        record_type = new._type

        params_for = getattr(self, f'_params_for_{record_type}')
        values = self._get_values(new.data)
        rdata = params_for(values)

        zone = new.zone.name[:-1]
        name = self._set_full_name(new.name, zone)

        content = {
            "name": name,
            "type": record_type,
            "ttl": new.ttl,
            "rdata": rdata,
        }

        self._dns_client.record_replace(zone, name, record_type, content)

        return

    def _data_for_multiple(self, _type, records):
        return {
            'ttl': records['ttl'],
            'type': _type,
            'values': [r for r in records['rdata']],
        }

    _data_for_A = _data_for_multiple
    _data_for_AAAA = _data_for_multiple
    _data_for_NS = _data_for_multiple
    _data_for_PTR = _data_for_multiple

    def _data_for_CAA(self, _type, records):
        values = []
        for r in records['rdata']:
            flags, tag, value = r.split(" ", 2)
            # Remove surrounding quotes
            value = value[1:-1]
            values.append({'flags': flags, 'tag': tag, 'value': value})
        return {'ttl': records['ttl'], 'type': _type, 'values': values}

    def _data_for_CNAME(self, _type, records):
        value = records['rdata'][0]
        if value[-1] != '.':
            value = f'{value}.'

        return {'ttl': records['ttl'], 'type': _type, 'value': value}

    def _data_for_MX(self, _type, records):
        values = []
        for r in records['rdata']:
            preference, exchange = r.split(" ", 1)
            values.append({'preference': preference, 'exchange': exchange})
        return {'ttl': records['ttl'], 'type': _type, 'values': values}

    def _data_for_NAPTR(self, _type, records):
        values = []
        for r in records['rdata']:
            order, preference, flags, service, regexp, repl = r.split(' ', 5)

            values.append(
                {
                    'flags': flags[1:-1],
                    'order': order,
                    'preference': preference,
                    'regexp': regexp[1:-1],
                    'replacement': repl,
                    'service': service[1:-1],
                }
            )
        return {'type': _type, 'ttl': records['ttl'], 'values': values}

    def _data_for_SRV(self, _type, records):
        values = []
        for r in records['rdata']:
            priority, weight, port, target = r.split(' ', 3)
            values.append(
                {
                    'port': port,
                    'priority': priority,
                    'target': target,
                    'weight': weight,
                }
            )

        return {'type': _type, 'ttl': records['ttl'], 'values': values}

    def _data_for_SSHFP(self, _type, records):
        values = []
        for r in records['rdata']:
            algorithm, fp_type, fingerprint = r.split(' ', 2)
            values.append(
                {
                    'algorithm': algorithm,
                    'fingerprint': fingerprint.lower(),
                    'fingerprint_type': fp_type,
                }
            )

        return {'type': _type, 'ttl': records['ttl'], 'values': values}

    def _data_for_TLSA(self, _type, records):
        values = []
        for r in records['rdata']:
            certificate_usage, selector, matching_type, certificate_data = (
                r.split(' ', 3)
            )
            values.append(
                {
                    'certificate_usage': certificate_usage,
                    'selector': selector,
                    'matching_type': matching_type,
                    'certificate_association_data': certificate_data.lower(),
                }
            )

        return {'type': _type, 'ttl': records['ttl'], 'values': values}

    def _data_for_TXT(self, _type, records):
        values = []
        for r in records['rdata']:
            r = r[1:-1]
            values.append(r.replace(';', '\\;'))

        return {'ttl': records['ttl'], 'type': _type, 'values': values}

    def _data_for_DS(self, _type, records):
        values = []
        for r in records['rdata']:
            key_tag, algorithm, digest_type, digest = r.split(' ', 3)
            values.append(
                {
                    'key_tag': key_tag,
                    'algorithm': algorithm,
                    'digest_type': digest_type,
                    'digest': digest.lower(),
                }
            )

        return {'type': _type, 'ttl': records['ttl'], 'values': values}

    def _data_for_HTTPS(self, _type, records):
        values = []
        for r in records['rdata']:
            # HTTPS records use SVCB format: priority targetname [svcparams]
            parts = r.split(' ', 2)
            svcpriority = parts[0]
            targetname = parts[1]

            # Parse svcparams if present
            svcparams = {}
            if len(parts) > 2:
                param_str = parts[2]
                # Parse key=value pairs
                for param in param_str.split(' '):
                    if '=' in param:
                        key, value = param.split('=', 1)
                        # Handle list values (comma-separated)
                        if ',' in value:
                            svcparams[key] = value.split(',')
                        # ipv4hint and ipv6hint are always lists in octoDNS
                        elif key in ('ipv4hint', 'ipv6hint'):
                            svcparams[key] = [value]
                        else:
                            svcparams[key] = value
                    else:
                        # Parameter without value
                        svcparams[param] = None

            values.append(
                {
                    'svcpriority': svcpriority,
                    'targetname': targetname,
                    'svcparams': svcparams,
                }
            )

        return {'type': _type, 'ttl': records['ttl'], 'values': values}

    def _data_for_LOC(self, _type, records):
        values = []
        for r in records['rdata']:
            # LOC format: lat_deg lat_min lat_sec lat_dir long_deg long_min long_sec long_dir altitude size precision_horz precision_vert
            # Values have 'm' suffix for meters
            r = r.replace('m', '')
            parts = r.split(' ')

            values.append(
                {
                    'lat_degrees': int(parts[0]),
                    'lat_minutes': int(parts[1]),
                    'lat_seconds': float(parts[2]),
                    'lat_direction': parts[3],
                    'long_degrees': int(parts[4]),
                    'long_minutes': int(parts[5]),
                    'long_seconds': float(parts[6]),
                    'long_direction': parts[7],
                    'altitude': float(parts[8]),
                    'size': float(parts[9]),
                    'precision_horz': float(parts[10]),
                    'precision_vert': float(parts[11]),
                }
            )

        return {'type': _type, 'ttl': records['ttl'], 'values': values}

    # SVCB uses the same format as HTTPS (RFC 9460)
    _data_for_SVCB = _data_for_HTTPS

    def _params_for_multiple(self, values):
        return [r for r in values]

    def _params_for_single(self, values):
        return values

    _params_for_A = _params_for_multiple
    _params_for_AAAA = _params_for_multiple
    _params_for_NS = _params_for_multiple
    _params_for_PTR = _params_for_multiple

    _params_for_CNAME = _params_for_single

    def _params_for_CAA(self, values):
        rdata = []

        for r in values:
            flags = r['flags']
            tag = r['tag']
            value = r['value']
            rdata.append(f'{flags} {tag} {value}')

        return rdata

    def _params_for_MX(self, values):
        rdata = []

        for r in values:
            preference = r['preference']
            exchange = r['exchange']
            rdata.append(f'{preference} {exchange}')

        return rdata

    def _params_for_NAPTR(self, values):
        rdata = []

        for r in values:
            ordr = r['order']
            prf = r['preference']
            flg = "\"" + r['flags'] + "\""
            srvc = "\"" + r['service'] + "\""
            rgx = "\"" + r['regexp'] + "\""
            rpl = r['replacement']
            rdata.append(f'{ordr} {prf} {flg} {srvc} {rgx} {rpl}')

        return rdata

    def _params_for_SRV(self, values):
        rdata = []
        for r in values:
            priority = r['priority']
            weight = r['weight']
            port = r['port']
            target = r['target']
            rdata.append(f'{priority} {weight} {port} {target}')

        return rdata

    def _params_for_SSHFP(self, values):
        rdata = []
        for r in values:
            algorithm = r['algorithm']
            fp_type = r['fingerprint_type']
            fp = r['fingerprint']

            rdata.append(f'{algorithm} {fp_type} {fp}')

        return rdata

    def _params_for_TLSA(self, values):
        rdata = []
        for r in values:
            certificate_usage = r['certificate_usage']
            selector = r['selector']
            matching_type = r['matching_type']
            certificate_data = r['certificate_association_data']

            rdata.append(
                f'{certificate_usage} {selector} {matching_type} {certificate_data}'
            )

        return rdata

    def _params_for_TXT(self, values):
        rdata = []

        for r in values:
            txt = "\"" + r.replace('\\;', ';') + "\""
            rdata.append(txt)

        return rdata

    def _params_for_DS(self, values):
        rdata = []
        for r in values:
            key_tag = r['key_tag']
            algorithm = r['algorithm']
            digest_type = r['digest_type']
            digest = r['digest']

            rdata.append(f'{key_tag} {algorithm} {digest_type} {digest}')

        return rdata

    def _params_for_HTTPS(self, values):
        rdata = []
        for r in values:
            svcpriority = r['svcpriority']
            targetname = r['targetname']
            svcparams = r.get('svcparams', {})

            # Build the SVCB format string
            parts = [str(svcpriority), targetname]

            # Add svcparams in sorted order (by key)
            for key in sorted(svcparams.keys()):
                value = svcparams[key]
                if value is None:
                    # Parameter without value
                    parts.append(key)
                elif isinstance(value, list):
                    # List values are comma-separated
                    parts.append(f'{key}={",".join(value)}')
                else:
                    parts.append(f'{key}={value}')

            rdata.append(' '.join(parts))

        return rdata

    def _params_for_LOC(self, values):
        rdata = []
        for r in values:
            lat_deg = r['lat_degrees']
            lat_min = r['lat_minutes']
            lat_sec = r['lat_seconds']
            lat_dir = r['lat_direction']
            long_deg = r['long_degrees']
            long_min = r['long_minutes']
            long_sec = r['long_seconds']
            long_dir = r['long_direction']
            altitude = r['altitude']
            size = r['size']
            precision_horz = r['precision_horz']
            precision_vert = r['precision_vert']

            rdata.append(
                f'{lat_deg} {lat_min} {lat_sec} {lat_dir} '
                f'{long_deg} {long_min} {long_sec} {long_dir} '
                f'{altitude}m {size}m {precision_horz}m {precision_vert}m'
            )

        return rdata

    # SVCB uses the same format as HTTPS (RFC 9460)
    _params_for_SVCB = _params_for_HTTPS

    def _build_zone_config(
        self,
        zone,
        _type="primary",
        comment=None,
        masters=[],
        sign_and_serve=False,
    ):
        if self._contractId is None:
            raise NameError("contractId not specified to create zone")

        config = {
            "zone": zone,
            "type": _type,
            "comment": comment,
            "masters": masters,
        }
        if sign_and_serve:
            config["signAndServe"] = True
            config["signAndServeAlgorithm"] = self._dnssec_algorithm

        return config

    def _get_values(self, data):
        try:
            vals = data['values']
        except KeyError:
            vals = [data['value']]

        return vals

    def _set_full_name(self, name, zone):
        name = name + '.' + zone

        # octodns's name for root is ''
        if name[0] == '.':
            name = name[1:]

        return name
