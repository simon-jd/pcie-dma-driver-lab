# QEMU DMA model checksum performance

Six pairs of KVM boots showed **27.4% higher median paired throughput**
for batched 64 KiB commands at queue depth eight. Guest P99 fell from
129.35 to 100.92 µs. The guest measures submission through completion read,
including queueing, mapping and emulated DMA. The client validates every
completion. These results describe one QEMU model on one host. No
physical PCIe device was involved.

On the host CPU, the same change increased isolated SSE4.2 CRC32C
throughput from 8.79 to 14.48 GiB/s at 64 KiB and reduced P99 by 25.3%.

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
each of the release and sanitized QEMU builds.

## Guest validation

Nine of ten
[guest configurations](results/checksum/checks.json) passed 13/13 KUnit
checks and 37/37 client cases each. Coverage includes KVM and TCG with
and without a strict IOMMU, KASAN, KCSAN, sanitized QEMU on KVM and
all four IOThread configurations. Both local attempts at TCG + ASan
were interrupted for cooling. Neither attempt counts toward the totals.

The checks include resets, bad DMA, overlap rejection and device removal.
Every completed boot drained command, page pin, mapping and destination-range
counts to zero. The [hosted verification](https://github.com/simon-jd/pcie-dma-driver-lab/actions/runs/50551204121)
independently passed both qtest suites and the strict-IOMMU KASAN guest
under TCG with release QEMU.

The [independent TCG + ASan run](https://github.com/simon-jd/pcie-dma-driver-lab/actions/runs/50551219196)
**failed** with a strict IOMMU. Its [guest log excerpt and artifact digest](results/checksum/hosted-tcg-asan.json)
show 13 KUnit passes and 35 client passes. The final successful case
unwound 22 submit and 402 probe allocation failures. QMP accepted
`device_del kdc1`, but [the orderly removal check](https://github.com/simon-jd/pcie-dma-driver-lab/blob/a784c3a4a7a4e44ac2f99ccecb6095f6326134dd/tests/kdc_test.c#L2467)
did not see PCI address `0000:02:00.0` disappear from sysfs within its
20-second deadline. Surprise removal was never reached. Zero DMA API
errors and zero final resource counts do not resolve the missed deadline.
The existing evidence cannot distinguish a late removal from a stalled one.

The [serial control](https://github.com/simon-jd/pcie-dma-driver-lab/actions/runs/50555703472)
on a different hosted VM passed all 37 cases. The
[control log](results/checksum/serial-tcg-asan.json) and candidate log
have matching kernel and guest client SHA-256 hashes. The serial run
completed orderly removal in 7.24 s. The environments differed before
the test client started (guest clock 235.26 vs 493.56 s). Fault injection
took 517.44 vs 1,054.57 s, with 25 vs 22 submit faults and 402 probe
faults each. These separate runs cannot isolate a model effect.

In this case [workers issue at most 4,000 bytes per request](https://github.com/simon-jd/pcie-dma-driver-lab/blob/a784c3a4a7a4e44ac2f99ccecb6095f6326134dd/tests/kdc_test.c#L2335-L2338).
Staged and held requests are 100 and 3,000 bytes. The [four-lane loop](qemu/kdc_dma.c#L200)
requires 4,096 bytes in a single command, so the removal requests cannot
execute that loop. This leaves possible effects from earlier commands,
device layout, VM scheduling and driver teardown.

### Single-runner control protocol

The [paired workflow](.github/workflows/tcg-asan-pair.yml) schedules one
serial-first comparison on one Ubuntu runner. It builds both ASan/UBSan
QEMU models before testing and reuses one original KASAN kernel and
client. It checks the kernel, client and initramfs hashes, keeps both raw
logs and records host elapsed and CPU time. Each model gets one full
strict-IOMMU suite with the original fail-fast behavior, 3,600-second
guest timeout and 20-second removal deadline. Either guest failure fails
the job. Neither result supersedes the independent failure above.

The [same-runner trial](https://github.com/simon-jd/pcie-dma-driver-lab/actions/runs/50558051260)
ran the serial model `ae9d1a71c0eaef1fd9f5c561b16881bd451ad320` first,
then `a784c3a4a7a4e44ac2f99ccecb6095f6326134dd`, on an Intel Xeon
6975P-C with Linux 7.0.0-1018-aws and GCC 13.3.0. The kernel, client
and initramfs hashes matched across both boots.

| Model | KUnit / client | Wall s | CPU s | Peak KiB | Fault injection s | Orderly removal s | Surprise removal s |
|---|---|---:|---:|---:|---:|---:|---:|
| Serial | 13/13 · 37/37 | 927.56 | 1,787.11 | 1,242,356 | 459.569 | 8.057 | 2.838 |
| Four | 13/13 · 37/37 | 921.21 | 1,715.06 | 1,242,344 | 455.523 | 8.945 | 2.894 |

GNU time measured host wall time, user plus system CPU time and maximum
resident size for the complete test command. The last three columns use
the guest's case timers. The serial and four-lane guests each unwound
29 submit failures, plus 401 and 402 probe failures respectively. Both
finished with zero DMA API errors and zero outstanding resources.
One fixed-order pair cannot estimate the probability of a removal timeout,
identify the cause of the earlier failure or establish a speed difference.
The KVM throughput analysis below uses a separate workload.

The [archive](results/checksum/tcg-asan-pair.zip) contains both console
logs, QEMU diagnostics, action records, timings and the original artifact
digest. Only the checkout and temporary socket prefixes in the two JSON
records were normalized. Recheck the outcomes locally, or launch a fresh
pair from a checkout with Actions access.

```bash
python3 -B bench/checksum/audit_pair.py
gh workflow run tcg-asan-pair.yml --ref main
```

The [manual workflow](.github/workflows/tcg-asan.yml) runs this
configuration on Ubuntu 24.04. The `serial` control (`ae9d1a7`) and `four`
candidate (`a784c3a`) freeze the same original guest checks, kernel, build
flags and deadlines. The local guest checks also used the original client.
Use `current` to test the dispatch revision with the diagnostics below.

### Removal diagnostics added after the comparison

The original polling helper interpreted every failed `stat` as a removal.
On a timeout it printed the last value of `errno`, which can survive an
unrelated successful call. The hosted failure occurred on the timeout
path. A separate host regression reproduced false success on `EACCES`.

The guest test now requires `ENOENT` before the same 20-second deadline.
It retries `EINTR` at the original 10 ms polling interval and reports other
errors directly. After a timeout it logs the elapsed time, last positive
sample and a snapshot of the PCI function and driver paths. A late
disappearance cannot turn a timeout into a pass. Only the test client
changed. The model, driver and timed benchmark client are unchanged.

The [stricter client on release QEMU](https://github.com/simon-jd/pcie-dma-driver-lab/actions/runs/50555988216)
passed 13 KUnit checks and all 37 client cases under TCG with a strict
IOMMU. That run also passed 42 qtests on each QEMU build.

Run the [host regression](tests/pci_wait_test.c) on Linux with GCC. A
simulated clock covers both deadline boundaries, a system call that spans
the deadline, stale error state, interrupted polling and lookup errors.

```bash
d=$(mktemp -d)
gcc -O2 -Wall -Wextra -Werror -pthread -Iinclude tests/pci_wait_test.c -o "$d/pci-wait"
"$d/pci-wait"
```

To reproduce the matrix on Linux with access to KVM and the
[build dependencies](README.md#build-and-test-linux-x86-64), run the following.

```bash
python3 scripts/build_qemu.py --jobs 4
python3 scripts/fetch_kernel.py
python3 scripts/build_kernel.py --variant kasan --jobs 4
python3 scripts/build_kernel.py --variant kcsan --jobs 4
python3 scripts/run_matrix.py --name checksum-validation
```

## Guest comparison and acceptance

The guest builds use `ae9d1a71c0eaef1fd9f5c561b16881bd451ad320` and
`56c8d976be4e968c5b62c4a66e636a0bf959a860`. They have the same model
sources as the original and final host tests respectively, with an identical
client reporting P95, P99.9, maximum and sample count after each timed window.
Both snapshots use the same verified Linux 6.12.41 timing kernel and client
binaries, QEMU 10.2.1, three vCPUs and the default main-loop device.

### Earlier sessions with no usable pairs

A [pilot pair](results/checksum/rejected.jsonl.gz) pinned the vCPUs to
22, 23, 24 and the main loop to 25. Every one of the 160 one-second
windows, including retries, exceeded at least one unchanged interference
threshold (1,500 ms of foreign CPU or 25 ms of runnable QEMU wait per second).
The median QEMU wait was 563 ms/s. Both clients exited cleanly. The pilot
provides no usable guest throughput estimate.

In the [follow-up run](results/checksum/guest.jsonl.gz), the main guest
worker ran on CPU 24, the main loop on 25, and the two secondary vCPUs on
8 and 10. The same interference limits rejected 318 of 319 complete windows
across two pairs. Median foreign CPU was 3,311 ms/s and median runnable
QEMU wait was 227 ms/s. The one accepted 4 KiB, depth-one candidate window
had no accepted baseline counterpart. The third pair stopped partway through
its first boot when host temperature reached the cooling threshold. The
incomplete boot had no finalized window records. The remaining planned boots
were canceled. No threshold was loosened.

Across those 479 recorded windows, 28,042,103
completions had zero reported ID, status, length or checksum errors. This
supports correctness under load. Timing data from the rejected windows
cannot establish a guest performance change.

### Independent six-pair KVM session

After competing workloads finished, the same CPU assignments and
interference limits as the follow-up run admitted 240 of
[246 recorded windows](results/checksum/paired/windows.jsonl.gz).
Five failed the foreign CPU limit and one failed the QEMU wait limit.
The harness retried those windows. The [session record](results/checksum/paired/summary-boots.json)
lists all twelve boot outcomes, binary hashes, pinning and thresholds.
Package samples ranged from 56 to 92 °C with no increase in the host
throttle counter. All 38,558,292 completions had individual latency
samples and zero reported validation errors. The accepted windows
accounted for 37,652,474 completions.

Each pair ran the serial model first and the four-lane model second,
with CPU 24 hosting the main guest worker, 8 and 10 the other vCPUs and
25 the QEMU main loop. The VM used Q35, 2 GiB RAM, four device queues
and no IOMMU. Each test used one queue with zero-copy requests. Each boot
ran five accepted windows per workload, each with a 150 ms warmup, a
one-second measurement and a drain. The guest checked ID, status, length
and CRC. The previous sessions contribute no samples here.

The table shows medians over six boots per model. Each boot contributes
the median of its five windows. Rates are thousands of commands per
second with sample standard deviations in parentheses. The latency columns are in µs. CPU is total QEMU thread
time in µs per command.

| Size and depth | Model | kcmd/s (SD) | P50 | P95 | P99 | P99.9 | CPU |
|---|---|---:|---:|---:|---:|---:|---:|
| 4 KiB × 1 | Serial | 81.077 (0.258) | 11.495 | 23.032 | 24.335 | 28.474 | 19.515 |
| 4 KiB × 1 | Four | 82.389 (0.619) | 11.319 | 22.842 | 24.186 | 28.529 | 19.114 |
| 4 KiB × 32 batched | Serial | 412.841 (1.332) | 66.689 | 75.881 | 78.748 | 89.084 | 3.587 |
| 4 KiB × 32 batched | Four | 450.038 (2.533) | 60.247 | 69.501 | 72.576 | 82.487 | 3.183 |
| 64 KiB × 1 | Serial | 40.108 (0.637) | 24.015 | 35.637 | 37.186 | 41.659 | 42.456 |
| 64 KiB × 1 | Four | 45.577 (0.261) | 21.039 | 32.630 | 34.105 | 38.719 | 36.512 |
| 64 KiB × 8 batched | Serial | 66.374 (1.758) | 113.584 | 124.844 | 129.350 | 143.857 | 26.461 |
| 64 KiB × 8 batched | Four | 85.484 (2.607) | 86.941 | 97.733 | 100.922 | 117.826 | 19.849 |

Calculating throughput ratios within each pair before taking the median
gives **+1.8%, +9.0%, +13.8% and +27.4%** in table order. Every workload
won all six throughput comparisons (exact two-sided sign test p = 0.03125
per workload). Both 64 KiB targets cleared the pre-existing rule of five
wins in six pairs and no workload had a new median below its baseline
minimum. The fixed boot order leaves possible order effects.

At 64 KiB depth eight the paired throughput ratios ranged from 1.231 to
1.325. Comparing the separate medians in the table gives +28.8% throughput,
−22.0% P99 and −25.0% CPU per command. Main-loop CPU fell from 11.369 to
8.071 µs and vCPU time from 15.072 to 11.763 µs per command. The guest
still pays for VM exits (0.496 to 0.489 per command) and completion
handling. At 4 KiB depth one, P99 improved in only five pairs
(p = 0.21875) and P99.9 rose slightly. The median of per-boot maximum
latency estimates at 4 KiB depth 32 rose from 190 to 242 µs (four of six
pairs, p = 0.6875).

## Reproduce the guest comparison

The following command builds isolated snapshots and runs six pairs of
the full CRC plan. It requires KVM access and the build dependencies in the
[README](README.md). The default affinity matches the six-pair session.
Override `ALLOWED`, `VCPUS`, `MAIN_CPU` and `WATCH_CPUS` together on other
hosts.

```bash
bash bench/checksum/guest.sh checksum-boots
python3 bench/checksum/summarize.py checksum-boots/windows.jsonl
```

To audit the archived session without rebuilding QEMU, use a scratch
directory for the generated paired comparison. The final command shows
the earlier sessions with their original acceptance flags.

```bash
d=$(mktemp -d)
cp results/checksum/paired/windows.jsonl.gz results/checksum/paired/summary-boots.json "$d/"
python3 bench/checksum/summarize.py "$d/windows.jsonl.gz"
python3 scripts/bench_compare.py "$d" --base serial --new four --config noiommu --target zc64k-qd1,zc64k-qd8-batch
python3 bench/checksum/summarize.py results/checksum/rejected.jsonl.gz results/checksum/guest.jsonl.gz
```
