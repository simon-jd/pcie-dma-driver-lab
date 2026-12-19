// SPDX-License-Identifier: GPL-2.0
/* Host regression for the guest removal deadline. No VM or PCI access. */
#define _GNU_SOURCE
#undef NDEBUG
#include <assert.h>
#include <errno.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>

static long tick, gone_at, lookup_delay;
static int first_error, polls;

static int fake_clock(clockid_t id, struct timespec *ts)
{
	assert(id == CLOCK_MONOTONIC);
	ts->tv_sec = tick / 1000;
	ts->tv_nsec = tick % 1000 * 1000000L;
	return 0;
}

static int fake_sleep(const struct timespec *delay, struct timespec *rest)
{
	(void)rest;
	assert(!delay->tv_sec && delay->tv_nsec == 10000000L);
	tick += 10;
	return 0;
}

static int fake_stat(const char *path, struct stat *st)
{
	(void)st;
	if (!strcmp(path, "/sys/bus/pci/devices/0000:02:00.0/driver")) {
		errno = ENOENT; /* driver unbound, function may still exist */
		return -1;
	}
	assert(!strcmp(path, "/sys/bus/pci/devices/0000:02:00.0"));
	if (++polls == 1 && first_error) {
		errno = first_error;
		return -1;
	}
	if (tick >= gone_at) {
		tick += lookup_delay;
		lookup_delay = 0;
		errno = ENOENT;
		return -1;
	}
	return 0;
}

/* Exercise the actual guest helper, substituting only its system calls. */
#define main guest_main
#define stat(...) fake_stat(__VA_ARGS__)
#define clock_gettime fake_clock
#define nanosleep fake_sleep
#include "kdc_test.c"
#undef main
#undef stat
#undef clock_gettime
#undef nanosleep

static bool wait_for(long disappearance, int error)
{
	tick = polls = 0;
	gone_at = disappearance;
	first_error = error;
	errno = ENOENT; /* stale errno must never explain a timeout */
	return wait_absent(BDF1, 20000);
}

int main(void)
{
	assert(wait_for(0, 0) && tick == 0);
	assert(wait_for(19990, 0) && tick == 19990);
	assert(!wait_for(10, EACCES) && errno == EACCES);
	assert(!wait_for(10, EIO) && errno == EIO);
	assert(wait_for(10, EINTR) && tick == 10);
	/* A post-deadline snapshot cannot rescue the failed assertion. */
	assert(!wait_for(20000, 0) && errno == ETIMEDOUT && tick == 20000);
	assert(!wait_for(20010, 0) && errno == ETIMEDOUT && tick == 20000);
	/* A lookup started inside the window can finish outside it. */
	lookup_delay = 15;
	assert(!wait_for(19990, 0) && errno == ETIMEDOUT && tick == 20005);
	puts("PCI removal polling checks passed");
	return 0;
}
