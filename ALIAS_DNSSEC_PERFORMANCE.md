ALIAS and DNSSEC: performance of this fork
==========================================

This fork answers ALIAS queries in signed zones with signed records, which upstream PowerDNS Authoritative does not do (PowerDNS/pdns#3838, PowerDNS/pdns#18040).
To keep these answers fast, and to keep signed zones from becoming easy targets for floods, it adds two caches:

- an ALIAS target cache, shared by all threads, that holds the resolver's answers for ALIAS targets (`max-alias-cache-entries`, `alias-cache-unsigned`);
- an NSEC interval cache that holds the names before and after a queried name, so NODATA and NXDOMAIN answers in signed zones do not ask the backend for them every time (`max-nsec-cache-entries`).

The settings are described in `docs/guides/alias.rst` and `docs/settings.rst`.
This document describes how the fork was measured against upstream 5.0.11 and what the results are.
The release that was measured is `auth-5.0.11-aliasdnssec5`.

Summary
-------

- Signed ALIAS answers run as fast as other signed answers: about 195,000 queries per second on gmysql and 88,000 on LMDB, against fewer than 1,000 and 44,000 for upstream's DNS proxy path, whose answers are not signed.
- Unsigned ALIAS answers also come from the ALIAS target cache, and run 180 to 670 times faster on gmysql than through upstream's DNS proxy.
- Signing is not the bottleneck. Signatures come from the signature cache: in a 15-second run over 10,000 signed zones, each record set was signed once (about 670 signatures per second) while the server answered about 180,000 queries per second. In a profile of the slowest signed case, signing took about 3% of the CPU time.
- On gmysql, signed NODATA answers went from 16,600 to 159,000 queries per second, and a flood of random names against one signed zone went from 8,200 to 33,500, close to the 38,200 of an unsigned zone. Upstream asks the database for the neighbouring names of every NSEC record.
- Answers that do not involve ALIAS or NSEC records take the same code path in both builds; their rates differed by at most 8%, less than two runs of the same build differ on this setup.

Test setup
----------

### Machines

Hetzner CCX33 servers (8 dedicated AMD EPYC vCPUs, 32 GB of memory) running Debian 13, in one location, connected by a private network:

- one server under test, running PowerDNS, the database or LMDB files, and the resolver for ALIAS targets;
- one load generator running dnsperf 2.14.

### Builds

- **upstream 5.0.11**: `pdns-server` and backend packages `5.0.11-1pdns.debian13` from repo.powerdns.com.
- **this fork**: `5.0.11+aliasdnssec5-1pdns.debian13`, built with upstream's Debian packaging from branch `auth-5.0.11-alias-dnssec`.

Both builds ran the same configuration on the same server, one after the other.

### Backends

- **gmysql** on Percona Server 8.4.7 over the local socket, with a 20 GB buffer pool, `thread_handling=pool-of-threads` with 4 threads, `innodb_flush_log_at_trx_commit=0` and `transaction_isolation=REPEATABLE-READ`. `gmysql-dnssec=yes` unless noted.
- **LMDB** with `lmdb-lightning-stream=yes`, `lmdb-shards=1`, `lmdb-random-ids=yes`, `lmdb-flag-deleted=yes` and `lmdb-schema-version=6`.

### PowerDNS configuration

Both instances had `edns-subnet-processing=yes`, `expand-alias=yes`, `query-cache-ttl=60`, `negquery-cache-ttl=60` and `cache-ttl=0`.

| Setting | gmysql instance | LMDB instance |
|---------|-----------------|---------------|
| `receiver-threads` | 4 | 1 |
| `distributor-threads` | 8 | 6 |
| `max-packet-cache-entries` | 5000000 | 0 |
| `max-cache-entries` | 5000000 | 0 |

The packet cache is off (`cache-ttl=0`) on purpose.
Its key includes the EDNS Client Subnet option, so in a deployment where a load balancer forwards the client's subnet, few queries hit it.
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
Query names are spread at random over the zones; the random-name floods use names that do not exist, with 12 random characters each.
Each run started PowerDNS, sent 3 seconds of load to warm the caches and then measured for 12 seconds.
Each number below is the mean of 2 runs, with the order of the builds reversed in the second run.
CPU per answer is the busy CPU time of the whole server (PowerDNS, database, resolver) divided by the number of answers.

Results on gmysql
-----------------

`gmysql-dnssec=yes`, except where noted.

| Query | upstream 5.0.11 | | this fork | |
|-------|----------:|---------:|----------:|---------:|
| | queries/s | CPU µs per answer | queries/s | CPU µs per answer |
| unsigned zone, apex ALIAS, `gmysql-dnssec=no` | 296 | 3,805 | 199,220 | 31.8 |
| unsigned zone, apex ALIAS | 1,000 | 2,305 | 179,734 | 31.3 |
| signed zone, apex ALIAS | 790 | 1,628 | 194,858 | 35.8 |
| signed zone, `www` CNAME to apex ALIAS | 1,043 | 1,111 | 168,856 | 45.1 |
| signed zone, ALIAS with ECS scope /24 | 514 | 2,199 | 193,934 | 35.2 |
| signed zone, ALIAS NODATA (target has no AAAA) | 480 | 2,375 | 155,042 | 47.9 |
| signed zone, static A | 192,308 | 33.7 | 178,085 | 34.6 |
| signed zone, NODATA | 16,640 | 338.0 | 159,312 | 46.7 |
| unsigned zone, NODATA | 193,582 | 31.4 | 181,726 | 31.9 |
| unsigned zone, static A, `gmysql-dnssec=no` | 194,806 | 29.6 | 185,991 | 31.4 |

Upstream's ALIAS answers go through the DNS proxy, a single thread that queries the resolver for every answer; at this load most of these queries were lost.
Upstream's signed ALIAS answers are also not signed.

Upstream asks the database for the names before and after the queried name for every NSEC record, with two queries that the query cache does not cover.
That is why signed NODATA answers ran at a tenth of the rate of unsigned ones.

With `gmysql-dnssec=yes`, answers in unsigned zones ran 1% to 10% slower than with `gmysql-dnssec=no`, in both builds.

Results on LMDB
---------------

| Query | upstream 5.0.11 | | this fork | |
|-------|----------:|---------:|----------:|---------:|
| | queries/s | CPU µs per answer | queries/s | CPU µs per answer |
| unsigned zone, apex ALIAS | 35,847 | 89.8 | 90,530 | 56.1 |
| signed zone, apex ALIAS | 44,282 | 85.8 | 88,402 | 62.6 |
| signed zone, static A | 78,302 | 70.9 | 78,786 | 69.0 |
| signed zone, NODATA | 62,522 | 89.9 | 64,604 | 88.5 |

The LMDB instance has one receiver thread and no packet or query cache, so all its rates are lower than on gmysql.

Floods of random names
----------------------

| Flood | upstream 5.0.11 | this fork |
|-------|----------:|----------:|
| gmysql, one signed zone | 8,202 | 33,452 |
| gmysql, one unsigned zone | 35,080 | 38,237 |
| gmysql, spread over 10,000 signed zones | 6,653 | 20,982 |
| gmysql, spread over 10,000 unsigned zones | 32,906 | 34,592 |
| LMDB, one signed zone | 49,643 | 51,133 |
| LMDB, one unsigned zone | 80,618 | 84,768 |

A flood against one zone is the usual attack.
In this fork, the NSEC records for names in that zone come from the NSEC interval cache, and the remaining cost is looking up the random name itself, which unsigned zones pay too.
The signed flood needed about 2 new signatures per second.
When the names are spread over 10,000 zones, many intervals are not cached yet during a 15-second run.

On LMDB, the names around a queried name were already cheap to find, so the NSEC interval cache does not change the rate.
Signed floods run at about 60% of the rate of unsigned ones in both builds.
More receiver or distributor threads did not change that (1 or 4 receiver threads, 6 or 16 distributor threads: about 51,000 and 83,000 per second), and the server's CPU was about 60% busy in all these runs.
In a profile, signing took about 3% of the CPU time; the rest of the difference is building and sending the larger answers (SOA, two NSEC records and three signatures instead of one SOA record).

Cost of signing
---------------

OpenSSL 3.5 on this CPU signs about 61,000 ECDSA P-256 signatures per second on one core and about 310,000 on all 8 vCPUs (`openssl speed ecdsap256`).
Ed25519 is slower here: about 39,000 per second on one core.

PowerDNS keeps signatures in a signature cache, so a record set is signed once and the signature is reused.
To see the raw cost, the following runs used the bind backend (all zones in memory), one signed zone with 10,000 names and the same load, and `max-signature-cache-entries=1`, which makes almost every answer need a new signature.
These bind-backend runs used an earlier build of this fork that already had the ALIAS target cache; the later changes do not touch these code paths.
Each number is the mean of 2 runs.

| Query, bind backend, packet cache off | signature cache on | signature cache off |
|-------|----------:|----------:|
| unsigned zone, static A | 190,260 | |
| signed zone, static A | 178,436 | 122,550 |
| signed zone, apex ALIAS | 186,969 | 121,360 |

With the signature cache on, a signed answer cost about 4 µs of CPU more than an unsigned one (28.8 against 25.0 µs per answer), and the server made about 670 signatures per second.
Without it, signing cost about 35 µs per answer.

The signatures of synthesized ALIAS records use the ALIAS TTL as the original TTL, so the signature cache can be reused while the TTL of the cached answer counts down.
A flood of one ALIAS name needed 2 signatures per second.

How a zone proves that names do not exist matters for floods of random names (bind backend, same earlier build, mean of 2 runs; upstream and the fork were within 3% of each other):

| Flood of random names, bind backend | queries/s | CPU µs per answer | new signatures/s |
|-------|----------:|---------:|---------:|
| unsigned zone | 182,552 | 29.5 | 0 |
| NSEC | 152,125 | 49.2 | 228 |
| NSEC3 | 101,892 | 74.6 | 2,609 |
| NSEC3 narrow | 50,124 | 110.7 | 50,441 |

With NSEC3 narrow, every random name needs a new signature, and signing limits the rate.
Use NSEC, the default of `pdnsutil secure-zone`, or NSEC3 without narrow for zones that can be flooded.
The NSEC interval cache covers NSEC only.

Slow resolver and latency
-------------------------

Earlier builds of this fork resolved the ALIAS target for every signed ALIAS answer in the query thread.
With 2 ms of delay added to every answer of the resolver (dnsdist `DelayAction`, bind backend), that build answered 14,408 signed ALIAS queries per second, and upstream 1,194.
With the ALIAS target cache, this fork answered 191,254.

At a fixed 20,000 queries per second (bind backend), the average latency was 0.17 to 0.27 ms for signed static, signed ALIAS, NSEC and NSEC3 narrow answers in all builds, with no lost queries.

Correctness checks
------------------

- `regression-tests.auth-py/test_ALIAS.py` (17 tests, run with and without `alias-cache-unsigned`) and `test_NSECCache.py` (3 tests) pass.
- Unbound, as a validating resolver with a trust anchor for each zone, validated signed ALIAS answers, CNAMEs to ALIAS names, NODATA answers and NXDOMAIN answers for random names, for NSEC, NSEC3 and NSEC3 narrow zones on the bind backend, and for 20 signed zones on gmysql (160 queries, all with the AD flag). Upstream 5.0.11 answers produced SERVFAIL for every ALIAS name.
- On gmysql, the NSEC records for 3,500 queries (random names in signed zones, and NODATA at static and ALIAS names) were the same with the NSEC interval cache on and off. The cache built 3,917 NSEC records during the runs with it on.

Limits of these measurements
----------------------------

- The 20,000 test zones fit in the database's memory. With more zones, more queries reach the disk, in both builds.
- The resolver for ALIAS targets ran on the same server and answered from its cache. On a miss of the ALIAS target cache, the query thread waits for the resolver.
- All rates are for one PowerDNS instance on one server; they show how the builds compare, not the capacity of a production system.
- Two runs of the same build and query differed by up to 16%, and by 21% for the flood spread over 10,000 signed zones. Upstream's ALIAS runs, which lost most of their queries, varied more.
