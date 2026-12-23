/* Keccak-256, two messages at a time. */
#include <stdint.h>
#include <string.h>

#define RATE 136

/* Two hashes at a time: the compiler turns this into vector instructions. */
typedef uint64_t pair __attribute__((vector_size(16)));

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
