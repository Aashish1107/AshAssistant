#include <string>

int area(int w, int h) { return w * h; }
int area(double r) { return static_cast<int>(3.14 * r * r); }

int main() {
    std::string s = "4";
    return area(s, 2);
}
