using Shop;

var cart = new Cart();
cart.Add("apple", 0.1);
cart.Add("pear", 0.2);
Console.WriteLine(cart.Total());
