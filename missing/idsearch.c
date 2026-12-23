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

#define RATE 136
#define MAX_BLOCKS 64
#define MAX_LENGTH 10
#define INNER 3 /* characters that one job walks through: 62^3 tries */

/* Two hashes at a time: the compiler turns this into vector instructions. */
typedef uint64_t pair __attribute__((vector_size(16)));

static const char ABC[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
static const uint64_t RC[24] = {
    0x0000000000000001, 0x0000000000008082, 0x800000000000808a, 0x8000000080008000, 0x000000000000808b,
    0x0000000080000001, 0x8000000080008081, 0x8000000000008009, 0x000000000000008a, 0x0000000000000088,
    0x0000000080008009, 0x000000008000000a, 0x000000008000808b, 0x800000000000008b, 0x8000000000008089,
    0x8000000000008003, 0x8000000000008002, 0x8000000000000080, 0x000000000000800a, 0x800000008000000a,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008};

#define ROL(x, n) (((x) << (n)) | ((x) >> (64 - (n))))
#define ROW(y, b0, b1, b2, b3, b4)                                                                  \
    a[y] = b0 ^ (~b1 & b2), a[y + 1] = b1 ^ (~b2 & b3), a[y + 2] = b2 ^ (~b3 & b4),                 \
    a[y + 3] = b3 ^ (~b4 & b0), a[y + 4] = b4 ^ (~b0 & b1)

static void permute(pair a[25]) {
    for (int round = 0; round < 24; round++) {
        pair c0 = a[0] ^ a[5] ^ a[10] ^ a[15] ^ a[20], c1 = a[1] ^ a[6] ^ a[11] ^ a[16] ^ a[21];
        pair c2 = a[2] ^ a[7] ^ a[12] ^ a[17] ^ a[22], c3 = a[3] ^ a[8] ^ a[13] ^ a[18] ^ a[23];
        pair c4 = a[4] ^ a[9] ^ a[14] ^ a[19] ^ a[24];
        pair d0 = c4 ^ ROL(c1, 1), d1 = c0 ^ ROL(c2, 1), d2 = c1 ^ ROL(c3, 1), d3 = c2 ^ ROL(c4, 1);
        pair d4 = c3 ^ ROL(c0, 1);
        pair b0 = a[0] ^ d0, b1 = ROL(a[6] ^ d1, 44), b2 = ROL(a[12] ^ d2, 43);
        pair b3 = ROL(a[18] ^ d3, 21), b4 = ROL(a[24] ^ d4, 14);
        pair b5 = ROL(a[3] ^ d3, 28), b6 = ROL(a[9] ^ d4, 20), b7 = ROL(a[10] ^ d0, 3);
        pair b8 = ROL(a[16] ^ d1, 45), b9 = ROL(a[22] ^ d2, 61);
        pair b10 = ROL(a[1] ^ d1, 1), b11 = ROL(a[7] ^ d2, 6), b12 = ROL(a[13] ^ d3, 25);
        pair b13 = ROL(a[19] ^ d4, 8), b14 = ROL(a[20] ^ d0, 18);
        pair b15 = ROL(a[4] ^ d4, 27), b16 = ROL(a[5] ^ d0, 36), b17 = ROL(a[11] ^ d1, 10);
        pair b18 = ROL(a[17] ^ d2, 15), b19 = ROL(a[23] ^ d3, 56);
        pair b20 = ROL(a[2] ^ d2, 62), b21 = ROL(a[8] ^ d3, 55), b22 = ROL(a[14] ^ d4, 39);
        pair b23 = ROL(a[15] ^ d0, 41), b24 = ROL(a[21] ^ d1, 2);
        ROW(0, b0, b1, b2, b3, b4);
        ROW(5, b5, b6, b7, b8, b9);
        ROW(10, b10, b11, b12, b13, b14);
        ROW(15, b15, b16, b17, b18, b19);
        ROW(20, b20, b21, b22, b23, b24);
        a[0] ^= RC[round];
    }
}

/* Lanes are little endian, and so is every machine this runs on. */
static void absorb(pair state[25], const uint8_t *one, const uint8_t *two) {
    for (int i = 0; i < RATE / 8; i++) {
        uint64_t x, y;
        memcpy(&x, one + 8 * i, 8);
        memcpy(&y, two + 8 * i, 8);
        state[i] ^= (pair){x, y};
    }
    permute(state);
}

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
