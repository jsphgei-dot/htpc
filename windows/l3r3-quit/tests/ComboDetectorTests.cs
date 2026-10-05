using System;
using L3R3Quit;

internal static class ComboDetectorTests
{
    private static int failures;

    private static void Check(bool ok, string name)
    {
        Console.WriteLine((ok ? "PASS  " : "FAIL  ") + name);
        if (!ok) failures++;
    }

    private static int Main()
    {
        var c = new ComboDetector();
        Check(!c.Update("a", true, false), "L3 alone does nothing");
        Check(c.Update("a", true, true), "pressing R3 while L3 is held fires");
        Check(!c.Update("a", true, true), "holding both does not fire again");
        Check(!c.Update("a", false, true), "releasing L3 does not fire");
        Check(c.Update("a", true, true), "pressing L3 again fires again");

        var d = new ComboDetector();
        Check(d.Update("pad1", true, true), "first controller fires");
        Check(d.Update("pad2", true, true), "second controller is tracked separately");

        var e = new ComboDetector();
        e.Update("x", true, true);
        e.Forget("x");
        Check(e.Update("x", true, true), "a reconnected controller starts fresh");

        var b = new Debounce(TimeSpan.FromMilliseconds(500));
        var t = new DateTime(2026, 1, 1);
        Check(b.Allow(t), "first close is allowed");
        Check(!b.Allow(t.AddMilliseconds(100)), "a duplicate 100 ms later is ignored");
        Check(b.Allow(t.AddMilliseconds(600)), "a new press 600 ms later is allowed");

        Console.WriteLine(failures == 0 ? "all tests passed" : failures + " test(s) failed");
        return failures == 0 ? 0 : 1;
    }
}
