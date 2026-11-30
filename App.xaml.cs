using System.IO;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using GameModeExtremeWin.Services;
using GameModeExtremeWin.UI;

namespace GameModeExtremeWin;

public partial class App : System.Windows.Application
{
    private const string MutexName = @"Local\GameModeExtreme_SingleInstance_v1";
    private const string WakeEventName = @"Local\GameModeExtreme_BringToFront_v1";

    private Mutex? _mutex;
    private EventWaitHandle? _wakeEvent;
    private RegisteredWaitHandle? _wakeReg;

    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);

        if (GameModeAgentCli.IsAgentCliInvocation(e.Args))
        {
            int code = GameModeAgentCli.Run(e.Args);
            Shutdown(code);
            return;
        }

        int icoIdx = Array.FindIndex(e.Args, a => a.Equals("--export-icon", StringComparison.OrdinalIgnoreCase));
        if (icoIdx >= 0 && icoIdx + 1 < e.Args.Length)
        {
            IconGenerator.SaveIconFile(e.Args[icoIdx + 1]);
            Shutdown(0);
            return;
        }

        int previewIdx = Array.FindIndex(e.Args, a => a.Equals("--render-preview", StringComparison.OrdinalIgnoreCase));
        if (previewIdx >= 0 && previewIdx + 1 < e.Args.Length)
        {
            RenderPreview(e.Args[previewIdx + 1]);
            Shutdown(0);
            return;
        }

        _mutex = new Mutex(true, MutexName, out bool createdNew);
        if (!createdNew)
        {
            try
            {
                using var existing = EventWaitHandle.OpenExisting(WakeEventName);
                existing.Set();
            }
            catch { }
            Shutdown(0);
            return;
        }

        var win = new MainWindow();
        MainWindow = win;

        _wakeEvent = new EventWaitHandle(false, EventResetMode.AutoReset, WakeEventName);
        _wakeReg = ThreadPool.RegisterWaitForSingleObject(_wakeEvent, (_, _) =>
        {
            Dispatcher.BeginInvoke(() =>
            {
                if (win.WindowState == WindowState.Minimized) win.WindowState = WindowState.Normal;
                win.Activate();
                var hwnd = new System.Windows.Interop.WindowInteropHelper(win).Handle;
                if (hwnd != IntPtr.Zero)
                {
                    ShowWindow(hwnd, 9); // SW_RESTORE
                    SetForegroundWindow(hwnd);
                }
            });
        }, null, Timeout.Infinite, executeOnlyOnce: false);

        win.Show();
    }

    private static void RenderPreview(string outputDir)
    {
        Directory.CreateDirectory(outputDir);
        var win = new MainWindow(previewMode: true);
        win.WindowStartupLocation = WindowStartupLocation.Manual;
        win.Left = -32000;
        win.Top = -32000;
        win.ShowInTaskbar = false;
        win.Show();

        // Pump WPF dispatcher briefly so Window_Loaded async telemetry + dry-run populate cleanly
        var deadline = DateTime.UtcNow.AddMilliseconds(2800);
        while (DateTime.UtcNow < deadline)
        {
            var frame = new System.Windows.Threading.DispatcherFrame();
            System.Windows.Threading.Dispatcher.CurrentDispatcher.BeginInvoke(
                System.Windows.Threading.DispatcherPriority.Background,
                new Action(() => frame.Continue = false));
            System.Windows.Threading.Dispatcher.PushFrame(frame);
            Thread.Sleep(25);
        }

        for (int tab = 0; tab < 7; tab++)
        {
            win.SelectNavIndex(tab);
            win.UpdateLayout();
            var rtb = new RenderTargetBitmap(
                (int)Math.Ceiling(win.ActualWidth * 1.5),
                (int)Math.Ceiling(win.ActualHeight * 1.5),
                144, 144, PixelFormats.Pbgra32);
            rtb.Render(win);
            var enc = new PngBitmapEncoder();
            enc.Frames.Add(BitmapFrame.Create(rtb));
            using var fs = File.Create(Path.Combine(outputDir, $"tab_{tab}.png"));
            enc.Save(fs);
        }
        win.Close();
    }

    protected override void OnExit(ExitEventArgs e)
    {
        try { _wakeReg?.Unregister(null); } catch { }
        try { _wakeEvent?.Dispose(); } catch { }
        try { _mutex?.ReleaseMutex(); _mutex?.Dispose(); } catch { }
        base.OnExit(e);
    }
}
