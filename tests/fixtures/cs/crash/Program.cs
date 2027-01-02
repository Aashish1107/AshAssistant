using Crash;

var kind = args.Length > 0 ? args[0] : "null";
var inv = new Inventory();
switch (kind)
{
    case "null": Console.WriteLine(inv.Describe(null!)); break;
    case "key": Console.WriteLine(inv.Price("kiwi")); break;
    case "modified": inv.RemoveCheap(); break;
    case "index": Console.WriteLine(inv.Nth(10)); break;
    case "format": Console.WriteLine(int.Parse("12a")); break;
    case "first": Console.WriteLine(inv.FirstExpensive()); break;
    case "overflow": Console.WriteLine(Inventory.Depth(1)); break;
    case "async": await inv.LoadAsync(); break;
    case "file": Console.WriteLine(File.ReadAllText("missing.txt")); break;
}
