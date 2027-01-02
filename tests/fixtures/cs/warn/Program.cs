using System.Text;

namespace Warn;

public class Store
{
    public string name;
    private Dictionary<string, int> _stock = new();

    public int Get(string key)
    {
        if (_stock.ContainsKey(key))
        {
            return _stock[key];
        }
        return 0;
    }

    public string Describe(string? note)
    {
        return note.Trim();
    }

    public async Task SaveAsync()
    {
        File.WriteAllTextAsync("x.txt", "data");
        await Task.Delay(1);
    }

    public string Report(List<string> items)
    {
        string s = "";
        foreach (var item in items)
        {
            s += item;
        }
        if (items.Count() > 0) s += "!";
        return s;
    }

    public static void Main()
    {
        int unused = 3;
    }
}
