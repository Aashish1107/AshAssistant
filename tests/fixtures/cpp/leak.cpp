#include <cstdio>

int* make_buffer(int n) { return new int[n]; }

int main() {
    int* buf = make_buffer(100);
    buf[0] = 1;
    std::printf("%d\n", buf[0]);
    return 0;
}
