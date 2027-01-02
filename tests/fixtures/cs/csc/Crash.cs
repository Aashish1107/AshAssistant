using System;
using System.Collections.Generic;

public static class Crash
{
    static decimal Price(Dictionary<string, decimal> prices, string name)
    {
        return prices[name];
    }

    public static void Main(string[] args)
    {
        var prices = new Dictionary<string, decimal> { ["apple"] = 1.2m };
        Console.WriteLine(Price(prices, "kiwi"));
    }
}
