#include <iostream>
#include "cart.h"
int main() {
    std::vector<double> prices = {1.5, 2.25};
    std::cout << total(prices) + tax(3.0) << "\n";
}
