ALIAS and DNSSEC: performance of this fork
==========================================

This fork answers ALIAS queries in signed zones with signed records, which upstream PowerDNS Authoritative does not do (PowerDNS/pdns#3838, PowerDNS/pdns#18040).
To keep those answers fast, and to keep signed zones from becoming easy targets for floods, it adds:

- an ALIAS target cache, shared by all threads, that holds the resolver's answers for ALIAS targets (`max-alias-cache-entries`, `alias-cache-unsigned`);
- an NSEC interval cache that holds the names before and after a queried name, so NODATA and NXDOMAIN answers in signed zones do not ask the backend for them every time (`max-nsec-cache-entries`);
- since release 6, DNSSEC key and metadata caches that are split into shards, so refreshing one zone's keys no longer waits behind the lookups of every other zone.

The settings are described in `docs/guides/alias.rst` and `docs/settings.rst`.

This document compares the throughput of three builds when every answer can be served from pdns's caches.
That is the best case.
Where each build starts to lose queries, what limits it, and what happens under floods is in [ALIAS_DNSSEC_BREAKING_POINT.md](ALIAS_DNSSEC_BREAKING_POINT.md).

Correction to earlier versions of this document
-----------------------------------------------

Earlier versions reported 296 to 1,000 queries per second for upstream's ALIAS answers, with most queries lost.
Those runs used the kernel's default socket buffers, which the DNS proxy's socket to the resolver overflows.
With the larger buffers listed under "Test setup", upstream answers 22,000 to 27,000 ALIAS queries per second and loses none.
All numbers in this version were measured again with the larger buffers.

Summary
-------

On gmysql, with 8 vCPUs and all answers cached:

- ALIAS answers: about 250,000 to 270,000 queries per second in this fork, signed or unsigned. Upstream answers 22,000 to 27,000 and old-fork 108,000 to 115,000, and neither signs them.
- NODATA answers in signed zones: 206,000, against 21,000 to 22,000 in upstream and old-fork.
- A flood of random names against one signed zone: 34,600, against about 8,000 to 8,600. An unsigned zone handles about 38,000 in all three builds.
- Answers that involve neither ALIAS nor NSEC records run at the same rate in all three builds.

On LMDB all three builds run at about the same rate, except ALIAS answers, where upstream is at half the rate of the other two.

Builds
------

- **upstream 5.0.11**: `pdns-server` and backend packages `5.0.11-1pdns.debian13` from repo.powerdns.com.
- **old-fork**: a private build based on 5.0.4 that the production deployment ran before this fork. It replaces upstream's single-threaded DNS proxy for ALIAS lookups with a multi-threaded one. It does not sign ALIAS answers.
- **this fork**: release `auth-5.0.11-aliasdnssec5`, built with upstream's Debian packaging. Release 6 differs from it only in the sharded DNSSEC caches; on a 32-vCPU server the two releases gave the same closed-loop rates.

The three builds ran the same configuration on the same server, one after the other.

Test setup
----------

### Machines

Hetzner servers with dedicated AMD EPYC vCPUs running Debian 13, in one location, connected by a private network:

- the server under test: 8 vCPUs and 32 GB of memory. It runs PowerDNS, the database or LMDB files, and the resolver for ALIAS targets;
- the load generator: 16 vCPUs, running dnsperf 2.14.

Both use these kernel settings, taken from the production edges:

```
net.core.rmem_max=67108864
net.core.wmem_max=67108864
net.core.rmem_default=10485760
net.core.wmem_default=10485760
net.core.optmem_max=81920
net.ipv4.udp_rmem_min=16384
net.ipv4.udp_wmem_min=16384
net.ipv4.udp_mem=6150552 8200737 12301104
```

### Backends

- **gmysql** on Percona Server 8.4.7 over the local socket, with a buffer pool of 63% of memory, `thread_handling=pool-of-threads` with one thread group per two vCPUs, `innodb_flush_log_at_trx_commit=0` and `transaction_isolation=REPEATABLE-READ`.
- **LMDB** with `lmdb-lightning-stream=yes`, `lmdb-shards=1`, `lmdb-random-ids=yes`, `lmdb-flag-deleted=yes` and `lmdb-schema-version=6`.

### PowerDNS configuration

Both instances had `edns-subnet-processing=yes`, `expand-alias=yes`, `reuseport=yes`, `query-cache-ttl=60`, `negquery-cache-ttl=60`, `max-queue-length=65539`, `queue-limit=1450` and `cache-ttl=0`.

| Setting | gmysql instance | LMDB instance |
|---------|-----------------|---------------|
| `receiver-threads` | 4 | 1 |
| `distributor-threads` (per receiver thread) | 8 | 6 |
| `overload-queue-length` | 2000 | 500 |
| `max-packet-cache-entries` | 5000000 | 0 |
| `max-cache-entries` | 5000000 | 0 |

The packet cache is off (`cache-ttl=0`) on purpose.
Its key includes the EDNS Client Subnet option, so in a deployment where a load balancer forwards the client's subnet, few queries hit it: 1.9% in the production deployment this fork was built for.
With the packet cache off, every query is answered by the code paths that this fork changes.

### Zones

20,000 zones, loaded from zone files with `zone2sql` and copied into LMDB with `pdnsutil b2b-migrate`:

- 10,000 signed zones, each with its own ECDSA P-256 key (`pdnsutil secure-zone`, NSEC) and rectified;
- 10,000 unsigned zones with the same content.

Each zone looks like a website's zone: SOA, two NS records, an apex ALIAS to one of 2,000 CDN-style targets, `www` as a CNAME to the apex, `mail` A, MX, TXT, an ALIAS to a target that has no AAAA record, and an ALIAS to a target whose answers depend on the client subnet.

### Resolver for ALIAS targets

`resolver=127.0.3.254:53` pointed at dnsdist on the same server, with a packet cache, in front of a separate PowerDNS instance that serves the targets.
The subnet-dependent targets are LUA records, which answer with an EDNS Client Subnet scope of /24.

### Load

```
dnsperf -s <server> -d <queries> -l 12 -t 1 -c 64 -q 2048 -T 8 -D -E 8:00011800cb0071
```

Every query has the DO bit and an EDNS Client Subnet option for 203.0.113.0/24.
Query names are spread at random over the zones; the random-name floods use names that do not exist, with 12 random characters each and no repeats.

This is a closed-loop test: dnsperf keeps at most 2,048 queries outstanding and sends as fast as answers come back.
It settles at the rate where up to 2,048 queries per second go unanswered, so each number is a rate with at most 0.6% loss, except where noted.
Each run started PowerDNS, sent 3 seconds of load to fill the caches and then measured for 12 seconds.
Each number is the mean of 2 runs, with the order of the builds reversed in the second run.

Results on gmysql
-----------------

### `gmysql-dnssec=yes`

| Query | upstream 5.0.11 | old-fork | this fork | this fork / old-fork |
|---|---:|---:|---:|---:|
| ALIAS, unsigned zone | 27,113 | 114,731 | 269,572 | 2.3 |
| ALIAS, signed zone | 27,392 | 111,141 | 264,088 | 2.4 |
| CNAME to an ALIAS name, signed zone | 26,000 | 119,954 | 195,012 | 1.6 |
| ALIAS with ECS scope /24, signed zone | 27,404 | 115,208 | 270,961 | 2.4 |
| ALIAS NODATA (target has no AAAA), signed zone | 26,705 | 95,880 | 199,350 | 2.1 |
| static A, unsigned zone | 287,147 | 284,253 | 289,567 | 1.0 |
| static A, signed zone | 273,535 | 269,734 | 270,094 | 1.0 |
| NODATA, signed zone | 20,652 | 21,829 | 206,417 | 9.5 |
| random-name flood, one unsigned zone | 38,799 | 36,758 | 37,925 | 1.0 |
| random-name flood, one signed zone | 8,133 | 8,570 | 34,615 | 4.0 |
| random-name flood, 10,000 signed zones | 7,909 | 7,510 | 24,116 | 3.2 |

Upstream and old-fork answer the signed-zone ALIAS queries without signatures, so validating resolvers return SERVFAIL for those names.
Upstream lost 4.3% of the queries in the flood on one signed zone.

Upstream answers ALIAS queries through the DNS proxy, a single thread that queries the resolver for every answer.
Old-fork's proxy has several threads.
This fork builds ALIAS answers from the ALIAS target cache.

Upstream and old-fork ask the database for the names before and after the queried name for every NSEC record, with two queries that the query cache does not cover.
That is why their signed NODATA answers and signed-zone floods run at a fraction of the unsigned rate.

### `gmysql-dnssec=no`

| Query | upstream 5.0.11 | old-fork | this fork | this fork / old-fork |
|---|---:|---:|---:|---:|
| ALIAS, unsigned zone | 22,385 | 107,785 | 248,638 | 2.3 |
| static A, unsigned zone | 260,409 | 264,770 | 259,438 | 1.0 |
| NODATA, unsigned zone | 251,956 | 260,325 | 254,066 | 1.0 |
| random-name flood, one unsigned zone | 31,832 | 31,367 | 32,188 | 1.0 |

These runs used a second server of the same type, so compare builds within a table, not between the two tables.

Results on LMDB
---------------

| Query | upstream 5.0.11 | old-fork | this fork | this fork / old-fork |
|---|---:|---:|---:|---:|
| ALIAS, unsigned zone | 43,279 | 78,597 | 86,046 | 1.1 |
| ALIAS, signed zone | 43,486 | 76,694 | 79,950 | 1.0 |
| static A, unsigned zone | 85,356 | 88,636 | 86,246 | 1.0 |
| static A, signed zone | 80,811 | 83,303 | 83,146 | 1.0 |
| NODATA, signed zone | 62,886 | 66,628 | 65,424 | 1.0 |
| random-name flood, one unsigned zone | 82,696 | 87,972 | 85,654 | 1.0 |
| random-name flood, one signed zone | 48,431 | 50,535 | 51,482 | 1.0 |

The LMDB instance has one receiver thread and no packet or query cache, so its rates are lower than on gmysql, and 1.6% to 3.4% of the queries were lost at these rates.
The names around a queried name are cheap to find in LMDB, so the NSEC interval cache does not change the rates there.

Cost of signing
---------------

These measurements are from an earlier round on the bind backend (all zones in memory), with the kernel's default socket buffers and an earlier build of this fork.
They show what signing costs relative to not signing; the absolute rates differ from the tables above.

OpenSSL 3.5 on this CPU signs about 61,000 ECDSA P-256 signatures per second on one core and about 310,000 on 8 vCPUs (`openssl speed ecdsap256`).
Ed25519 is slower here: about 39,000 per second on one core.

PowerDNS keeps signatures in a signature cache, so a record set is signed once and the signature is reused.
With `max-signature-cache-entries=1`, almost every answer needs a new signature:

| Query, bind backend, packet cache off | signature cache on | signature cache off |
|-------|----------:|----------:|
| unsigned zone, static A | 190,260 | |
| signed zone, static A | 178,436 | 122,550 |
| signed zone, apex ALIAS | 186,969 | 121,360 |

With the signature cache on, a signed answer cost about 4 µs of CPU more than an unsigned one.
Without it, signing cost about 35 µs per answer.

The signatures of synthesized ALIAS records use the ALIAS TTL as the original TTL, so the signature cache can be reused while the TTL of the cached answer counts down.
A flood of one ALIAS name needed 2 signatures per second.

How a zone proves that names do not exist matters for floods of random names:

| Flood of random names, bind backend | queries/s | CPU µs per answer | new signatures/s |
|-------|----------:|---------:|---------:|
| unsigned zone | 182,552 | 29.5 | 0 |
| NSEC | 152,125 | 49.2 | 228 |
| NSEC3 | 101,892 | 74.6 | 2,609 |
| NSEC3 narrow | 50,124 | 110.7 | 50,441 |

With NSEC3 narrow, every random name needs a new signature, and signing limits the rate.
Use NSEC, the default of `pdnsutil secure-zone`, or NSEC3 without narrow for zones that can be flooded.
The NSEC interval cache covers NSEC only.

Correctness checks
------------------

- `regression-tests.auth-py/test_ALIAS.py` (17 tests, run with and without `alias-cache-unsigned`) and `test_NSECCache.py` (3 tests) pass.
- Unbound, as a validating resolver with a trust anchor for each zone, validated signed ALIAS answers, CNAMEs to ALIAS names, NODATA answers and NXDOMAIN answers for random names: for NSEC, NSEC3 and NSEC3 narrow zones on the bind backend, and for 20 signed zones on gmysql (160 queries, all with the AD flag), with release 5 and with release 6. Answers from upstream 5.0.11 produced SERVFAIL for every ALIAS name.
- On gmysql, the NSEC records for 3,500 queries were the same with the NSEC interval cache on and off.
- Release 6 gave the same answers as release 5 for 1,440 queries on gmysql, each sent twice: 9,056 answer lines with response codes, records, RRSIG fields and NSEC records, leaving out signature bytes and the TTLs that count down.

Limits of these measurements
----------------------------

- Every answer came from pdns's caches after a 3-second warm-up. Traffic that misses the caches is limited by the backend; see [ALIAS_DNSSEC_BREAKING_POINT.md](ALIAS_DNSSEC_BREAKING_POINT.md).
- The 20,000 test zones fit in the database's memory.
- The resolver for ALIAS targets ran on the same server and answered from its cache.
- All rates are for one PowerDNS instance on one 8-vCPU server; they show how the builds compare, not the capacity of a production system.
- The test network delivered at most about 300,000 packets per second to the server, which is close to the highest rates in the tables. The rates for static answers may therefore be limited by the network, not by pdns.
