// L3 + R3 closes the focused window (the same as Alt+F4), for any controller. When that is an app's second
// screen window, such as an emulator's bottom screen, it closes the app's main window instead.
// Windows port of linux/bin/l3r3-quit.py. It's the couch's primary defense
// against a window that can't be driven with a controller, so it acts the
// instant both sticks are down, everywhere.
//
// Controllers are read two ways, both in the background and without grabbing
// them, so games still get all input:
//   * XInput for Xbox style controllers (Xbox, PowerA, 8BitDo in X mode).
//   * Raw HID input for everything else (Switch Pro, 8BitDo in Switch mode,
//     PlayStation), where L3 and R3 are buttons 11 and 12 by convention.
//
// Built with the C# 5 compiler that ships with Windows (see build.cmd), so it
// avoids newer C# syntax.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace L3R3Quit
{
    internal static class Program
    {
        [STAThread]
        private static void Main()
        {
            bool created;
            using (var mutex = new Mutex(true, "Local\\l3r3-quit", out created))
            {
                if (!created) return;
                Log.Write("started (elevated: " + Native.IsElevated() + ")");
                using (var watcher = new Watcher())
                {
                    Application.Run();
                }
            }
        }
    }

    internal sealed class Watcher : NativeWindow, IDisposable
    {
        private const int XInputSlots = 4;
        private const int TickMs = 16;
        // Polling an empty XInput slot is slow, so only recheck those once a second.
        private const int EmptySlotEveryTicks = 60;
        private const ushort HidL3 = 11;
        private const ushort HidR3 = 12;

        private readonly ComboDetector combo = new ComboDetector();
        private readonly Debounce debounce = new Debounce(TimeSpan.FromMilliseconds(500));
        private readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        private readonly bool[] slotConnected = new bool[XInputSlots];
        private readonly Dictionary<IntPtr, HidDevice> hidDevices = new Dictionary<IntPtr, HidDevice>();
        private int tick;

        public Watcher()
        {
            // A message only window: invisible, and never takes focus.
            var cp = new CreateParams();
            cp.Parent = new IntPtr(-3); // HWND_MESSAGE
            CreateHandle(cp);

            var devices = new[]
            {
                Native.RawInputDevice(0x01, 0x04, Handle), // joystick
                Native.RawInputDevice(0x01, 0x05, Handle)  // gamepad
            };
            if (!Native.RegisterRawInputDevices(devices, (uint)devices.Length, (uint)Marshal.SizeOf(typeof(Native.RAWINPUTDEVICE))))
                Log.Write("raw input registration failed: " + Marshal.GetLastWin32Error());

            timer.Interval = TickMs;
            timer.Tick += delegate { PollXInput(); };
            timer.Start();
        }

        private void PollXInput()
        {
            tick++;
            for (int slot = 0; slot < XInputSlots; slot++)
            {
                if (!slotConnected[slot] && tick % EmptySlotEveryTicks != 0) continue;
                Native.XINPUT_STATE state;
                bool connected = Native.XInputGetState((uint)slot, out state) == 0;
                string source = "xinput" + slot;
                if (!connected)
                {
                    if (slotConnected[slot]) combo.Forget(source);
                    slotConnected[slot] = false;
                    continue;
                }
                slotConnected[slot] = true;
                ushort b = state.Gamepad.wButtons;
                if (combo.Update(source, (b & Native.XINPUT_LEFT_THUMB) != 0, (b & Native.XINPUT_RIGHT_THUMB) != 0))
                    Trigger(source);
            }
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == Native.WM_INPUT)
                OnRawInput(m.LParam);
            else if (m.Msg == Native.WM_INPUT_DEVICE_CHANGE && m.WParam.ToInt32() == Native.GIDC_REMOVAL)
                ForgetHid(m.LParam);
            base.WndProc(ref m);
        }

        private void OnRawInput(IntPtr hRawInput)
        {
            uint headerSize = (uint)Marshal.SizeOf(typeof(Native.RAWINPUTHEADER));
            uint size = 0;
            Native.GetRawInputData(hRawInput, Native.RID_INPUT, IntPtr.Zero, ref size, headerSize);
            if (size == 0) return;
            IntPtr buffer = Marshal.AllocHGlobal((int)size);
            try
            {
                if (Native.GetRawInputData(hRawInput, Native.RID_INPUT, buffer, ref size, headerSize) != size) return;
                var header = (Native.RAWINPUTHEADER)Marshal.PtrToStructure(buffer, typeof(Native.RAWINPUTHEADER));
                if (header.dwType != Native.RIM_TYPEHID) return;

                HidDevice device = GetHid(header.hDevice);
                if (device == null || device.IsXInput) return; // XInput devices are read by PollXInput

                IntPtr hid = IntPtr.Add(buffer, (int)headerSize);
                int reportSize = Marshal.ReadInt32(hid, 0);
                int reportCount = Marshal.ReadInt32(hid, 4);
                IntPtr reports = IntPtr.Add(hid, 8);
                for (int i = 0; i < reportCount; i++)
                {
                    bool l3 = false, r3 = false;
                    IntPtr report = IntPtr.Add(reports, i * reportSize);
                    bool read = false;
                    if (device.Vendor == SwitchReport.Vendor && reportSize >= 6)
                    {
                        var bytes = new byte[reportSize];
                        Marshal.Copy(report, bytes, 0, reportSize);
                        read = SwitchReport.Read(bytes, reportSize, out l3, out r3);
                    }
                    if (read || device.ReadButtons(report, (uint)reportSize, HidL3, HidR3, out l3, out r3))
                    {
                        string source = "hid" + header.hDevice.ToInt64();
                        if (combo.Update(source, l3, r3)) Trigger(source + " " + device.Id);
                    }
                }
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
        }

        private HidDevice GetHid(IntPtr hDevice)
        {
            HidDevice device;
            if (!hidDevices.TryGetValue(hDevice, out device))
            {
                device = HidDevice.Open(hDevice);
                hidDevices[hDevice] = device; // null is cached too, so unusable devices aren't retried
                if (device != null) Log.Write("controller: " + device.Id + (device.IsXInput ? " (XInput)" : ""));
            }
            return device;
        }

        private void ForgetHid(IntPtr hDevice)
        {
            HidDevice device;
            if (hidDevices.TryGetValue(hDevice, out device))
            {
                if (device != null) device.Dispose();
                hidDevices.Remove(hDevice);
            }
            combo.Forget("hid" + hDevice.ToInt64());
        }

        private void Trigger(string source)
        {
            if (!debounce.Allow(DateTime.UtcNow)) return;
            string result = Native.CloseForegroundWindow();
            Log.Write("L3+R3 on " + source + ": " + result);
        }

        public void Dispose()
        {
            timer.Dispose();
            foreach (var device in hidDevices.Values)
                if (device != null) device.Dispose();
            hidDevices.Clear();
            DestroyHandle();
        }
    }

    internal sealed class HidDevice : IDisposable
    {
        public string Id;
        public bool IsXInput;
        public uint Vendor;
        private IntPtr preparsed;
        private readonly ushort[] usages = new ushort[128];

        public static HidDevice Open(IntPtr hDevice)
        {
            string name = Native.DeviceName(hDevice);
            if (name == null) return null;
            var device = new HidDevice();
            // XInput devices also appear as HID; their path contains "IG_".
            device.IsXInput = name.IndexOf("IG_", StringComparison.OrdinalIgnoreCase) >= 0;
            uint vid, pid;
            device.Id = Native.DeviceVidPid(hDevice, out vid, out pid) ? vid.ToString("x4") + ":" + pid.ToString("x4") : "unknown";
            device.Vendor = vid;
            if (!device.IsXInput)
            {
                device.preparsed = Native.PreparsedData(hDevice);
                if (device.preparsed == IntPtr.Zero) return null;
            }
            return device;
        }

        public bool ReadButtons(IntPtr report, uint length, ushort l3Usage, ushort r3Usage, out bool l3, out bool r3)
        {
            l3 = r3 = false;
            uint count = (uint)usages.Length;
            if (Native.HidP_GetUsages(0 /* HidP_Input */, 0x09 /* buttons */, 0, usages, ref count, preparsed, report, length) != Native.HIDP_STATUS_SUCCESS)
                return false;
            for (int i = 0; i < count; i++)
            {
                if (usages[i] == l3Usage) l3 = true;
                else if (usages[i] == r3Usage) r3 = true;
            }
            return true;
        }

        public void Dispose()
        {
            if (preparsed != IntPtr.Zero) Marshal.FreeHGlobal(preparsed);
            preparsed = IntPtr.Zero;
        }
    }

    internal static class Log
    {
        private static readonly string Dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "l3r3-quit");
        private static readonly string FilePath = Path.Combine(Dir, "l3r3-quit.log");
        private const long MaxBytes = 256 * 1024;

        public static void Write(string line)
        {
            try
            {
                Directory.CreateDirectory(Dir);
                var info = new FileInfo(FilePath);
                if (info.Exists && info.Length > MaxBytes)
                {
                    File.Delete(FilePath + ".old");
                    File.Move(FilePath, FilePath + ".old");
                }
                File.AppendAllText(FilePath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + "  " + line + Environment.NewLine);
            }
            catch (Exception)
            {
                // Logging must never stop the helper.
            }
        }
    }

    internal static class Native
    {
        public const int WM_INPUT = 0x00FF;
        public const int WM_INPUT_DEVICE_CHANGE = 0x00FE;
        public const int GIDC_REMOVAL = 2;
        public const uint RID_INPUT = 0x10000003;
        public const uint RIM_TYPEHID = 2;
        public const uint RIDEV_INPUTSINK = 0x00000100;
        public const uint RIDEV_DEVNOTIFY = 0x00002000;
        public const uint RIDI_PREPARSEDDATA = 0x20000005;
        public const uint RIDI_DEVICENAME = 0x20000007;
        public const uint RIDI_DEVICEINFO = 0x2000000b;
        public const int HIDP_STATUS_SUCCESS = 0x00110000;
        public const ushort XINPUT_LEFT_THUMB = 0x0040;
        public const ushort XINPUT_RIGHT_THUMB = 0x0080;
        private const int WM_SYSCOMMAND = 0x0112;
        private const int SC_CLOSE = 0xF060;

        // Alt+F4 on these opens the Shut Down dialog instead of closing anything.
        private static readonly string[] ShellClasses = { "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd" };

        [StructLayout(LayoutKind.Sequential)]
        public struct RAWINPUTDEVICE { public ushort usUsagePage; public ushort usUsage; public uint dwFlags; public IntPtr hwndTarget; }

        [StructLayout(LayoutKind.Sequential)]
        public struct RAWINPUTHEADER { public uint dwType; public uint dwSize; public IntPtr hDevice; public IntPtr wParam; }

        [StructLayout(LayoutKind.Sequential)]
        public struct XINPUT_GAMEPAD { public ushort wButtons; public byte bLeftTrigger; public byte bRightTrigger; public short sThumbLX; public short sThumbLY; public short sThumbRX; public short sThumbRY; }

        [StructLayout(LayoutKind.Sequential)]
        public struct XINPUT_STATE { public uint dwPacketNumber; public XINPUT_GAMEPAD Gamepad; }

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool RegisterRawInputDevices(RAWINPUTDEVICE[] devices, uint count, uint size);

        [DllImport("user32.dll")]
        public static extern uint GetRawInputData(IntPtr hRawInput, uint command, IntPtr data, ref uint size, uint headerSize);

        [DllImport("user32.dll", EntryPoint = "GetRawInputDeviceInfoW", CharSet = CharSet.Unicode)]
        private static extern uint GetRawInputDeviceInfo(IntPtr hDevice, uint command, IntPtr data, ref uint size);

        [DllImport("hid.dll")]
        public static extern int HidP_GetUsages(int reportType, ushort usagePage, ushort linkCollection, [Out] ushort[] usageList, ref uint usageLength, IntPtr preparsedData, IntPtr report, uint reportLength);

        [DllImport("xinput1_4.dll")]
        public static extern uint XInputGetState(uint userIndex, out XINPUT_STATE state);

        [DllImport("user32.dll")]
        private static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern int GetClassName(IntPtr hWnd, StringBuilder name, int max);

        [DllImport("user32.dll")]
        private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);

        [StructLayout(LayoutKind.Sequential)]
        private struct RECT { public int Left; public int Top; public int Right; public int Bottom; }

        private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool EnumWindows(EnumWindowsProc callback, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool IsIconic(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern IntPtr GetWindow(IntPtr hWnd, uint command);

        [DllImport("user32.dll")]
        private static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);

        [DllImport("user32.dll")]
        private static extern IntPtr MonitorFromWindow(IntPtr hWnd, uint flags);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool PostMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool AttachThreadInput(uint attach, uint attachTo, bool join);

        [DllImport("kernel32.dll")]
        private static extern uint GetCurrentThreadId();

        public static RAWINPUTDEVICE RawInputDevice(ushort page, ushort usage, IntPtr target)
        {
            var d = new RAWINPUTDEVICE();
            d.usUsagePage = page;
            d.usUsage = usage;
            d.dwFlags = RIDEV_INPUTSINK | RIDEV_DEVNOTIFY; // receive input even when not focused
            d.hwndTarget = target;
            return d;
        }

        public static string DeviceName(IntPtr hDevice)
        {
            uint chars = 0;
            GetRawInputDeviceInfo(hDevice, RIDI_DEVICENAME, IntPtr.Zero, ref chars);
            if (chars == 0) return null;
            IntPtr buffer = Marshal.AllocHGlobal((int)chars * 2);
            try
            {
                if ((int)GetRawInputDeviceInfo(hDevice, RIDI_DEVICENAME, buffer, ref chars) <= 0) return null;
                return Marshal.PtrToStringUni(buffer);
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
        }

        public static bool DeviceVidPid(IntPtr hDevice, out uint vid, out uint pid)
        {
            vid = pid = 0;
            uint size = 32; // sizeof(RID_DEVICE_INFO)
            IntPtr buffer = Marshal.AllocHGlobal((int)size);
            try
            {
                Marshal.WriteInt32(buffer, 0, (int)size);
                if ((int)GetRawInputDeviceInfo(hDevice, RIDI_DEVICEINFO, buffer, ref size) <= 0) return false;
                if (Marshal.ReadInt32(buffer, 4) != (int)RIM_TYPEHID) return false;
                vid = (uint)Marshal.ReadInt32(buffer, 8);
                pid = (uint)Marshal.ReadInt32(buffer, 12);
                return true;
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
        }

        // Returned memory belongs to the caller (Marshal.FreeHGlobal).
        public static IntPtr PreparsedData(IntPtr hDevice)
        {
            uint size = 0;
            GetRawInputDeviceInfo(hDevice, RIDI_PREPARSEDDATA, IntPtr.Zero, ref size);
            if (size == 0) return IntPtr.Zero;
            IntPtr buffer = Marshal.AllocHGlobal((int)size);
            if ((int)GetRawInputDeviceInfo(hDevice, RIDI_PREPARSEDDATA, buffer, ref size) <= 0)
            {
                Marshal.FreeHGlobal(buffer);
                return IntPtr.Zero;
            }
            return buffer;
        }

        private const uint GW_OWNER = 4;
        private const uint MONITOR_DEFAULTTONEAREST = 2;
        private const uint MONITOR_DEFAULTTOPRIMARY = 1;

        private static long Rank(IntPtr hWnd)
        {
            RECT rect;
            if (!GetWindowRect(hWnd, out rect)) return 0;
            long area = (long)(rect.Right - rect.Left) * (rect.Bottom - rect.Top);
            return MainWindow.Rank(area, MonitorFromWindow(hWnd, MONITOR_DEFAULTTONEAREST) == MonitorFromWindow(IntPtr.Zero, MONITOR_DEFAULTTOPRIMARY));
        }

        // The process's unowned window on another screen that ranks above the focused one, so a focused bottom screen
        // window closes the emulator while a dialog over the game shares its screen and still closes alone
        private static IntPtr MainWindowOf(IntPtr focused, uint pid)
        {
            var others = new List<KeyValuePair<IntPtr, long>>();
            IntPtr screen = MonitorFromWindow(focused, MONITOR_DEFAULTTONEAREST);
            EnumWindows(delegate (IntPtr hWnd, IntPtr lParam)
            {
                uint windowPid;
                GetWindowThreadProcessId(hWnd, out windowPid);
                if (windowPid == pid && hWnd != focused && IsWindowVisible(hWnd) && !IsIconic(hWnd) && GetWindow(hWnd, GW_OWNER) == IntPtr.Zero
                    && MonitorFromWindow(hWnd, MONITOR_DEFAULTTONEAREST) != screen)
                    others.Add(new KeyValuePair<IntPtr, long>(hWnd, Rank(hWnd)));
                return true;
            }, IntPtr.Zero);
            return MainWindow.Pick(focused, Rank(focused), others);
        }

        // Alt+F4 on the focused window, or on its app's bigger window on another screen when the focus is on a second
        // screen window like Cemu's GamePad View
        public static string CloseForegroundWindow()
        {
            IntPtr hWnd = GetForegroundWindow();
            if (hWnd == IntPtr.Zero) return "no focused window";
            var cls = new StringBuilder(256);
            GetClassName(hWnd, cls, cls.Capacity);
            string className = cls.ToString();
            if (Array.IndexOf(ShellClasses, className) >= 0) return "skipped desktop/taskbar (" + className + ")";
            uint pid;
            GetWindowThreadProcessId(hWnd, out pid);
            if (pid == (uint)Process.GetCurrentProcess().Id) return "skipped own window";
            string owner = "pid " + pid;
            try { owner = Process.GetProcessById((int)pid).ProcessName; } catch (Exception) { }
            IntPtr target = MainWindowOf(hWnd, pid);
            string which = target == hWnd ? "" : ", its main window since another of its windows had the focus";
            if (target != hWnd)
            {
                // melonDS crashes when its main window closes while its bottom screen window has the focus
                uint ignoredPid;
                uint focusedThread = GetWindowThreadProcessId(hWnd, out ignoredPid);
                uint ownThread = GetCurrentThreadId();
                bool attached = AttachThreadInput(ownThread, focusedThread, true);
                SetForegroundWindow(target);
                if (attached) AttachThreadInput(ownThread, focusedThread, false);
                Thread.Sleep(200);
            }
            if (!PostMessage(target, WM_SYSCOMMAND, new IntPtr(SC_CLOSE), IntPtr.Zero))
                return "close failed for " + owner + " (error " + Marshal.GetLastWin32Error() + ")";
            return "closed " + owner + " (" + className + which + ")";
        }

        public static bool IsElevated()
        {
            try
            {
                var identity = System.Security.Principal.WindowsIdentity.GetCurrent();
                return new System.Security.Principal.WindowsPrincipal(identity).IsInRole(System.Security.Principal.WindowsBuiltInRole.Administrator);
            }
            catch (Exception)
            {
                return false;
            }
        }
    }
}
