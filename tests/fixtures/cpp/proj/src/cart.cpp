#include "cart.h"
double total(const std::vector<double>& prices) {
    double sum = 0;
    for (double p : prices) sum += p;
    return sum;
}
