#include <vector>

struct Base { virtual void f() {} };
struct Derived : Base { int* data = new int[10]; ~Derived() { delete[] data; } };

int pick(int x) {
    if (x > 0) return 1;
}

int main() {
    int unused = 3;
    std::vector<int> v = {1, 2, 3};
    int n = 0;
    for (int i = 0; i < v.size(); ++i) n += v[i];
    Base* b = new Derived();
    delete b;
    return pick(n);
}
