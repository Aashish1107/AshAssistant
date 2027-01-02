#include <string>

class Cart {
public:
    void add(int price) { total_ += price; }
    int total() { return total_; }
private:
    int total_ = 0;
};

int report(const Cart& cart) { return cart.total(); }

int main() { Cart c; c.add(3); return report(c); }
