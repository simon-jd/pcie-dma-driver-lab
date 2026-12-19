// SPDX-License-Identifier: GPL-2.0-or-later
/* Include the actual standalone x86 checksum block from the target revision. */
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include "device.h"

enum { WARM = 1024, N = 16384, COOL = 1024, POOL = 16 << 20, MAX = 256 << 10 };
static uint8_t data[POOL];
static uint32_t output[WARM + N + COOL];
static uint64_t latency[N];
static uint32_t state = 831;

static uint32_t next_word(void)
{
    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    return state;
}

static uint64_t ns(clockid_t clock)
{
    struct timespec t;
    if (clock_gettime(clock, &t)) {
        abort();
    }
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

static int compare(const void *a, const void *b)
{
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return (x > y) - (x < y);
}

/* Independent byte recurrence for the full range of legal lengths and seeds. */
static uint32_t table[256];

static void init_reference(void)
{
    for (int i = 0; i < 256; i++) {
        uint32_t c = i;
        for (int j = 0; j < 8; j++) {
            c = (c >> 1) ^ ((c & 1) ? 0x82f63b78u : 0);
        }
        table[i] = c;
    }
}

static uint32_t reference(uint32_t c, const uint8_t *p, size_t len)
{
    while (len--) {
        c = table[(c ^ *p++) & 255] ^ (c >> 8);
    }
    return ~c;
}

#ifdef KDC_CRC_CHUNK
static KdcCrcShift shift;
#define CRC(c, p, n) kdc_crc32c_sse42(&shift, c, p, n)
#else
#define CRC(c, p, n) kdc_crc32c_sse42(c, p, n)
#endif

static void check(unsigned len, unsigned offset, uint32_t seed)
{
    const uint8_t *p = data + offset;
    if (CRC(seed, p, len) != reference(seed, p, len)) {
        fprintf(stderr, "checksum mismatch length=%u offset=%u seed=%u\n", len, offset, seed);
        abort();
    }
}

static void differential(void)
{
    init_reference();
    if (CRC(~0u, (const uint8_t *)"123456789", 9) != 0xe3069283u) {
        abort();
    }
    for (unsigned n = 0; n <= 8192; ++n) {
        check(n, n % 64, next_word());
    }
    for (unsigned n = 4096; n <= MAX; n += 4096) {
        for (unsigned i = n - 9; i <= n + 9 && i <= MAX; ++i) {
            check(i, i % 64, i & 1 ? ~0u : 0u);
        }
    }
    for (int i = 0; i < 2048; ++i) {
        unsigned n = 1 + next_word() % MAX;
        unsigned offset = next_word() % (POOL - MAX);
        check(n, offset, next_word());
    }
}

int main(int argc, char **argv)
{
    if (argc != 3 || !__builtin_cpu_supports("sse4.2")) {
        return 2;
    }
    unsigned length = atoi(argv[1]);
    if (length > MAX) {
        return 2;
    }
    for (int i = 0; i < POOL; ++i) {
        data[i] = next_word();
    }
#ifdef KDC_CRC_CHUNK
    kdc_crc32c_init_shift(&shift);
#endif
    if (!length) {
        differential();
        return 0;
    }

    uint64_t start = 0, elapsed = 0, cpu = 0, spent = 0;
    for (int i = 0; i < WARM + N + COOL; ++i) {
        if (i == WARM) {
            cpu = ns(CLOCK_PROCESS_CPUTIME_ID);
            start = ns(CLOCK_MONOTONIC);
        }
        const uint8_t *p = data + (next_word() % (POOL - MAX));
        uint32_t c = next_word();
        const uint64_t t = ns(CLOCK_MONOTONIC);
        output[i] = CRC(c, p, length);
        const uint64_t dt = ns(CLOCK_MONOTONIC) - t;
        if (i >= WARM && i < WARM + N) {
            latency[i - WARM] = dt;
            spent += dt;
        }
        if (i == WARM + N - 1) {
            elapsed = ns(CLOCK_MONOTONIC) - start;
            cpu = ns(CLOCK_PROCESS_CPUTIME_ID) - cpu;
        }
    }
    FILE *out = fopen(argv[2], "wb");
    if (!out || fwrite(output, sizeof(output), 1, out) != 1 || fclose(out)) {
        abort();
    }
    struct rusage u;
    if (getrusage(RUSAGE_SELF, &u)) {
        abort();
    }
    qsort(latency, N, sizeof(*latency), compare);
    printf("{\"operations\":%u,\"wall_ns\":%" PRIu64 ",\"cpu_ns\":%" PRIu64
           ",\"checksum_ns\":%" PRIu64 ",\"peak_kib\":%ld,\"latency_ns\":[",
           N, elapsed, cpu, spent, u.ru_maxrss);
    unsigned qs[] = {500, 950, 990, 999, 1000};
    for (int i = 0; i < 5; ++i) {
        printf("%s%" PRIu64, i ? "," : "", latency[(qs[i] * N + 999) / 1000 - 1]);
    }
    puts("]}");
    return 0;
}
