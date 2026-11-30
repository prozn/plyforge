/* A stub UCI engine for tests: it answers the handshake and `bench`, and plays
 * the first move it is offered from a short fixed list. It is not a chess
 * engine; fastchess is faked in tests, so no real game is ever played with it.
 *
 * BENCH comes from bench.h, which the test fixture writes for each commit. With
 * BENCH_CRASHES defined there too, `bench` fails with nothing printed.
 */
#include <stdio.h>
#include <string.h>

#include "bench.h"

static void bench(void) {
    printf("Nodes searched  : %d\n", BENCH);
    printf("Nodes/second    : %d\n", 1000000);
    printf("%d nodes %d nps\n", BENCH, 1000000);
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
