namespace Shop.Tests;

public static class Prices
{
    public static double Total(params double[] prices) => prices.Sum();
    public static int Parse(string text) => int.Parse(text);
}

public class PriceTests
{
    [Fact]
    public void Total_is_rounded_to_cents()
    {
        Assert.Equal(0.3, Prices.Total(0.1, 0.2));
    }

    [Fact]
    public void Parse_reads_numbers()
    {
        Assert.Equal(12, Prices.Parse("12a"));
    }

    [Fact]
    public void Empty_total_is_zero()
    {
        Assert.Equal(0.0, Prices.Total());
    }
}
