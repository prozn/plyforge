/* A stub UCI engine for tests: it answers the handshake and `bench`, and plays
 * the first move it is offered from a short fixed list. It is not a chess
 * engine; fastchess is faked in tests, so no real game is ever played with it.
 *
 * BENCH comes from bench.h, which the test fixture writes for each commit. With
 * BENCH_CRASHES defined there too, `bench` fails with nothing printed.
 *
 * `datagen 1 <games> <out> --seed <seed> [extra arguments]` follows the datagen command
 * contract. The games are random numbers in viriformat's layout, not legal chess, and
 * depend only on the seed and the number of games: extra arguments are ignored, but for
 * `--hold <dir>`, which has it stop after the first game, write its process ID to
 * `<dir>/<seed>.pid` and go on once `<dir>/<seed>.go` exists. With DATAGEN_FAILS defined in bench.h, it prints that and exits with status 1; with
 * DATAGEN_WRITES_NOTHING, it exits with status 0. Neither writes a file.
 */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "bench.h"

static void bench(void) {
    printf("Nodes searched  : %d\n", BENCH);
    printf("Nodes/second    : %d\n", 1000000);
    printf("%d nodes %d nps\n", BENCH, 1000000);
}

/* The starting position as a viriformat header, apart from the game's result: the
 * occupied squares, a piece for each, 4 bits at a time, White to move with no en passant
 * square, a halfmove clock of 0, move number 1 and a score of 0. */
static const unsigned char HEADER[32] = {
    0xff, 0xff, 0, 0, 0, 0, 0xff, 0xff,
    0x16, 0x42, 0x25, 0x61, 0, 0, 0, 0,
    0x88, 0x88, 0x88, 0x88, 0x9e, 0xca, 0xad, 0xe9,
    64, 0, 1, 0, 0, 0, 0, 0,
};
enum { RESULT = 30 }; /* where the header holds the result: 0, 1 or 2 */

/* The next number of splitmix64, which any seed starts well. */
static uint64_t next_random(uint64_t *state) {
    uint64_t z = (*state += 0x9e3779b97f4a7c15u);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9u;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebu;
    return z ^ (z >> 31);
}

/* One game of 20 to 99 positions, written byte by byte so that every machine writes
 * the same. */
static void write_game(FILE *out, uint64_t *state) {
    unsigned char header[sizeof HEADER];
    int positions = 20 + (int)(next_random(state) % 80);

    memcpy(header, HEADER, sizeof header);
    header[RESULT] = (unsigned char)(next_random(state) % 3);
    fwrite(header, 1, sizeof header, out);
    while (positions--) {
        uint64_t r = next_random(state);
        unsigned from = (unsigned)(r % 64);
        unsigned to = (from + 1 + (unsigned)((r >> 6) % 63)) % 64; /* never `from` */
        unsigned move = from | to << 6;
        unsigned score = (unsigned)((r >> 32) % 1000); /* centipawns, for White */
        unsigned char record[4] = {
            (unsigned char)(move & 0xff), (unsigned char)(move >> 8),
            (unsigned char)(score & 0xff), (unsigned char)(score >> 8),
        };
        fwrite(record, 1, sizeof record, out);
    }
    fwrite("\0\0\0\0", 1, 4, out);
}

/* Read a whole unsigned decimal of up to 64 bits; returns 0 if `text` isn't one. */
static int parse_u64(const char *text, uint64_t *value) {
    char *end;

    if (*text < '0' || *text > '9') /* strtoull takes signs and spaces */
        return 0;
    errno = 0;
    *value = strtoull(text, &end, 10);
    return errno == 0 && *end == 0;
}

/* Say that the Chunk of `seed` is being played, then wait to be told to go on. */
static void hold(const char *dir, const char *seed) {
    char pid[4096], written[4096], go[4096];
    FILE *file;

    snprintf(pid, sizeof pid, "%s/%s.pid", dir, seed);
    snprintf(written, sizeof written, "%s/%s.tmp", dir, seed);
    snprintf(go, sizeof go, "%s/%s.go", dir, seed);
    file = fopen(written, "w");
    if (file == NULL)
        return;
    fprintf(file, "%ld", (long)getpid());
    fclose(file);
    rename(written, pid); /* so it is never seen part-written */
    while (access(go, F_OK) != 0)
        usleep(5000);
}

static int datagen(int argc, char **argv) {
    uint64_t games, state;
    FILE *out;
    int failed;

    if (argc < 7 || strcmp(argv[2], "1") != 0 || !parse_u64(argv[3], &games) || games == 0
        || strcmp(argv[5], "--seed") != 0 || !parse_u64(argv[6], &state)) {
        fprintf(stderr, "usage: datagen 1 <games> <out> --seed <seed> [extra arguments]\n");
        return 2;
    }
    out = fopen(argv[4], "wb");
    if (out == NULL) {
        perror(argv[4]);
        return 1;
    }
    write_game(out, &state);
    if (argc > 8 && strcmp(argv[7], "--hold") == 0) {
        fflush(out);
        hold(argv[8], argv[6]);
    }
    while (--games)
        write_game(out, &state);
    failed = ferror(out);
    if (fclose(out) != 0 || failed) {
        fprintf(stderr, "can't write %s\n", argv[4]);
        return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    char line[4096];

    if (argc > 1 && strcmp(argv[1], "bench") == 0) {
#ifdef BENCH_CRASHES
        return 1;
#else
        bench();
        return 0;
#endif
    }
    if (argc > 1 && strcmp(argv[1], "datagen") == 0) {
#if defined(DATAGEN_FAILS)
        fprintf(stderr, "%s\n", DATAGEN_FAILS);
        return 1;
#elif defined(DATAGEN_WRITES_NOTHING)
        return 0;
#else
        return datagen(argc, argv);
#endif
    }
    setvbuf(stdout, NULL, _IONBF, 0);
    while (fgets(line, sizeof line, stdin)) {
        if (strncmp(line, "uci", 3) == 0 && (line[3] == '\n' || line[3] == '\r' || line[3] == 0)) {
            printf("id name stub\nid author plyforge\noption name Hash type spin default 16 min 1 max 1024\n");
            printf("option name Threads type spin default 1 min 1 max 1\nuciok\n");
        } else if (strncmp(line, "isready", 7) == 0) {
            printf("readyok\n");
        } else if (strncmp(line, "go", 2) == 0) {
            printf("info depth 1 score cp 0 nodes 1\nbestmove 0000\n");
        } else if (strncmp(line, "quit", 4) == 0) {
            break;
        }
    }
    return 0;
}
