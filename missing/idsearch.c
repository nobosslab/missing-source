/* Find a suffix so that keccak256(HEAD + suffix + TAIL) starts with a wanted function id.
 *
 *   idsearch ID HEAD TAIL LENGTH THREADS
 *
 * Tries every base62 suffix of LENGTH characters and prints the first that fits (exit 0),
 * or nothing (exit 1). Progress goes to stderr. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "keccak.h"

#define MAX_BLOCKS 64
#define MAX_LENGTH 10
#define INNER 3 /* characters that one job walks through: 62^3 tries */

static const char ABC[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
static uint8_t text[MAX_BLOCKS * RATE]; /* the padded message from the block where the suffix begins */
static pair start_state[25];            /* everything before that block, absorbed once */
static int blocks, at, length;
static uint32_t wanted;
static uint64_t jobs;
static atomic_ullong next_job;
static atomic_int found, running;
static char answer[MAX_LENGTH + 1];

static void *work(void *unused) {
    uint8_t mine[2][sizeof text];
    memcpy(mine[0], text, sizeof text);
    memcpy(mine[1], text, sizeof text);
    while (!atomic_load(&found)) {
        uint64_t job = atomic_fetch_add(&next_job, 1);
        if (job >= jobs) break;
        for (int i = length - INNER - 1; i >= 0; i--, job /= 62) mine[0][at + i] = mine[1][at + i] = ABC[job % 62];
        for (int i = 0; i < 62 * 62 * 62; i++) {
            uint8_t *inner = mine[i & 1] + at + length - INNER;
            inner[0] = ABC[i / 3844], inner[1] = ABC[i / 62 % 62], inner[2] = ABC[i % 62];
            if (!(i & 1)) continue;
            pair state[25];
            memcpy(state, start_state, sizeof state);
            for (int b = 0; b < blocks; b++) absorb(state, mine[0] + b * RATE, mine[1] + b * RATE);
            int hit = (uint32_t)state[0][0] == wanted ? 0 : (uint32_t)state[0][1] == wanted ? 1 : -1;
            if (hit < 0) continue;
            if (!atomic_exchange(&found, 1)) memcpy(answer, mine[hit] + at, (size_t)length);
            break;
        }
    }
    atomic_fetch_sub(&running, 1);
    return unused;
}

int main(int argc, char **argv) {
    if (argc != 6) return fprintf(stderr, "idsearch ID HEAD TAIL LENGTH THREADS\n"), 2;
    wanted = __builtin_bswap32((uint32_t)strtoul(argv[1], NULL, 16));
    size_t head = strlen(argv[2]), tail = strlen(argv[3]);
    length = atoi(argv[4]);
    int threads = atoi(argv[5]), half = (int)(sysconf(_SC_NPROCESSORS_ONLN) / 2);
    if (threads > half) threads = half;
    if (threads < 1) threads = 1;
    if (threads > 64) threads = 64;
    if (length <= INNER || length > MAX_LENGTH) return fprintf(stderr, "LENGTH must be 4 to 10\n"), 2;

    size_t skipped = head / RATE * RATE; /* whole blocks before the suffix never change */
    size_t rest = head - skipped + (size_t)length + tail;
    if (rest / RATE + 1 > MAX_BLOCKS) return fprintf(stderr, "the signature is too long\n"), 2;
    for (size_t i = 0; i < skipped; i += RATE) absorb(start_state, (uint8_t *)argv[2] + i, (uint8_t *)argv[2] + i);
    at = (int)(head - skipped);
    blocks = (int)(rest / RATE + 1);
    memcpy(text, argv[2] + skipped, (size_t)at);
    memcpy(text + at + length, argv[3], tail);
    text[rest] = 0x01;
    text[blocks * RATE - 1] |= 0x80;

    jobs = 1;
    for (int i = INNER; i < length; i++) jobs *= 62;
    nice(10);
    pthread_t thread[64];
    atomic_store(&running, threads);
    for (int i = 0; i < threads; i++)
        if (pthread_create(&thread[i], NULL, work, NULL)) return fprintf(stderr, "no thread\n"), 2;
    time_t begun = time(NULL), told = begun;
    while (atomic_load(&running)) {
        usleep(20000);
        time_t now = time(NULL);
        if (now < told + 5) continue;
        told = now;
        uint64_t part = atomic_load(&next_job);
        double tried = (double)(part < jobs ? part : jobs) * 62 * 62 * 62;
        fprintf(stderr, "%.0f s: %.2f billion names tried, %.1f million a second; a hit takes 4.3 billion on average\n",
                (double)(now - begun), tried / 1e9, tried / 1e6 / (double)(now - begun));
    }
    for (int i = 0; i < threads; i++) pthread_join(thread[i], NULL);
    if (!atomic_load(&found)) return 1;
    puts(answer);
    return 0;
}
