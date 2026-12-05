using System;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;

namespace GuideTestHud;

/// <summary>
/// Win32 same-coordinate-space HUD positioning & clamping for portable releases.
/// Uses MonitorFromWindow + GetMonitorInfoW + GetClientRect/ClientToScreen + GetWindowRect + SetWindowPos
/// so all rectangles share the exact same Win32 coordinate space regardless of DPI scaling (100%–200%),
/// multi-monitor mixed-DPI setups, negative monitor coordinates, windowed game bounds, or VM display resizes.
/// </summary>
internal static class PortableHudPosition
{
    internal readonly record struct ScreenBox(int Left, int Top, int Right, int Bottom)
    {
        public int Width => Right - Left;
        public int Height => Bottom - Top;
    }

    internal static (int X, int Y) ComputeClampedOrigin(
        ScreenBox monitorWork,
        ScreenBox monitorFull,
        ScreenBox? gameClient,
        int windowWidthPx,
        int windowHeightPx,
        double dpiScaleX,
        double dpiScaleY)
    {
        var sx = dpiScaleX > 0.25 && double.IsFinite(dpiScaleX) ? dpiScaleX : 1.0;
        var sy = dpiScaleY > 0.25 && double.IsFinite(dpiScaleY) ? dpiScaleY : 1.0;
        var w = Math.Max(100, windowWidthPx);
        var h = Math.Max(100, windowHeightPx);

        var anchor = monitorWork;
        if (gameClient is { } gc && gc.Width >= 640 && gc.Height >= 360)
        {
            var coversMonitor = gc.Left <= monitorFull.Left + 4 && gc.Top <= monitorFull.Top + 4
                && gc.Right >= monitorFull.Right - 4 && gc.Bottom >= monitorFull.Bottom - 4;
            var clipBase = coversMonitor ? monitorFull : monitorWork;
            var inter = new ScreenBox(
                Math.Max(gc.Left, clipBase.Left),
                Math.Max(gc.Top, clipBase.Top),
                Math.Min(gc.Right, clipBase.Right),
                Math.Min(gc.Bottom, clipBase.Bottom));
            if (inter.Width >= Math.Min(w + 24, 440) && inter.Height >= 240)
                anchor = inter;
        }

        var marginSide = Math.Max(8, (int)Math.Round(12 * sx));
        var marginRight = Math.Max(12, (int)Math.Round(16 * sx));
        var marginVert = Math.Max(8, (int)Math.Round(12 * sy));
        // Clear top-right NVIDIA FPS / performance overlay (~52 DIPs)
        var topClearance = Math.Max(20, (int)Math.Round(52 * sy));

        var minX = anchor.Left + marginSide;
        var maxX = Math.Max(minX, anchor.Right - w - marginSide);
        var x = Math.Clamp(anchor.Right - w - marginRight, minX, maxX);

        var minY = anchor.Top + marginVert;
        var maxY = Math.Max(minY, anchor.Bottom - h - marginVert);
        var y = Math.Clamp(anchor.Top + topClearance, minY, maxY);

        return (x, y);
    }

