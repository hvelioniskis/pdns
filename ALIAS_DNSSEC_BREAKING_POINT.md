Where it breaks: load limits of this fork, old-fork and upstream
================================================================

[ALIAS_DNSSEC_PERFORMANCE.md](ALIAS_DNSSEC_PERFORMANCE.md) compares how fast three builds of PowerDNS Authoritative answer when every answer is in pdns's caches.
This document looks for the rate at which each build starts to lose queries, what limits it there, and what happens above that rate.
The builds, zones, backends and settings are the ones described in that document.
"Old-fork" is the private 5.0.4-based build that the production deployment ran before this fork; "this fork" is release 5 unless release 6 is named.

Summary
-------

- The cached-answer rates are a best case. In the production deployment this fork was built for, 37% to 57% of pdns's query-cache lookups miss, and one DNS query causes 1.2 to 1.9 backend queries. There, MySQL sets the limit.
- With answers cached and cache entries refreshing as they do in production, every build on an 8-vCPU server starts to lose queries between 110,000 and 185,000 queries per second, well below its peak of 250,000 to 280,000. With DNSSEC enabled in the backend, the cause is in upstream code: the threads that refresh a zone's DNSSEC keys wait for a lock that the readers of all other zones keep busy. Release 6 of this fork splits that lock; with it, loss at 130,000 queries per second fell from 0.5%-1.1% to 0%-0.3%.
- Old-fork's ALIAS answers slow down from about 78,000 queries per second (p99 over 100 ms) and are lost from about 98,000. This fork's ALIAS answers behave like its other answers.
- A flood of random names against one signed zone on gmysql: old-fork answers without loss up to 8,000 queries per second on 8 vCPUs and 13,200 on 32 vCPUs. This fork: 27,600 and 48,500, about what an unsigned zone takes (29,000 and 45,000).
- For traffic that misses the caches, the limit is the number of MySQL queries that pdns's worker threads can run: about 90,000 per second for one instance on a 32-vCPU server. More worker threads and MySQL's one-thread-per-connection mode raised the flood limit from 50,000 to 79,000 answers per second, at which point the server's CPUs were busy.
- Above its limit, every build drops the queries it cannot handle and keeps answering at about its peak rate. None returned SERVFAIL or exited. After a flood, each build answered without loss again within 3 seconds; after an overload of cached answers, the builds still lost up to 3% in the next 10 seconds.

Why the cached rates are not the limit
--------------------------------------

Measured over 30 minutes on the production edges this fork was built for:

| | |
|---|---|
| Query-cache lookups that miss | 37% to 57%, depending on the instance |
| Backend queries per DNS query | 1.2 to 1.9 |
| Packet-cache hit rate | 1.9% |
| Queries with the DO bit | 87% |
| Edge servers | most have 64 cores, some 48 or 16 |
| Threads per instance | 4 receiver threads, each with 8 distributor (worker) threads |
| Busiest edge | about 19,000 queries per second over all its instances |
| Median CPU use of an edge | 9% |

A load balancer with its own packet cache sits in front of pdns, so the queries that reach pdns are mostly for names that are not asked often.
The limits that matter are therefore the ones for traffic that needs the backend, and for floods of names that were never asked before.

Method
------

The comparison document uses a closed-loop load, which slows down when the server does.
Real clients do not, so these tests offer a fixed rate:

```
dnsperf -s <server> -d <queries> -l 10 -t 1 -c 128 -T 16 -q <1.5 x rate> -Q <rate> -D -E 8:00011800cb0071 -O latency-histogram
```

For each build and query type, the rate starts at half of the closed-loop rate and rises in steps to twice that rate, 10 seconds per step, followed by one step at half rate to see whether the server has recovered.
A query counts as lost when no answer arrives within 1 second.

- **Healthy up to**: the highest rate with at most 0.1% lost and a 99th-percentile latency of at most 20 ms, with every lower step also healthy.
- **Loss-free up to**: the same with only the loss condition.
- **Peak**: the most answers per second at any step.

Before each ramp on gmysql, every name was queried twice over 60 seconds at a low rate.
This spreads the expiry of the 60-second query cache and the 30-second DNSSEC key cache over time, as in production.
A fast warm-up caches every name in the same second; all entries then expire together, which hides the refresh cost for most of the test and concentrates it in a few steps.

Around every step the test read the server's CPU time per pdns thread and for MySQL, the kernel's UDP counters, the network interface counters and pdns's own counters.

Cached answers with normal cache refreshing
-------------------------------------------

gmysql, 8 vCPUs. In these runs the lowest step was half the closed-loop rate, so "below" means the first step already failed the condition.

