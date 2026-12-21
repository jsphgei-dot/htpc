using System;
using System.Collections.Generic;

namespace L3R3Quit
{
    // Fires once when a controller goes to "L3 and R3 both held", and not again
    // until one of them is released. Same behavior as the Linux helper. Each
    // controller is tracked separately by a source key.
    // Reads L3 and R3 from a Switch controller's full input report, which Steam and SDL switch it to and Windows
    // can't decode. Byte 4 holds the shared buttons: R3 is bit 2 and L3 is bit 3.
    public static class SwitchReport
    {
        public const uint Vendor = 0x057e;

        public static bool Read(byte[] report, int length, out bool l3, out bool r3)
        {
            l3 = r3 = false;
            if (report == null || length < 6 || report.Length < 6) return false;
            byte id = report[0];
            if (id != 0x21 && id != 0x30 && id != 0x31) return false;
            l3 = (report[4] & 0x08) != 0;
            r3 = (report[4] & 0x04) != 0;
            return true;
        }
    }

    public sealed class ComboDetector
    {
        private readonly Dictionary<string, bool> bothHeld = new Dictionary<string, bool>();

        public bool Update(string source, bool l3, bool r3)
        {
            bool now = l3 && r3;
            bool before;
            bothHeld.TryGetValue(source, out before);
            bothHeld[source] = now;
            return now && !before;
        }

        public void Forget(string source)
        {
            bothHeld.Remove(source);
        }
    }

    // One physical controller can show up twice (for example the controller
    // itself plus Steam Input's virtual one), and each would trigger a close.
    // After a close, ignore triggers for a short window so only one window closes.
    public sealed class Debounce
    {
        private readonly TimeSpan window;
        private DateTime last = DateTime.MinValue;

        public Debounce(TimeSpan window)
        {
            this.window = window;
        }

        public bool Allow(DateTime now)
        {
            if (now - last < window) return false;
            last = now;
            return true;
        }
    }

    // Picks the app window to close with one on the main screen first and then the biggest
    // The focused window wins a tie
    public static class MainWindow
    {
        public static long Rank(long area, bool onPrimary)
        {
            return onPrimary ? area + (1L << 40) : area;
        }

        public static IntPtr Pick(IntPtr focused, long focusedRank, IList<KeyValuePair<IntPtr, long>> others)
        {
            IntPtr best = focused;
            long bestRank = focusedRank;
            foreach (KeyValuePair<IntPtr, long> window in others)
            {
                if (window.Value > bestRank)
                {
                    best = window.Key;
                    bestRank = window.Value;
                }
            }
            return best;
        }
    }
}
