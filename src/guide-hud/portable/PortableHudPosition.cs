using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;

namespace GuideTestHud;

/// <summary>
/// Win32 same-coordinate-space HUD positioning &amp; clamping for portable releases,
/// including one-click magnetic top-right snapping to a secondary monitor.
/// Uses EnumDisplayMonitors + MonitorFromWindow + GetMonitorInfoW + GetDpiForMonitor + SetWindowPos
/// so all rectangles share the exact same Win32 coordinate space regardless of DPI scaling (100%–200%),
/// multi-monitor mixed-DPI setups, negative monitor coordinates, windowed game bounds, or display resizes.
/// </summary>
internal static class PortableHudPosition
{
    internal readonly record struct ScreenBox(int Left, int Top, int Right, int Bottom)
    {
        public int Width => Right - Left;
        public int Height => Bottom - Top;
    }

    internal readonly record struct MonitorEntry(IntPtr Handle, ScreenBox Work, ScreenBox Full, bool IsPrimary, double ScaleX, double ScaleY);

    internal sealed record DisplayPreference(string mode, int secondaryIndex = 0, string secondaryAnchor = "top_right");

    internal static readonly string[] ValidSecondaryAnchors = { "top_right", "top_left", "bottom_right", "bottom_left" };

    internal static string NormalizeAnchor(string? anchor) => anchor switch
    {
        "top_left" => "top_left",
        "bottom_right" => "bottom_right",
        "bottom_left" => "bottom_left",
        _ => "top_right",
    };

    internal static string NextAnchor(string? current)
    {
        var norm = NormalizeAnchor(current);
        var idx = Array.IndexOf(ValidSecondaryAnchors, norm);
        return ValidSecondaryAnchors[(idx + 1) % ValidSecondaryAnchors.Length];
    }

    internal static string AnchorLabel(string? anchor, bool en) => NormalizeAnchor(anchor) switch
    {
        "top_left" => en ? "Top-Left" : "左上",
        "bottom_right" => en ? "Bottom-Right" : "右下",
        "bottom_left" => en ? "Bottom-Left" : "左下",
        _ => en ? "Top-Right" : "右上",
    };

    private static readonly object PrefLock = new();
    private static DisplayPreference? cachedPref;
    private static volatile bool dockedOnSecondary;
    private static IntPtr lastGameMonitorHandle;

    /// <summary>True when the HUD is currently snapped to a secondary (non-game) monitor.</summary>
    internal static bool IsDockedOnSecondary => dockedOnSecondary;

    internal static DisplayPreference LoadPreference(string root)
    {
        lock (PrefLock)
        {
            if (cachedPref != null) return cachedPref;
            try
            {
                var p = Path.Combine(root, "hud-display-settings.json");
                if (File.Exists(p))
                {
                    var parsed = JsonSerializer.Deserialize<DisplayPreference>(File.ReadAllText(p));
                    if (parsed != null && (parsed.mode == "secondary" || parsed.mode == "game"))
                    {
                        cachedPref = new DisplayPreference(parsed.mode, Math.Max(0, parsed.secondaryIndex), NormalizeAnchor(parsed.secondaryAnchor));
                        return cachedPref;
                    }
                }
            }
            catch { }
            cachedPref = new DisplayPreference("game", 0, "top_right");
            return cachedPref;
        }
    }

    internal static void SavePreference(string root, DisplayPreference pref)
    {
        var clean = new DisplayPreference(pref.mode == "secondary" ? "secondary" : "game", Math.Max(0, pref.secondaryIndex), NormalizeAnchor(pref.secondaryAnchor));
        lock (PrefLock) cachedPref = clean;
        try
        {
            var p = Path.Combine(root, "hud-display-settings.json");
            HudUiPerf.WriteTextAtomicAsync(p, JsonSerializer.Serialize(clean));
        }
        catch { }
    }

    internal static void ResetPreferenceCacheForTests()
    {
        lock (PrefLock) cachedPref = null;
        dockedOnSecondary = false;
    }

