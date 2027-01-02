namespace Shop;

public class Cart
{
    private readonly List<(string Name, double Price)> _items = new();

    public void Add(string name, double price)
    {
        _items.Add((name, price));
    }

    public double Total()
    {
        var builder = new StringBuilder();
        double sum = 0;
        foreach (var item in _items)
        {
            sum += item.Price;
            builder.Append(item.Nmae);
        }
        int count = sum;
        return totl;
    }

    public async Task<int> CountAsync()
    {
        return _items.Count;
    }

    public Task<string> NameAsync(int i)
    {
        await Task.Delay(1);
        return _items[i].Name;
    }

    public int Pick(int i)
    {
        int result;
        if (i > 0) result = i;
        return result;
    }

    public int Missing(int i)
    {
        if (i > 0) return 1;
    }
}
