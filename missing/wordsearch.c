/* Put words together until the hash of NAME + TAIL begins with a wanted id.
 *
 *   wordsearch WORDS TARGETS LEAST MOST THREADS
 *
 * WORDS: one word a line, in lower case or as it should look inside a name.
 * TARGETS: lines of "ID KIND TAIL", ID as 8 to 64 hex digits, KIND f (thisWay) or e (ThisWay), TAIL like (address,uint256).
 * Prints every hit as "ID NAMETAIL". */
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#include "keccak.h"

#define WORD 40
#define DEEP 6
#define BLOCKS 8
#define SPACE (BLOCKS * RATE)

typedef struct { uint64_t want, mask; char id[72], tail[SPACE - DEEP * WORD - 8]; int length, capital; } target;

static char (*word)[WORD];
static int *size, words, targets, least, most;
static target *goal;
static atomic_int next_word;
static pthread_mutex_t mouth = PTHREAD_MUTEX_INITIALIZER;

typedef struct { char text[SPACE]; int length; } message;

static void look(const target *t, const message *one, const message *two) {
    int n1 = one->length / RATE + 1, n2 = two->length / RATE + 1;
    if (n1 != n2) { look(t, one, one); look(t, two, two); return; }
    const message *both[2] = {one, two};
    uint8_t raw[2][SPACE];
    for (int i = 0; i < 2; i++) {
        memset(raw[i], 0, (size_t)n1 * RATE);
        memcpy(raw[i], both[i]->text, (size_t)both[i]->length);
        raw[i][both[i]->length] = 0x01;
        raw[i][n1 * RATE - 1] |= 0x80;
    }
    pair state[25];
    memset(state, 0, sizeof state);
    for (int b = 0; b < n1; b++) absorb(state, raw[0] + b * RATE, raw[1] + b * RATE);
    for (int i = 0; i < (one == two ? 1 : 2); i++)
        if (((uint64_t)state[0][i] & t->mask) == t->want) {
            pthread_mutex_lock(&mouth);
            printf("%s %.*s\n", t->id, both[i]->length, both[i]->text);
            fflush(stdout);
            pthread_mutex_unlock(&mouth);
        }
}

/* `held` keeps one message per target until a second one comes. */
static void offer(const char *name, int length, message *held, char *full) {
    for (int t = 0; t < targets; t++) {
        message now;
        memcpy(now.text, name, (size_t)length);
        if (goal[t].capital && now.text[0] >= 'a' && now.text[0] <= 'z') now.text[0] -= 32;
        if (!goal[t].capital && now.text[0] >= 'A' && now.text[0] <= 'Z') now.text[0] += 32;
        memcpy(now.text + length, goal[t].tail, (size_t)goal[t].length);
        now.length = length + goal[t].length;
        if (full[t]) look(&goal[t], &held[t], &now), full[t] = 0;
        else {
            memcpy(held[t].text, now.text, (size_t)now.length);
            held[t].length = now.length, full[t] = 1;
        }
    }
}

static void grow(char *name, int length, int depth, message *held, char *full) {
    if (depth >= least) offer(name, length, held, full);
    if (depth == most) return;
    for (int i = 0; i < words; i++) {
        memcpy(name + length, word[i], (size_t)size[i]);
        if (name[length] >= 'a' && name[length] <= 'z') name[length] -= 32;
        grow(name, length + size[i], depth + 1, held, full);
    }
}

static void *work(void *unused) {
    message *held = malloc((size_t)targets * sizeof *held);
    char *full = calloc((size_t)targets, 1), name[DEEP * WORD];
    for (int i; (i = atomic_fetch_add(&next_word, 1)) < words;) {
        memcpy(name, word[i], (size_t)size[i]);
        grow(name, size[i], 1, held, full);
    }
    for (int t = 0; t < targets; t++)
        if (full[t]) look(&goal[t], &held[t], &held[t]);
    free(held), free(full);
    return unused;
}

int main(int argc, char **argv) {
    if (argc != 6) return fprintf(stderr, "wordsearch WORDS TARGETS LEAST MOST THREADS\n"), 2;
    FILE *file = fopen(argv[1], "r");
    word = malloc(100000 * sizeof *word), size = malloc(100000 * sizeof *size), goal = calloc(256, sizeof *goal);
    while (file && words < 100000 && fscanf(file, "%39s", word[words]) == 1) size[words] = (int)strlen(word[words]), words++;
    FILE *list = fopen(argv[2], "r");
    char kind, id[72];
    while (list && targets < 256 && fscanf(list, "%71s %c %839s", id, &kind, goal[targets].tail) == 3) {
        target *t = &goal[targets++];
        int bytes = (int)strlen(id) / 2;
        if (bytes > 8) bytes = 8; /* eight bytes are certain enough */
        for (int i = 0; i < bytes; i++) {
            unsigned value;
            if (sscanf(id + 2 * i, "%2x", &value) != 1) return fprintf(stderr, "bad id %s\n", id), 2;
            t->want |= (uint64_t)value << (8 * i);
        }
        t->mask = bytes == 8 ? ~0ull : (1ull << (8 * bytes)) - 1;
        strcpy(t->id, id), t->length = (int)strlen(t->tail), t->capital = kind == 'e';
    }
    least = atoi(argv[3]), most = atoi(argv[4]);
    int threads = atoi(argv[5]), half = (int)(sysconf(_SC_NPROCESSORS_ONLN) / 2);
    if (!words || !targets || least < 1 || most < least || most > DEEP) return fprintf(stderr, "nothing to search\n"), 2;
    threads = threads > half ? half : threads;
    threads = threads < 1 ? 1 : threads > 64 ? 64 : threads;
    pthread_t thread[64];
    for (int i = 0; i < threads; i++)
        if (pthread_create(&thread[i], NULL, work, NULL)) return fprintf(stderr, "no thread\n"), 2;
    for (int i = 0; i < threads; i++) pthread_join(thread[i], NULL);
    return 0;
}