    internal static (int X, int Y) ComputeClampedOrigin(
        ScreenBox monitorWork,
        ScreenBox monitorFull,
        ScreenBox? gameClient,
        int windowWidthPx,
        int windowHeightPx,
        double dpiScaleX,
        double dpiScaleY,
        bool magneticSecondaryTopRight = false,
        string secondaryAnchor = "top_right")
    {
        var sx = dpiScaleX > 0.25 && double.IsFinite(dpiScaleX) ? dpiScaleX : 1.0;
        var sy = dpiScaleY > 0.25 && double.IsFinite(dpiScaleY) ? dpiScaleY : 1.0;
        var w = Math.Max(100, windowWidthPx);
        var h = Math.Max(100, windowHeightPx);

        if (magneticSecondaryTopRight)
        {
            // Magnetic corner snap inside the secondary monitor's work area (clears taskbar; supports all 4 corners).
            var anchorNorm = NormalizeAnchor(secondaryAnchor);
            var isLeft = anchorNorm is "top_left" or "bottom_left";
            var isBottom = anchorNorm is "bottom_left" or "bottom_right";
            var snapEdgeX = Math.Max(4, (int)Math.Round(6 * sx));
            var snapEdgeY = Math.Max(4, (int)Math.Round(6 * sy));
            var sMinX = monitorWork.Left + snapEdgeX;
            var sMaxX = Math.Max(sMinX, monitorWork.Right - w - snapEdgeX);
            var sX = Math.Clamp(isLeft ? monitorWork.Left + snapEdgeX : monitorWork.Right - w - snapEdgeX, sMinX, sMaxX);

            var sMinY = monitorWork.Top + snapEdgeY;
            var sMaxY = Math.Max(sMinY, monitorWork.Bottom - h - snapEdgeY);
            var sY = Math.Clamp(isBottom ? monitorWork.Bottom - h - snapEdgeY : monitorWork.Top + snapEdgeY, sMinY, sMaxY);
            return (sX, sY);
        }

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

    internal static (MonitorEntry target, bool isSecondary, int secondaryCount, int activeSecondaryIndex) SelectTargetMonitor(
        IReadOnlyList<MonitorEntry> allMonitors,
        IntPtr gameMonitorHandle,
        DisplayPreference pref)
    {
        if (allMonitors == null || allMonitors.Count == 0)
            throw new InvalidOperationException("No monitors available");

        var gameMon = allMonitors.FirstOrDefault(m => m.Handle == gameMonitorHandle);
        if (gameMon.Handle == IntPtr.Zero)
            gameMon = allMonitors.FirstOrDefault(m => m.IsPrimary);
        if (gameMon.Handle == IntPtr.Zero)
            gameMon = allMonitors[0];

        var secondaries = allMonitors
            .Where(m => m.Handle != gameMon.Handle)
            .OrderBy(m => m.Full.Left)
            .ThenBy(m => m.Full.Top)
            .ToList();

        if (pref.mode == "secondary" && secondaries.Count > 0)
        {
            var idx = Math.Abs(pref.secondaryIndex) % secondaries.Count;
            return (secondaries[idx], true, secondaries.Count, idx);
        }

        return (gameMon, false, secondaries.Count, -1);
    }

    internal static DisplayPreference NextPreference(DisplayPreference current, int secondaryCount)
    {
        var anchor = NormalizeAnchor(current.secondaryAnchor);
        if (secondaryCount <= 0)
            return new DisplayPreference("game", 0, anchor);
        if (current.mode != "secondary")
            return new DisplayPreference("secondary", 0, anchor);
        var nextIdx = current.secondaryIndex + 1;
        if (nextIdx < secondaryCount)
            return new DisplayPreference("secondary", nextIdx, anchor);
        return new DisplayPreference("game", 0, anchor);
    }

    internal static int SecondaryMonitorCount(IntPtr selfHwnd)
    {
        try
        {
            var mons = EnumerateMonitors();
            if (mons.Count <= 1) return 0;
            IntPtr gameHwnd = IntPtr.Zero;
            using (var game = KnownBuilds.FirstLiveGame())
                gameHwnd = game?.MainWindowHandle ?? IntPtr.Zero;
            var hGameMon = gameHwnd != IntPtr.Zero
                ? MonitorFromWindow(gameHwnd, MONITOR_DEFAULTTONEAREST)
                : lastGameMonitorHandle;
            var (_, _, secCount, _) = SelectTargetMonitor(mons, hGameMon, new DisplayPreference("game", 0));
            return secCount;
        }
        catch { return 0; }
    }

    /// <summary>
    /// Cycles HUD target monitor (Game Screen -&gt; Secondary #1 [top-right magnetic] -&gt; ... -&gt; Game Screen).
    /// Returns false when only a single monitor is detected.
    /// </summary>
    internal static bool CycleDisplayMonitor(Window win, string root, ref string lastSignature)
    {
        var selfHwnd = new WindowInteropHelper(win).Handle;
        var secCount = SecondaryMonitorCount(selfHwnd);
        if (secCount <= 0)
        {
            var curSingle = LoadPreference(root);
            SavePreference(root, new DisplayPreference("game", 0, curSingle.secondaryAnchor));
            lastSignature = "";
            ClampWindow(win, ref lastSignature, root);
            return false;
        }
        var cur = LoadPreference(root);
        var next = NextPreference(cur, secCount);
        SavePreference(root, next);
        lastSignature = "";
        ClampWindow(win, ref lastSignature, root);
        return true;
    }

    /// <summary>
    /// Cycles the magnetic snap corner on secondary monitors (Top-Right -&gt; Top-Left -&gt; Bottom-Right -&gt; Bottom-Left)
    /// and immediately repositions the HUD if docked on a secondary monitor.
    /// </summary>
    internal static string CycleSecondaryAnchor(Window win, string root, ref string lastSignature)
    {
        var cur = LoadPreference(root);
        var nextAnchor = NextAnchor(cur.secondaryAnchor);
        SavePreference(root, cur with { secondaryAnchor = nextAnchor });
        lastSignature = "";
        ClampWindow(win, ref lastSignature, root);
        return nextAnchor;
    }

    private static List<MonitorEntry> EnumerateMonitors()
    {
        var list = new List<MonitorEntry>();
        MonitorEnumProc cb = (IntPtr hMon, IntPtr hdc, ref RECT rc, IntPtr data) =>
        {
            var mi = new MONITORINFO { cbSize = Marshal.SizeOf<MONITORINFO>() };
            if (GetMonitorInfoW(hMon, ref mi))
            {
                var (sx, sy) = QueryMonitorDpiScale(hMon);
                list.Add(new MonitorEntry(
                    hMon,
                    new ScreenBox(mi.rcWork.Left, mi.rcWork.Top, mi.rcWork.Right, mi.rcWork.Bottom),
                    new ScreenBox(mi.rcMonitor.Left, mi.rcMonitor.Top, mi.rcMonitor.Right, mi.rcMonitor.Bottom),
                    (mi.dwFlags & MONITORINFOF_PRIMARY) != 0,
                    sx,
                    sy));
            }
            return true;
        };
        EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, cb, IntPtr.Zero);
        GC.KeepAlive(cb);
        return list;
    }