| Query | Build | Healthy up to | Loss-free up to | First step with loss | Peak answers/s |
|---|---|---:|---:|---|---:|
| ALIAS, signed zone | old-fork | 55,570 | 98,111 | 98,556: 48.6% lost | 117,543 |
| ALIAS, signed zone | this fork | below 132,032 | 132,032 | 184,860: 2.6% lost, p99 102 ms | 250,036 |
| static A, signed zone | old-fork | below 134,866 | 134,866 | 188,812: 2.2% lost, p99 94 ms | 273,162 |
| static A, signed zone | this fork | below 135,040 | 135,040 | 188,698: 3.7% lost, p99 109 ms | 263,500 |
| NODATA, signed zone | old-fork | 17,463 | 20,219 | 21,365: 4.7% lost | 21,320 |
| NODATA, signed zone | this fork | below 103,183 | 103,183 | 143,981: 2.4% lost, p99 135 ms | 178,439 |
| ALIAS, unsigned zone, `gmysql-dnssec=no` | old-fork | 53,892 | 104,711 | 102,721: 56.1% lost | 108,753 |
| ALIAS, unsigned zone, `gmysql-dnssec=no` | this fork | 124,310 | 124,310 | 174,046: 0.5% lost, p99 54 ms | 255,530 |
| static A, unsigned zone, `gmysql-dnssec=no` | old-fork | 132,385 | 132,385 | 185,335: 0.4% lost, p99 47 ms | 279,708 |
| static A, unsigned zone, `gmysql-dnssec=no` | this fork | 129,717 | 129,717 | 181,547: 0.1% lost, p99 41 ms | 276,773 |

Two things stand out.

Static answers lose queries from about 185,000 per second in old-fork and in this fork alike, with the server's CPUs 75% to 85% busy.
The loss is larger with `gmysql-dnssec=yes` (2% to 4%) than with `gmysql-dnssec=no` (0.1% to 0.5%).

Old-fork's ALIAS answers get slow long before they are lost.
The steps for ALIAS in a signed zone:

| Offered q/s | old-fork: answered | lost % | p99 ms | | Offered q/s | this fork: answered | lost % | p99 ms |
|---:|---:|---:|---:|---|---:|---:|---:|---:|
| 55,570 | 55,570 | 0.00 | 1 | | 132,032 | 132,032 | 0.00 | 32 |
| 77,748 | 77,748 | 0.00 | 109 | | 184,860 | 179,993 | 2.63 | 102 |
| 88,879 | 88,879 | 0.00 | 39 | | 211,268 | 199,809 | 5.42 | 113 |
| 98,111 | 98,111 | 0.00 | 541 | | 237,677 | 227,043 | 4.47 | 104 |
| 98,556 | 50,682 | 48.58 | 999 | | 250,876 | 234,521 | 6.52 | 111 |
| 110,052 | 109,628 | 0.39 | 557 | | 263,785 | 230,630 | 12.57 | 135 |
| 123,629 | 106,637 | 13.75 | 983 | | 288,654 | 229,532 | 20.48 | 197 |
| 154,003 | 72,340 | 53.03 | 999 | | 314,262 | 250,036 | 20.44 | 197 |
| 204,965 | 111,447 | 45.63 | 1016 | | 419,688 | 191,692 | 54.33 | 242 |

Old-fork's loss comes and goes between steps (48.6% at 98,556, then 0.4% at 110,052): when its DNS proxy falls behind, the kernel drops queries from the full socket buffer in bursts.

### What a synchronized cache hides

In a first run, the warm-up cached all 10,000 names within 3 seconds.
For this fork's unsigned ALIAS answers on gmysql with `gmysql-dnssec=no`:

| Offered q/s | Lost % | p99 ms | What the caches were doing |
|---:|---:|---:|---|
| 179,945 | 0.00 | 12 | nothing to refresh |
| 205,651 | 0.01 | 27 | nothing to refresh |
| 231,199 | 0.02 | 35 | nothing to refresh |
| 244,210 | 11.65 | 180 | all 10,000 entries expired in this step |
| 256,963 | 3.64 | 104 | nothing to refresh |

With nothing to refresh, the server was loss-free up to 231,000 queries per second.
With entries expiring spread out, the same build lost 0.5% at 174,000.
So the loss does not come from the answers themselves but from the refreshes that happen between them.
A few hundred database lookups per second, 0.3% of the queries, were enough.

The cause: one lock around the DNSSEC key cache
-----------------------------------------------

The server's CPUs were not fully busy, the kernel dropped nothing, and MySQL used a quarter of a core.
pdns itself dropped the queries: a receiver thread drops new queries when more than `overload-queue-length` (2,000) are waiting for its worker threads.

A trace of the system calls in pdns at 150,000 queries per second, over 8 seconds, showed:

- 1 call to MySQL that took longer than 20 ms;
- 740 waits of 25 to 32 ms on one lock, `DNSSECKeeper::s_keycache`, and more on `DNSSECKeeper::s_metacache` next to it.

