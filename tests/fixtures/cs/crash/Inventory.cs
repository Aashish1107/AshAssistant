namespace Crash;

public class Inventory
{
    private readonly Dictionary<string, decimal> _prices = new() { ["apple"] = 1.2m, ["pear"] = 0.5m };
    private readonly List<string> _names = new() { "apple", "pear" };

    public string Describe(string name) => name.ToUpperInvariant();

    public decimal Price(string name) => _prices[name];

    public void RemoveCheap()
    {
        foreach (var name in _names)
        {
            if (_prices[name] < 1m) _names.Remove(name);
        }
    }

    public string Nth(int i) => _names[i];

    public string FirstExpensive() => _names.First(n => _prices[n] > 100m);

    public static int Depth(int n) => Depth(n + 1) + 1;

    public async Task LoadAsync()
    {
        await Task.Delay(1);
        throw new InvalidOperationException("the inventory file is locked");
    }
}
