## Akamai Edge DNS provider for octoDNS

An [octoDNS](https://github.com/octodns/octodns/) provider that targets [Akamai Edge DNS](https://www.akamai.com/products/edge-dns).

### Installation

#### Command line

```
pip install octodns-edgedns
```

#### requirements.txt/setup.py

Pinning specific versions or SHAs is recommended to avoid unplanned upgrades.

##### Versions

```
# Start with the latest versions and don't just copy what's here
octodns==0.9.14
octodns-edgedns==0.0.1
```

##### SHAs

```
# Start with the latest/specific versions and don't just copy what's here
-e git+https://git@github.com/octodns/octodns.git@9da19749e28f68407a1c246dfdf65663cdc1c422#egg=octodns
-e git+https://git@github.com/octodns/octodns-edgedns.git@ec9661f8b335241ae4746eea467a8509205e6a30#egg=octodns_edgedns
```

### Configuration

```yaml
providers:
  edgedns:
    class: octodns_edgedns.AkamaiProvider
    client_secret: env/AKAMAI_CLIENT_SECRET
    host: env/AKAMAI_HOST
    access_token: env/AKAMAI_ACCESS_TOKEN
    client_token: env/AKAMAI_CLIENT_TOKEN
    #contract_id: env/AKAMAI_CONTRACT_ID (optional)
```

The first four variables above can be hidden in environment variables and octoDNS will automatically search for them in the shell. It is possible to also hard-code into the config file: eg, contract_id.

The first four values can be found by generating credentials: https://control.akamai.com/

Configure > Organization > Manage APIs > New API Client for me

Select appropriate group, and fill relevant fields. For API Service Name, select DNS-Zone Record Management and then set appropriate Access level (Read-Write to make changes). Then select the "New Credential" button to generate values for above

The contract_id paramater is optional, and only required for creating a new zone. If the zone being managed already exists in Akamai for the user in question, then this paramater is not needed.

### Support Information

#### Records

AkamaiProvider supports A, AAAA, CAA, CNAME, DS, HTTPS, LOC, MX, NAPTR, NS, PTR, SRV, SSHFP, SVCB, TLSA, and TXT.

#### Dynamic

AkamaiProvider does not support dynamic records.

#### DNSSEC

The provider can turn DNSSEC signing on and off with octoDNS's zone-level
`dnssec` configuration, using Edge DNS Sign and Serve. This depends on DNSSEC
support in octoDNS core that hasn't been released yet.

```yaml
providers:
  edgedns:
    class: octodns_edgedns.AkamaiProvider
    # ...
    # Optional, the Sign and Serve algorithm used when signing is turned on:
    # RSA_SHA1, RSA_SHA256, RSA_SHA512, ECDSA_P256_SHA256 (default), or
    # ECDSA_P384_SHA384
    dnssec_algorithm: ECDSA_P256_SHA256

zones:
  example.com.:
    sources:
      - config
    targets:
      - edgedns
    dnssec:
      enabled: true
```

Enabling sets the zone's `signAndServe` property, and a zone that doesn't
exist yet is created with it set. Akamai then generates the keys. After
enabling, the DS records for the parent are logged, or a message that the keys
aren't available yet. Add the DS at the parent once Akamai's nameservers are
the only ones in the zone's delegation. octoDNS's `dnssec_keys(zone)` method
returns the keys and their DS records at any time.

Akamai only reports the zone's key signing key (KSK). The current KSK is
reported as `active`. During a KSK rotation, the new KSK that's waiting for its
DS at the parent is reported as `published`, and its DS isn't logged.
Akamai's own DS records are passed along, and octoDNS checks them against the
ones it computes.

The provider tells octoDNS that the parent has a DS when Akamai finds a
parent DS that matches the zone's keys, or when Akamai reports a parent DS for
an old or wrong key. octoDNS refuses to stop signing in that case.

> [!WARNING]
> Disabling signing makes Akamai discard the zone's keys. Enabling it again
> generates new keys, so the DS records at the parent have to be replaced.
> Akamai may also refuse to disable signing while a DS for the zone is still
> published at the parent.

Limitations:

- `ALIAS` zones serve their target zone's content and can't be signed. A plan
  for an `ALIAS` zone with `dnssec` configured fails; configure DNSSEC on the
  target zone instead.
- `dnssec_algorithm` only applies when signing is turned on. octoDNS doesn't
  change the algorithm of a zone that's already signed.
- Multi-provider DNSSEC isn't supported.

### Development

See the [/script/](/script/) directory for some tools to help with the development process. They generally follow the [Script to rule them all](https://github.com/github/scripts-to-rule-them-all) pattern. Most useful is `./script/bootstrap` which will create a venv and install both the runtime and development related requirements. It will also hook up a pre-commit hook that covers most of what's run by CI.
