# QEMU DMA model checksum performance

The x86-64 SSE4.2 checksum path now processes **14.48 GiB/s at 64 KiB**,
up from 8.79 GiB/s, with a 25.3% reduction in P99. These measurements cover
the model's CRC32C computation on a host CPU. The full DMA path also includes
guest mapping, queueing, PCI transactions, data copies and completion delivery.
Guest measurements and their acceptance criteria are separate below.

| Revision | Commit |
|---|---|
| Original x86 model | `32bb3b65fd018cf24133af2b2bc1328c8dd767da` |
| Four independent lanes | `af6f17c781c9a5167cc3240b0b530c794fd1640c` |
| Four lanes with ordered prefetch | `84b9332d0e8bfe473989ccb8cdf08ce233ced81e` |

## Paired host measurements

[Raw data](results/checksum/final.jsonl) includes eight alternating AB/BA
pairs at each size. Each entry below is a median of per-run values. Figures
in parentheses are sample standard deviations. Both throughput and P99
improved in all eight pairs at both sizes (exact two-sided sign test
p = 0.0078 per measure). The host was shared and busy. All runs are included.

| Metric | 4 KiB original | 4 KiB final | 64 KiB original | 64 KiB final |
|---|---:|---:|---:|---:|
| GiB/s | 6.776 (1.080) | 10.662 (0.915) | 8.789 (1.985) | 14.475 (2.410) |
| Throughput change | | +57.4% | | +64.7% |
| P50 µs | 0.506 | 0.287 | 6.671 | 3.890 |
| P95 µs | 0.791 | 0.592 | 8.435 | 6.223 |
| P99 µs | 0.945 | 0.717 | 10.149 | 7.577 |
| P99.9 µs | 2.137 | 1.768 | 14.995 | 11.147 |
| Maximum µs | 10.157 | 9.228 | 23.142 | 19.009 |
| CPU µs/checksum | 0.563 | 0.358 | 6.945 | 4.217 |
| Process high-water KiB | 21,868 | 21,868 | 21,868 | 21,868 |

A scalar dependency chain fed every 64-bit CRC instruction with the previous
instruction's result. Timing the device function inside the loop accounted for
96.1% of the baseline 4 KiB window and 99.6% of the 64 KiB window, including
timer overhead. These are fractions of the isolated checksum workload.

1. The first hypothesis was that four independent accumulators would hide
   that dependency. Three lanes start from zero and one from the original
   seed. A 512-byte per-device table advances a raw CRC by one zero-filled
   1 KiB slice, allowing the four results to be combined in byte order with
   one inversion at the end. [The first experiment](results/checksum/lanes.jsonl)
   improved median throughput, but 4 KiB P99 rose from 978 to 1,112 ns
   in a regression seen in all eight pairs. At 64 KiB P99 rose by 9.9%.
2. The next hypothesis was that walking four widely spaced slices exposed
   cache miss latency. Prefetching each page in address order before the
   four walks [lowered P99 versus lanes alone](results/checksum/prefetch.jsonl)
   from 1,232 to 788 ns at 4 KiB and from 12,678 to 9,732 ns at 64 KiB.
   Both improvements held in all eight pairs. No cache miss counter was
   available to confirm that particular mechanism. The table above compares
   the original and final paths in a fresh session.

The table is initialized before queue startup. All queues read the same
immutable device table. The cost is extra prefetch instructions, a second
access to each cache line, and state per device. The remaining bytes below
a full page use the serial SSE4.2 loop. The existing portable path handles
non-SSE4.2 hosts and `hw-crc=off`. The final checksum region still uses
99.4% of the 64 KiB replay time. Reducing harness overhead alone could save
at most 0.6% there. Client-visible speed also depends on how much time the
other DMA operations consume.

## Reproduce the host comparison

The driver compiles the actual x86 block from each Git revision. Use a full
clone on Linux with SSE4.2, Python 3 and GCC. The reference system used CPU
24 (E-core) on an Intel Core i9-13900K, Ubuntu 26.04.1 LTS, Linux
7.0.0-48-generic and GCC 15.2.0 with
`-std=gnu11 -O2 -Wall -Wextra -Werror`. Use an available CPU on other hosts.

```bash
python3 bench/checksum/replay.py --cpu 24 --candidate 84b9332d0e8bfe473989ccb8cdf08ce233ced81e > replay.jsonl
python3 bench/checksum/summarize.py replay.jsonl
```

For the first experiment use the four-lane commit as `--candidate`. For the
second, use that commit as `--baseline` and keep the final candidate.
A fixed xorshift32 seed of 831 fills a 16 MiB pool. Every invocation selects
a new unaligned-capable source offset and a fresh seed. Each run separates
1,024 warmup, 16,384 timed and 1,024 cooldown commands per size. The timer
uses CLOCK_MONOTONIC. Latency arrays store nearest-rank P50, P95, P99,
P99.9 and max in nanoseconds. All checksum words, including those outside
the timed interval, must match byte for byte before a comparison succeeds.

An independent byte-at-a-time recurrence also checks every length up to
8 KiB, boundaries around every page through 256 KiB, 2,048 randomized
offset/length/seed triples and the standard check vector. Both revisions
passed this suite under ASan and UBSan. The model qtests passed 42/42 on
each of the release and sanitized QEMU builds. The guest tests with KASAN
on KVM and TCG each passed 37/37 cases with and without a strict IOMMU,
including resets, bad DMA, overlap rejection and device removal.

## Guest comparison and acceptance

The guest builds use `ae9d1a71c0eaef1fd9f5c561b16881bd451ad320` and
`56c8d976be4e968c5b62c4a66e636a0bf959a860`. They have the same model
sources as the original and final host tests respectively, with an identical
client reporting P95, P99.9, maximum and sample count after each timed window.
Both snapshots use the same verified Linux 6.12.41 timing kernel and client
binaries, QEMU 10.2.1, three vCPUs and the default main-loop device.

A [pilot pair](results/checksum/rejected.jsonl.gz) pinned the vCPUs to
22, 23, 24 and the main loop to 25. Every one of the 160 one-second
windows, including retries, exceeded at least one unchanged interference
threshold (1,500 ms of foreign CPU or 25 ms of runnable QEMU wait per second).
The median QEMU wait was 563 ms/s. Both clients exited cleanly. The pilot
provides no usable guest throughput estimate.

The following command builds isolated snapshots and runs six pairs of the
repository's full CRC plan. It requires KVM access and the build dependencies
in the [README](README.md). The fallback rerun moves vCPU 0 and the main
loop to CPUs 24 and 25, with secondary vCPUs on 8 and 10. Override
`ALLOWED`, `VCPUS`, `MAIN_CPU` and `WATCH_CPUS` together on other hosts.

```bash
bash bench/checksum/guest.sh checksum-boots
python3 bench/checksum/summarize.py checksum-boots/windows.jsonl
```

Each boot runs five repetitions of 4 and 64 KiB requests at depth one,
4 KiB batches at depth 32 and 64 KiB batches at depth eight. Each window
has a 150 ms warmup, a one-second measured phase and a drain. The guest
checks ID, status, length and CRC. The model never touches physical
hardware. Only paired boots with accepted windows count towards a guest
comparison.
