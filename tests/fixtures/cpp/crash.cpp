#include <vector>
#include <stdexcept>
#include <cstring>
#include <cassert>
#include <iostream>

int main(int argc, char** argv) {
    std::string mode = argc > 1 ? argv[1] : "segv";
    if (mode == "segv") { int* p = nullptr; return *p; }
    if (mode == "throw") { std::vector<int> v; return v.at(3); }
    if (mode == "assert") { int n = 2; assert(n == 3); }
    if (mode == "uaf") { int* p = new int(1); delete p; return *p; }
    if (mode == "overflow") { int x = 2147483647; x += argc; std::cout << x; }
    return 0;
}
