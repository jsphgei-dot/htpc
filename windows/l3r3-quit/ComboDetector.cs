using System;
using System.Collections.Generic;

namespace L3R3Quit
{
    // Fires once when a controller goes to "L3 and R3 both held", and not again
    // until one of them is released. Same behavior as the Linux helper. Each
    // controller is tracked separately by a source key.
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

    // Emulators with a second screen window keep running when only that window
    // closes, so the close goes to the largest of the app's windows on other
    // screens when it is bigger than the focused one. The focused window wins a tie.
    public static class MainWindow
    {
        public static IntPtr Pick(IntPtr focused, long focusedArea, IList<KeyValuePair<IntPtr, long>> others)
        {
            IntPtr best = focused;
            long bestArea = focusedArea;
            foreach (KeyValuePair<IntPtr, long> window in others)
            {
                if (window.Value > bestArea)
                {
                    best = window.Key;
                    bestArea = window.Value;
                }
            }
            return best;
        }
    }
}
