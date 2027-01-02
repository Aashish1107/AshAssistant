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

public static class OrderReport
{
    public static string Lines(List<Order> orders)
    {
        string text = "";
        foreach (var order in orders)
        {
            text += order.Item + "\n";
        }
        return text;
    }

    public static List<string> UniqueItems(List<Order> orders)
    {
        var seen = new List<string>();
        foreach (var order in orders)
        {
            if (!seen.Contains(order.Item))
            {
                seen.Add(order.Item);
            }
        }
        return seen;
    }

    public static string FirstLine(string path)
    {
        var reader = new StreamReader(path);
        return reader.ReadLine() ?? "";
    }

    public static decimal member_total(List<Order> orders)
    {
        decimal total = 0;
        foreach (var order in orders)
        {
            total += order.UnitPrice * order.Quantity;
        }
        if (total > 100m)
        {
            total -= total * 0.10m;
        }
        total += total * 0.08m;
        return Math.Round(total, 2);
    }

    public static decimal GuestTotal(List<Order> orders)
    {
        decimal total = 0;
        foreach (var order in orders)
        {
            total += order.UnitPrice * order.Quantity;
        }
        if (total > 100m)
        {
            total -= total * 0.05m;
        }
        total += total * 0.08m;
        return Math.Round(total, 2);
    }
}