    private static (double sx, double sy) QueryMonitorDpiScale(IntPtr hMon)
    {
        try
        {
            if (GetDpiForMonitor(hMon, MDT_EFFECTIVE_DPI, out var dx, out var dy) == 0 && dx >= 48 && dy >= 48)
                return (dx / 96.0, dy / 96.0);
        }
        catch { }
        return (1.0, 1.0);
    }

    internal static void ClampWindow(Window win, ref string lastSignature, string? root = null)
    {
        try
        {
            var selfHwnd = new WindowInteropHelper(win).Handle;
            if (selfHwnd == IntPtr.Zero) return;

            var dpi = VisualTreeHelper.GetDpi(win);
            var curSx = dpi.DpiScaleX > 0.25 ? dpi.DpiScaleX : 1.0;
            var curSy = dpi.DpiScaleY > 0.25 ? dpi.DpiScaleY : 1.0;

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

            var pref = LoadPreference(root ?? Hud.Root);
            // Never fall back to selfHwnd when the game exits: if HUD sits on the secondary monitor,
            // treating selfHwnd's monitor as the "game monitor" makes secondary selection flip back and
            // forth between primary and secondary every resize/DPI tick. Reuse the last live game monitor
            // handle (or IntPtr.Zero -> primary monitor) instead.
            IntPtr hBaseMon;
            if (gameHwnd != IntPtr.Zero)
            {
                hBaseMon = MonitorFromWindow(gameHwnd, MONITOR_DEFAULTTONEAREST);
                if (hBaseMon != IntPtr.Zero) lastGameMonitorHandle = hBaseMon;
            }
            else
            {
                hBaseMon = lastGameMonitorHandle;
            }

            ScreenBox work, full;
            bool useSecondary = false;
            int activeSecIdx = -1;
            double targetSx = curSx, targetSy = curSy;
            IntPtr targetMonHandle = hBaseMon;

            var allMons = EnumerateMonitors();
            if (allMons.Count > 0)
            {
                var (sel, isSec, _, secIdx) = SelectTargetMonitor(allMons, hBaseMon, pref);
                targetMonHandle = sel.Handle;
                work = sel.Work;
                full = sel.Full;
                useSecondary = isSec;
                activeSecIdx = secIdx;
                if (sel.ScaleX > 0.25 && sel.ScaleY > 0.25)
                {
                    targetSx = sel.ScaleX;
                    targetSy = sel.ScaleY;
                }
            }
            else
            {
                var mi = new MONITORINFO { cbSize = Marshal.SizeOf<MONITORINFO>() };
                if (hBaseMon == IntPtr.Zero || !GetMonitorInfoW(hBaseMon, ref mi))
                    return;
                work = new ScreenBox(mi.rcWork.Left, mi.rcWork.Top, mi.rcWork.Right, mi.rcWork.Bottom);
                full = new ScreenBox(mi.rcMonitor.Left, mi.rcMonitor.Top, mi.rcMonitor.Right, mi.rcMonitor.Bottom);
            }

            dockedOnSecondary = useSecondary;

            GetWindowRect(selfHwnd, out var selfRect);
            var rawW = selfRect.Right - selfRect.Left;
            var rawH = selfRect.Bottom - selfRect.Top;
            var dipW = win.ActualWidth > 0 ? win.ActualWidth : (double.IsNaN(win.Width) || win.Width <= 0 ? 404.0 : win.Width);
            var dipH = win.ActualHeight > 0 ? win.ActualHeight : (double.IsNaN(win.Height) || win.Height <= 0 ? win.MaxHeight : win.Height);
            var hCurMon = MonitorFromWindow(selfHwnd, MONITOR_DEFAULTTONEAREST);
            var crossDpiMove = hCurMon != targetMonHandle && (Math.Abs(targetSx - curSx) > 0.01 || Math.Abs(targetSy - curSy) > 0.01);
            var winW = !crossDpiMove && rawW >= 100 ? rawW : (int)Math.Ceiling(dipW * targetSx);
            var winH = !crossDpiMove && rawH >= 100 ? rawH : (int)Math.Ceiling(dipH * targetSy);

            var secAnchor = NormalizeAnchor(pref.secondaryAnchor);
            var (x, y) = ComputeClampedOrigin(
                work,
                full,
                useSecondary ? null : gameClient,
                winW,
                winH,
                targetSx,
                targetSy,
                magneticSecondaryTopRight: useSecondary,
                secondaryAnchor: secAnchor);
            var sig = $"{(useSecondary ? "sec:" + activeSecIdx + ":" + secAnchor : "game:" + gameHwnd)}|{targetMonHandle}|{work}|{(useSecondary ? "none" : gameClient?.ToString())}|{winW}x{winH}|{x},{y}";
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

        // 5. Secondary monitor magnetic 4-corner snap (right monitor, negative-X left monitor, top-taskbar work area)
        {
            var rightWork = new ScreenBox(3840, 0, 5760, 1040);
            var rightFull = new ScreenBox(3840, 0, 5760, 1080);
            var (rx, ry) = ComputeClampedOrigin(rightWork, rightFull, null, 404, 520, 1.0, 1.0, magneticSecondaryTopRight: true, secondaryAnchor: "top_right");
            if (rx != 5760 - 404 - 6 || ry != 6)
                throw new Exception($"Right secondary top_right snap mismatch: ({rx},{ry})");

            var (rtlX, rtlY) = ComputeClampedOrigin(rightWork, rightFull, null, 404, 520, 1.0, 1.0, magneticSecondaryTopRight: true, secondaryAnchor: "top_left");
            if (rtlX != 3840 + 6 || rtlY != 6)
                throw new Exception($"Right secondary top_left snap mismatch: ({rtlX},{rtlY})");

            var (rblX, rblY) = ComputeClampedOrigin(rightWork, rightFull, null, 404, 520, 1.0, 1.0, magneticSecondaryTopRight: true, secondaryAnchor: "bottom_left");
            if (rblX != 3840 + 6 || rblY != 1040 - 520 - 6)
                throw new Exception($"Right secondary bottom_left snap mismatch: ({rblX},{rblY})");

            var (rbrX, rbrY) = ComputeClampedOrigin(rightWork, rightFull, null, 404, 520, 1.0, 1.0, magneticSecondaryTopRight: true, secondaryAnchor: "bottom_right");
            if (rbrX != 5760 - 404 - 6 || rbrY != 1040 - 520 - 6)
                throw new Exception($"Right secondary bottom_right snap mismatch: ({rbrX},{rbrY})");

            var leftWorkTopTaskbar = new ScreenBox(-1920, 40, 0, 1080);
            var leftFull = new ScreenBox(-1920, 0, 0, 1080);
            var (lx, ly) = ComputeClampedOrigin(leftWorkTopTaskbar, leftFull, null, 404, 520, 1.0, 1.0, magneticSecondaryTopRight: true, secondaryAnchor: "top_right");
            if (lx != -404 - 6 || ly != 46)
                throw new Exception($"Left secondary magnetic snap mismatch: ({lx},{ly})");

            var (ltlX, ltlY) = ComputeClampedOrigin(leftWorkTopTaskbar, leftFull, null, 404, 520, 1.0, 1.0, magneticSecondaryTopRight: true, secondaryAnchor: "top_left");
            if (ltlX != -1920 + 6 || ltlY != 46)
                throw new Exception($"Left secondary top_left snap mismatch: ({ltlX},{ltlY})");

            if (NextAnchor("top_right") != "top_left" || NextAnchor("top_left") != "bottom_right" || NextAnchor("bottom_right") != "bottom_left" || NextAnchor("bottom_left") != "top_right")
                throw new Exception("Secondary anchor cycle order mismatch");
        }

        // 6. Monitor selection & cycling across 1, 2, and 3 monitors
        {
            var mGame = new MonitorEntry((IntPtr)1, new ScreenBox(0, 0, 3840, 2120), new ScreenBox(0, 0, 3840, 2160), true, 1.5, 1.5);
            var mSecA = new MonitorEntry((IntPtr)2, new ScreenBox(3840, 0, 5760, 1040), new ScreenBox(3840, 0, 5760, 1080), false, 1.0, 1.0);
            var mSecB = new MonitorEntry((IntPtr)3, new ScreenBox(-2560, 0, 0, 1400), new ScreenBox(-2560, 0, 0, 1440), false, 1.25, 1.25);

            // 1 monitor: secondary request falls back safely to game monitor
            var (t1, isSec1, sc1, _) = SelectTargetMonitor(new[] { mGame }, (IntPtr)1, new DisplayPreference("secondary", 0));
            if (t1.Handle != (IntPtr)1 || isSec1 || sc1 != 0)
                throw new Exception("Single-monitor fallback failed");

            // 2 monitors: game -> sec0 -> game
            var p0 = new DisplayPreference("game", 0);
            var p1 = NextPreference(p0, 1);
            var p2 = NextPreference(p1, 1);
            if (p1.mode != "secondary" || p1.secondaryIndex != 0 || p2.mode != "game")
                throw new Exception($"2-monitor toggle cycle failed: {p1} -> {p2}");
            var (t2, isSec2, sc2, idx2) = SelectTargetMonitor(new[] { mGame, mSecA }, (IntPtr)1, p1);
            if (t2.Handle != (IntPtr)2 || !isSec2 || sc2 != 1 || idx2 != 0)
                throw new Exception("2-monitor secondary selection failed");

            // 3 monitors: deterministic left-to-right ordering (mSecB [-2560..0] then mSecA [3840..5760])
            var (t3a, _, sc3, idx3a) = SelectTargetMonitor(new[] { mGame, mSecA, mSecB }, (IntPtr)1, new DisplayPreference("secondary", 0));
            var (t3b, _, _, idx3b) = SelectTargetMonitor(new[] { mGame, mSecA, mSecB }, (IntPtr)1, new DisplayPreference("secondary", 1));
            if (sc3 != 2 || t3a.Handle != (IntPtr)3 || idx3a != 0 || t3b.Handle != (IntPtr)2 || idx3b != 1)
                throw new Exception("3-monitor deterministic secondary ordering failed");
            var c1 = NextPreference(new DisplayPreference("secondary", 0), 2);
            var c2 = NextPreference(c1, 2);
            if (c1.mode != "secondary" || c1.secondaryIndex != 1 || c2.mode != "game")
                throw new Exception($"3-monitor cycle failed: {c1} -> {c2}");

            // Game-exited stability: passing IntPtr.Zero (never selfHwnd) always anchors on primary,
            // so secondary stays pinned on mSecA instead of ping-ponging between mGame and mSecA.
            var (exited1, exitedSec1, _, _) = SelectTargetMonitor(new[] { mGame, mSecA }, IntPtr.Zero, new DisplayPreference("secondary", 0));
            var (exited2, exitedSec2, _, _) = SelectTargetMonitor(new[] { mGame, mSecA }, IntPtr.Zero, new DisplayPreference("secondary", 0));
            if (exited1.Handle != (IntPtr)2 || !exitedSec1 || exited2.Handle != (IntPtr)2 || !exitedSec2)
                throw new Exception($"Game-exit secondary selection unstable: {exited1.Handle}/{exited2.Handle}");
        }

        // 7. Display preference persistence round-trip
        {
            var tmpDir = Path.Combine(Path.GetTempPath(), "wg-hud-disp-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tmpDir);
            try
            {
                ResetPreferenceCacheForTests();
                if (LoadPreference(tmpDir).mode != "game") throw new Exception("Default display preference must be game");
                var prefPath = Path.Combine(tmpDir, "hud-display-settings.json");
                // Legacy preference without secondaryAnchor defaults cleanly to top_right
                File.WriteAllText(prefPath, "{\"mode\":\"secondary\",\"secondaryIndex\":1}");
                ResetPreferenceCacheForTests();
                var loadedLegacy = LoadPreference(tmpDir);
                if (loadedLegacy.mode != "secondary" || loadedLegacy.secondaryIndex != 1 || loadedLegacy.secondaryAnchor != "top_right")
                    throw new Exception($"Legacy display preference reload mismatch: {loadedLegacy}");

                // Custom secondaryAnchor persists across reloads and monitor toggles
                File.WriteAllText(prefPath, JsonSerializer.Serialize(new DisplayPreference("secondary", 0, "top_left")));
                ResetPreferenceCacheForTests();
                var loaded = LoadPreference(tmpDir);
                if (loaded.mode != "secondary" || loaded.secondaryIndex != 0 || loaded.secondaryAnchor != "top_left")
                    throw new Exception($"Display preference reload mismatch: {loaded}");
                if (NextPreference(loaded, 1).secondaryAnchor != "top_left")
                    throw new Exception("NextPreference lost secondaryAnchor");
            }
            finally
            {
                ResetPreferenceCacheForTests();
                try { Directory.Delete(tmpDir, true); } catch { }
            }
        }
    }

    private const uint MONITOR_DEFAULTTONEAREST = 2;
    private const uint MONITORINFOF_PRIMARY = 1;
    private const int MDT_EFFECTIVE_DPI = 0;
    private const uint SWP_NOSIZE = 0x0001;
    private const uint SWP_NOZORDER = 0x0004;
    private const uint SWP_NOACTIVATE = 0x0010;

    private delegate bool MonitorEnumProc(IntPtr hMonitor, IntPtr hdcMonitor, ref RECT lprcMonitor, IntPtr dwData);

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

    [DllImport("user32.dll")] private static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr lprcClip, MonitorEnumProc lpfnEnum, IntPtr dwData);
    [DllImport("user32.dll")] private static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint dwFlags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern bool GetMonitorInfoW(IntPtr hMonitor, ref MONITORINFO lpmi);
    [DllImport("shcore.dll")] private static extern int GetDpiForMonitor(IntPtr hmonitor, int dpiType, out uint dpiX, out uint dpiY);
    [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] private static extern bool GetClientRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] private static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);
    [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
}