Upstream keeps the DNSSEC keys of all zones in one cache behind one read-write lock, and the zone metadata in another.
Every query takes the read side of both, several times.
A worker thread that finds a zone's entry expired fetches it from the backend and then needs the write side.
With tens of thousands of readers per second, the writers wait: a writer gets the lock only when no reader holds it, and other writers queue behind it.
While a worker waits, the queries handed to it pile up, until the receiver thread passes its limit and drops queries.
The busier the server, the longer the writers wait, so the loss grows with the rate.

With `gmysql-dnssec=no` pdns does not refresh DNSSEC keys, and that configuration lost less: 0.1% to 0.5% at the first step with loss, against 2% to 4%.
What causes its remaining loss was not traced.

Things that did not help (this fork, ALIAS in a signed zone, 8 vCPUs):

| Change | Lost at 150,000 q/s | Lost at 200,000 q/s | Same server without the change |
|---|---|---|---|
| MySQL at real-time priority | 1.9% to 2.4% | 8.0% to 11.0% | 1.7% to 3.1% and 7.5% to 12.2% |
| 4 receiver threads with 2 workers each, instead of 8 | 0.0% to 0.7% | 2.8% to 4.0% | 0.6% and 3.6% to 4.9% |
| 2 receiver threads with 3 workers each | 11% to 13% | about 20% | 0.6% and 3.6% to 4.9% |

The two experiments ran on two servers of the same type, which lost different amounts without any change.

### The fix in release 6

Release 6 splits each of the two caches into 256 shards by zone name, so a refresh waits only for the lookups of zones in the same shard.
A metadata lookup also copies the one value it needs instead of the zone's whole metadata map while it holds the lock.

Release 5 and release 6 on a 32-vCPU server, with pdns, MySQL and the resolver confined to 8 CPUs, ALIAS in a signed zone, caches refreshing:

| Offered q/s | Release 5: lost % | Release 5: p99 ms | Release 6: lost % | Release 6: p99 ms |
|---:|---|---|---|---|
| 110,000 | 0.00 to 0.14 | 28 to 65 | 0.00 to 0.01 | 9 to 20 |
| 130,000 | 0.49 to 1.06 | 74 to 92 | 0.00 to 0.27 | 16 to 61 |
| 145,000 | 1.33 to 1.59 | 102 to 121 | 0.01 to 0.52 | 45 to 139 |

Each cell is the range over 3 or 4 runs of 10 seconds.
On average, release 6 lost 0.09% at 130,000 queries per second where release 5 lost 0.79%.
Its answers were the same as release 5's for 1,440 queries, each sent twice, and Unbound validated them.

The test network could not deliver more than about 150,000 queries per second to this server, so the rates above that were not measured with release 6.

Floods of random names
----------------------

Every query in such a flood asks for a name that does not exist and was never asked before, so no cache has it.
gmysql, `gmysql-dnssec=yes`, rates in queries per second.

| Server | Zone | Build | Healthy up to | Loss-free up to | Peak answers/s | At twice the peak rate |
|---|---|---|---:|---:|---:|---|
| 8 vCPUs | signed | old-fork | 6,854 | 7,951 | 7,951 | 15,583 offered, 5,130 answered |
| 8 vCPUs | signed | this fork | 24,228 | 27,575 | 32,745 | 66,618 offered, 28,569 answered |
| 8 vCPUs | unsigned | old-fork | 25,730 | 29,175 | 35,102 | 71,073 offered, 32,561 answered |
| 8 vCPUs | unsigned | this fork | 26,547 | 29,859 | 34,168 | 73,185 offered, 28,659 answered |
| 32 vCPUs | signed | old-fork | 7,765 | 13,203 | 15,592 | 29,481 offered, 15,417 answered |
| 32 vCPUs | signed | this fork | 28,667 | 48,507 | 51,310 | 112,573 offered, 51,310 answered |
| 32 vCPUs | unsigned | old-fork | 31,977 | 44,763 | 57,158 | 125,805 offered, 57,139 answered |
| 32 vCPUs | unsigned | this fork | 32,176 | 45,042 | 57,547 | 126,681 offered, 57,380 answered |

In old-fork and upstream, a signed zone takes about a quarter of the flood that an unsigned zone takes.
In this fork it takes about the same.
Upstream behaved like old-fork in the closed-loop runs: 15,745 answers per second for the signed zone on 32 vCPUs, against 15,535 for old-fork and 57,338 for this fork.

In these floods MySQL is what is busy: 3.3 to 3.9 cores on the 8-vCPU server, where its thread pool has 4 thread groups.
Old-fork and upstream run about 7 MySQL queries per answer in a signed zone, most of them for the names before and after the queried name. This fork runs about 2.

On LMDB with one signed zone, on 8 vCPUs, old-fork was loss-free up to 50,418 queries per second and this fork up to 46,334, both with a peak of about 52,500.

