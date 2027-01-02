using System;
using System.Collections.Generic;

namespace Shop
{
    public static class Program
    {
        public static void Main(string[] args)
        {
            var prices = new Dictionary<string, decimal> { ["apple"] = 1.2m };
            var builder = new StringBuilder();
            decimal totl = 0;
            foreach (var item in args)
            {
                total += prices[item];
                builder.Append(item);
            }
            Console.WriteLine(builder.ToString() + totl);
        }
    }
}