    internal static void ClampWindow(Window win, ref string lastSignature)
    {
        try
        {
            var selfHwnd = new WindowInteropHelper(win).Handle;
            if (selfHwnd == IntPtr.Zero) return;

            var dpi = VisualTreeHelper.GetDpi(win);
            var sx = dpi.DpiScaleX > 0.25 ? dpi.DpiScaleX : 1.0;
            var sy = dpi.DpiScaleY > 0.25 ? dpi.DpiScaleY : 1.0;

            IntPtr gameHwnd = IntPtr.Zero;
            ScreenBox? gameClient = null;
            using (var game = KnownBuilds.FirstLiveGame())
            {
                gameHwnd = game?.MainWindowHandle ?? IntPtr.Zero;
                if (gameHwnd != IntPtr.Zero && !IsIconic(gameHwnd)
                    && GetClientRect(gameHwnd, out var cr) && cr.Right >= 640 && cr.Bottom >= 360)
                {
                    var pt = new POINT { X = 0, Y = 0 };
                    if (ClientToScreen(gameHwnd, ref pt))
                        gameClient = new ScreenBox(pt.X, pt.Y, pt.X + cr.Right, pt.Y + cr.Bottom);
                }
            }

            var targetHwnd = gameHwnd != IntPtr.Zero ? gameHwnd : selfHwnd;
            var hMon = MonitorFromWindow(targetHwnd, MONITOR_DEFAULTTONEAREST);
            var mi = new MONITORINFO { cbSize = Marshal.SizeOf<MONITORINFO>() };
            if (hMon == IntPtr.Zero || !GetMonitorInfoW(hMon, ref mi))
                return;

            var work = new ScreenBox(mi.rcWork.Left, mi.rcWork.Top, mi.rcWork.Right, mi.rcWork.Bottom);
            var full = new ScreenBox(mi.rcMonitor.Left, mi.rcMonitor.Top, mi.rcMonitor.Right, mi.rcMonitor.Bottom);

            GetWindowRect(selfHwnd, out var selfRect);
            var rawW = selfRect.Right - selfRect.Left;
            var rawH = selfRect.Bottom - selfRect.Top;
            var dipW = win.ActualWidth > 0 ? win.ActualWidth : (double.IsNaN(win.Width) || win.Width <= 0 ? 404.0 : win.Width);
            var dipH = win.ActualHeight > 0 ? win.ActualHeight : (double.IsNaN(win.Height) || win.Height <= 0 ? win.MaxHeight : win.Height);
            var winW = rawW >= 100 ? rawW : (int)Math.Ceiling(dipW * sx);
            var winH = rawH >= 100 ? rawH : (int)Math.Ceiling(dipH * sy);

            var (x, y) = ComputeClampedOrigin(work, full, gameClient, winW, winH, sx, sy);
            var sig = $"{gameHwnd}|{work}|{gameClient}|{winW}x{winH}|{x},{y}";
            if (sig == lastSignature && selfRect.Left == x && selfRect.Top == y)
                return;

            SetWindowPos(selfHwnd, IntPtr.Zero, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
            lastSignature = sig;
        }
        catch { }
    }

    internal static void Tests()
    {
        // 1. Single-monitor 1080p / 1440p / 4K across 100% / 125% / 150% / 200% DPI scaling
        var singleCases = new (int W, int H, double Scale)[]
        {
            (1920, 1080, 1.0), (1920, 1080, 1.25), (1920, 1080, 1.5), (1920, 1080, 2.0),
            (2560, 1440, 1.0), (2560, 1440, 1.25), (2560, 1440, 1.5),
            (3840, 2160, 1.5), (3840, 2160, 2.0),
        };
        foreach (var (sw, sh, sc) in singleCases)
        {
            var work = new ScreenBox(0, 0, sw, sh - 40);
            var full = new ScreenBox(0, 0, sw, sh);
            var winW = (int)Math.Ceiling(404 * sc);
            var winH = (int)Math.Ceiling(520 * sc);
            var (x, y) = ComputeClampedOrigin(work, full, full, winW, winH, sc, sc);
            if (x < work.Left || x + winW > full.Right - 8)
                throw new Exception($"Single-screen HUD out of bounds ({sw}x{sh} @{sc:0.00}x): x={x}, w={winW}");
            if (y < full.Top || y + winH > full.Bottom)
                throw new Exception($"Single-screen HUD Y out of bounds ({sw}x{sh} @{sc:0.00}x): y={y}, h={winH}");
        }

        // 2. Dual-monitor mixed DPI: Primary 1080p@100%, Secondary Game Monitor [1920..4480] 1440p@150%
        {
            var mon2Work = new ScreenBox(1920, 0, 4480, 1400);
            var mon2Full = new ScreenBox(1920, 0, 4480, 1440);
            var winW = (int)Math.Ceiling(404 * 1.5);
            var winH = (int)Math.Ceiling(520 * 1.5);
            var (x, _) = ComputeClampedOrigin(mon2Work, mon2Full, mon2Full, winW, winH, 1.5, 1.5);
            if (x < 1920 + 12 || x + winW > 4480 - 12)
                throw new Exception($"Secondary mixed-DPI monitor clamp failed: x={x}, w={winW}");
        }

        // 3. Negative-coordinate left secondary monitor [-2560..0, 0..1440] @ 125%
        {
            var leftWork = new ScreenBox(-2560, 0, 0, 1400);
            var leftFull = new ScreenBox(-2560, 0, 0, 1440);
            var winW = (int)Math.Ceiling(404 * 1.25);
            var winH = (int)Math.Ceiling(500 * 1.25);
            var (x, _) = ComputeClampedOrigin(leftWork, leftFull, null, winW, winH, 1.25, 1.25);
            if (x < -2560 + 12 || x + winW > 0 - 12)
                throw new Exception($"Negative-coordinate monitor clamp failed: x={x}, w={winW}");
        }

        // 4. Windowed game [100..2020, 80..1160] on 2560x1440 desktop -> stays inside game right edge
        {
            var monWork = new ScreenBox(0, 0, 2560, 1400);
            var monFull = new ScreenBox(0, 0, 2560, 1440);
            var gameRect = new ScreenBox(100, 80, 2020, 1160);
            var (x, y) = ComputeClampedOrigin(monWork, monFull, gameRect, 404, 500, 1.0, 1.0);
            if (x < 100 + 12 || x + 404 > 2020 - 12 || y < 80)
                throw new Exception($"Windowed game clamp failed: x={x}, y={y}");
        }
    }

    private const uint MONITOR_DEFAULTTONEAREST = 2;
    private const uint SWP_NOSIZE = 0x0001;
    private const uint SWP_NOZORDER = 0x0004;
    private const uint SWP_NOACTIVATE = 0x0010;

    [StructLayout(LayoutKind.Sequential)]
    private struct RECT { public int Left, Top, Right, Bottom; }

    [StructLayout(LayoutKind.Sequential)]
    private struct POINT { public int X, Y; }

    [StructLayout(LayoutKind.Sequential)]
    private struct MONITORINFO
    {
        public int cbSize;
        public RECT rcMonitor;
        public RECT rcWork;
        public uint dwFlags;
    }

    [DllImport("user32.dll")] private static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint dwFlags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern bool GetMonitorInfoW(IntPtr hMonitor, ref MONITORINFO lpmi);
    [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] private static extern bool GetClientRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] private static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);
    [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
}
