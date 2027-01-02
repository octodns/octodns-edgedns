#
#
#
from collections import defaultdict
from logging import getLogger
from urllib.parse import urljoin

from akamai.edgegrid import EdgeGridAuth
from requests import Session

from octodns import __VERSION__ as octodns_version
from octodns.provider import ProviderException
from octodns.provider.base import BaseProvider
from octodns.record import Record

# TODO: remove __VERSION__ with the next major version release
__version__ = __VERSION__ = '1.1.0'

# Record.managed_by and the record argument to supports_warn_or_except
# both arrived after octoDNS 1.23.0. This flag and the helpers that use
# it can be removed once octodns>1.23.0 is this provider's minimum
# required version.
_HAS_MANAGED_BY = hasattr(Record, 'managed_by')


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
    SUPPORTS_GEO = False
    SUPPORTS_DYNAMIC = False
    SUPPORTS_MULTIVALUE_PTR = True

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
        **kwargs,
    ):
        self.log = getLogger(f'AkamaiProvider[{id}]')
        self.log.debug('__init__: id=%s, ')
        super().__init__(id, *args, **kwargs)

        self._dns_client = AkamaiClient(
            client_secret, host, access_token, client_token, comment
        )

        self._zone_records = {}
        self._contractId = contract_id
        self._gid = gid

    def _manages(self, record):
        return record.managed_by(self.id) if _HAS_MANAGED_BY else True

    def _supports_warn_or_except(self, msg, fallback, record):
        if _HAS_MANAGED_BY:
            self.supports_warn_or_except(msg, fallback, record=record)
        else:
            self.supports_warn_or_except(msg, fallback)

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
                    self._supports_warn_or_except(msg, 'omitting them', record)
                    record = record.copy()
                    record.values = values
                    # lenient since the zone already accepted the record
                    desired.add_record(record, replace=True, lenient=True)
                elif self._manages(record):
                    self.supports_warn_or_except(msg, 'omitting record')
                    desired.remove_record(record)
                else:
                    # removing it would make plan delete a live copy
                    self.log.debug('%s; not managed by this target', msg)

        return super()._process_desired_zone(desired)

    def _apply(self, plan):
        desired = plan.desired
        changes = plan.changes
        self.log.debug('apply: zone=%s, chnges=%d', desired.name, len(changes))

        zone_name = desired.name[:-1]
        try:
            self._dns_client.zone_get(zone_name)

        except AkamaiClientNotFound:
            self.log.info("zone not found, creating zone")
            params = self._build_zone_config(zone_name)
            self._dns_client.zone_create(self._contractId, params, self._gid)
            self.log.info(
                "zone created, generating SOA and NS records (required)."
            )
            self._dns_client.zone_changelist_create(zone_name)
            self._dns_client.zone_changelist_submit(zone_name)

        for change in changes:
            class_name = change.__class__.__name__
            getattr(self, f'_apply_{class_name}')(change)

        # Clear out the cache if any
        self._zone_records.pop(desired.name, None)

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
        self, zone, _type="primary", comment=None, masters=[]
    ):
        if self._contractId is None:
            raise NameError("contractId not specified to create zone")

        return {
            "zone": zone,
            "type": _type,
            "comment": comment,
            "masters": masters,
        }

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
