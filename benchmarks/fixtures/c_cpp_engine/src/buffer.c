#include <stddef.h>

struct RingBuffer {
    int capacity;
    int length;
};

int write_packet(int a, int b, int c, int d, int e, int f, int g) {
    // TODO: validate capacity bounds
    return a + b + c + d + e + f + g;
}
