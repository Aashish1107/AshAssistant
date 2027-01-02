using Orders;

var book = new OrderBook();
book.Add(new Order("apple", 2, 1.5m));
Console.WriteLine(book.Describe());