The limit for traffic that needs the backend
--------------------------------------------

Each worker thread runs one backend query at a time and waits for the answer.
An instance with 4 receiver threads and 8 workers each therefore has at most 32 MySQL queries in flight.
In the flood on one signed zone on the 32-vCPU server, this fork ran about 1.8 MySQL queries per answer and MySQL served about 90,000 queries per second, with the server's CPUs 67% busy.

Two settings change how many queries can be in flight: `distributor-threads`, and MySQL's `thread_handling`.
Release 6, flood on one signed zone, 32 vCPUs:

| MySQL thread handling | pdns workers | Highest tested rate without loss (p99) | Peak answers/s | MySQL queries/s at peak | Server CPU at peak |
|---|---|---|---:|---:|---:|
| pool-of-threads, 16 groups | 4 x 8 | 40,000 (26 ms) | 50,337 | 89,992 | 67% |
| pool-of-threads, 16 groups | 4 x 16 | 60,000 (58 ms) | 62,209 | 112,550 | 75% |
| pool-of-threads, 16 groups | 4 x 32 | 60,000 (160 ms) | 70,477 | 126,970 | 80% |
| one-thread-per-connection | 4 x 8 | 60,000 (34 ms) | 75,739 | 138,371 | 86% |
| one-thread-per-connection | 4 x 16 | 80,000 (172 ms) | 79,448 | 155,818 | 95% |
| one-thread-per-connection | 4 x 32 | 60,000 (2 ms) | 79,488 | 142,739 | 89% |

The tested rates were 40,000, 60,000, 80,000, 110,000 and 140,000.
With one-thread-per-connection and 16 or 32 workers per receiver thread, the p99 at 60,000 was 2 ms. At 80,000 the server lost at most 0.12%, but the p99 was 170 to 270 ms.
At about 79,000 answers per second the server's CPUs were the limit.

An estimate for traffic like production's follows from this.
At 1.2 to 1.9 backend queries per DNS query, 90,000 MySQL queries per second is roughly 50,000 to 75,000 DNS queries per second for one instance on this server.
With DNSSEC, the lookups of keys and metadata for zones that were not asked recently come on top, so the real figure is lower.
This was not measured directly; see "Limits of this study".

Above the limit
---------------

In every ramp, on both backends and both server sizes:

- pdns dropped the queries it could not take and kept answering at about its peak rate. At twice the peak rate, the fast paths still answered 190,000 to 250,000 queries per second on 8 vCPUs.
- No build returned SERVFAIL, and no pdns process exited.
- At half rate, 3 seconds after the last overload step, every build answered without loss in the flood tests, and so did old-fork's ALIAS and signed NODATA answers. The fast cached answers still lost 0.5% to 3.4% in that step, although the same rate had been loss-free before the overload. That fits a backlog of cache refreshes after the overload, but it was not traced.

Two moments are worse than steady state:

- **Cold start.** A just-started instance of this fork that was offered 50,000 queries per second for 10,000 signed zones dropped 28,700 of the first 150,000 queries, while it fetched every zone's keys and signed every answer for the first time.
- **Many entries expiring together.** See the table under "What a synchronized cache hides": 11.7% lost in the step in which all 10,000 names expired, between steps with 0.02% and 3.6%.

Cached answers on 32 vCPUs
--------------------------

On the 32-vCPU server the test network delivered at most about 150,000 queries per second per network interface, so the limit for cached answers could not be reached there.
Up to that rate, with a mix of ALIAS, CNAME and static names in signed zones and caches refreshing:

| Offered q/s | Release 5: lost %, p99 | Release 6: lost %, p99 |
|---:|---|---|
| 79,000 | 0.00, 28 ms | 0.00, 5 ms |
| 110,000 | 0.07, 7 ms | 0.05, 8 ms |
| 134,000 | 0.06, 37 ms | 0.13, 8 ms |

Limits of this study
--------------------

- One PowerDNS instance was tested. The production edges run many instances on one server, which share MySQL and the CPUs.
- 20,000 zones fit in the database's memory and in every cache. With millions of zones, more queries need the backend.
- The estimate for traffic like production's comes from the flood runs. An attempt to measure it with 2-second cache lifetimes failed: all entries expired together every 2 seconds, which made the server lose queries at every rate and says nothing about caches that expire spread out.
- The ramps have steps of 5% to 30% of the rate, and each step is one 10-second run. The "up to" rates are the highest step that passed, not an exact threshold.
- The 32-vCPU results above 150,000 queries per second are missing because of the test network. A second path over the servers' public interfaces gave unreliable results and was not used.
- NSEC3 zones were not ramped. The NSEC interval cache does not cover them.
- The resolver for ALIAS targets ran on the same server and answered from its cache.
