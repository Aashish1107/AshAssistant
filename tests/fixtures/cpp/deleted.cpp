#include <memory>
#include <vector>

int main() {
    auto p = std::make_unique<int>(5);
    std::vector<std::unique_ptr<int>> all;
    all.push_back(p);
}
