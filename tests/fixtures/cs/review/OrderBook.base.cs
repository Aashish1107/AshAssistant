namespace Orders;

public record Order(string Item, int Quantity, decimal UnitPrice);

public sealed class OrderBook
{
    private readonly List<Order> _orders = new();
    private readonly Dictionary<string, int> _counts = new();

    public int OrderCount => _orders.Count;

    public void Add(Order order)
    {
        _orders.Add(order);
        _counts[order.Item] = _counts.GetValueOrDefault(order.Item) + order.Quantity;
    }

    public string Describe()
    {
        return string.Join(", ", _orders.Select(o => $"{o.Quantity} x {o.Item}"));
    }
}
