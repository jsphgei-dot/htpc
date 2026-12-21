using System;
using System.Collections.Generic;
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

        var main = new IntPtr(1);
        var bottom = new IntPtr(2);
        var tv = new List<KeyValuePair<IntPtr, long>> { new KeyValuePair<IntPtr, long>(main, 1920L * 1080) };
        Check(MainWindow.Pick(bottom, 768L * 1024, tv) == main, "a focused bottom screen window closes the main window");
        var small = new List<KeyValuePair<IntPtr, long>> { new KeyValuePair<IntPtr, long>(bottom, 768L * 1024) };
        Check(MainWindow.Pick(main, 1920L * 1080, small) == main, "a focused main window closes itself");
        Check(MainWindow.Pick(main, 100, new List<KeyValuePair<IntPtr, long>>()) == main, "a lone window closes itself");
        var tie = new List<KeyValuePair<IntPtr, long>> { new KeyValuePair<IntPtr, long>(bottom, 100) };
        Check(MainWindow.Pick(main, 100, tie) == main, "the focused window wins a tie");
        var sameSize = new List<KeyValuePair<IntPtr, long>> { new KeyValuePair<IntPtr, long>(main, MainWindow.Rank(1280L * 800, true)) };
        Check(MainWindow.Pick(bottom, MainWindow.Rank(1280L * 800, false), sameSize) == main, "on same size screens the main screen window closes");
        var smallTv = new List<KeyValuePair<IntPtr, long>> { new KeyValuePair<IntPtr, long>(main, MainWindow.Rank(1280L * 720, true)) };
        Check(MainWindow.Pick(bottom, MainWindow.Rank(1920L * 1080, false), smallTv) == main, "the main screen window closes even when smaller");

        bool l3, r3;
        var full = new byte[64];
        full[0] = 0x30;
        full[4] = 0x0c;
        Check(SwitchReport.Read(full, full.Length, out l3, out r3) && l3 && r3, "a Switch full report with both sticks pressed reads L3 and R3");
        full[4] = 0x08;
        Check(SwitchReport.Read(full, full.Length, out l3, out r3) && l3 && !r3, "a Switch full report with the left stick pressed reads only L3");
        full[4] = 0x13;
        Check(SwitchReport.Read(full, full.Length, out l3, out r3) && !l3 && !r3, "home, plus and minus are not stick presses");
        full[0] = 0x21;
        full[4] = 0x04;
        Check(SwitchReport.Read(full, full.Length, out l3, out r3) && !l3 && r3, "a subcommand reply carries the buttons too");
        var simple = new byte[12];
        simple[0] = 0x3f;
        Check(!SwitchReport.Read(simple, simple.Length, out l3, out r3), "the simple report is left to Windows to decode");
        Check(!SwitchReport.Read(new byte[] { 0x30, 0, 0 }, 3, out l3, out r3), "a short report is not read");

        Console.WriteLine(failures == 0 ? "all tests passed" : failures + " test(s) failed");
        return failures == 0 ? 0 : 1;
    }
}
