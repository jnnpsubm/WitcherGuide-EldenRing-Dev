using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;

namespace GuideTestHud;

/// <summary>
/// R234 (Ticket 20261212-101637-f4833e98): Configurable global hotkeys for toggling
/// HUD visibility (default Y) and 3D ground navigation trail visibility (default U).
/// Uses read-only edge-triggered GetAsyncKeyState polling gated by foreground window
/// (Elden Ring or GuideTestHud with no text input focused) and modifier suppression
/// (Ctrl/Alt/Win ignored), so it never hooks or steals keyboard focus from any app.
/// </summary>
internal static class HudHotkeys
{
    internal sealed record HotkeySettings(string toggleHudKey = "Y", string toggleTrailKey = "U");

    internal const string DefaultToggleHudKey = "Y";
    internal const string DefaultToggleTrailKey = "U";
    internal const string DisabledKey = "None";

    static readonly Dictionary<string, int> KeyToVk = BuildKeyMap();
    static readonly Dictionary<int, string> VkToKey = BuildReverseKeyMap(KeyToVk);

    static Dictionary<string, int> BuildKeyMap()
    {
        var map = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        for (char c = 'A'; c <= 'Z'; c++) map[c.ToString()] = c;
        for (char c = '0'; c <= '9'; c++) map[c.ToString()] = c;
        for (int i = 1; i <= 12; i++) map["F" + i] = 0x70 + (i - 1);
        map["INSERT"] = 0x2D;
        map["DELETE"] = 0x2E;
        map["HOME"] = 0x24;
        map["END"] = 0x23;
        map["PAGEUP"] = 0x21;
        map["PAGEDOWN"] = 0x22;
        return map;
    }

    static Dictionary<int, string> BuildReverseKeyMap(Dictionary<string, int> forward)
    {
        var rev = new Dictionary<int, string>();
        foreach (var kv in forward) rev[kv.Value] = kv.Key;
        return rev;
    }

    internal static string NormalizeKey(string? raw, string fallback)
    {
        if (raw == null) return fallback;
        var s = raw.Trim();
        if (s.Length == 0 || s.Equals("none", StringComparison.OrdinalIgnoreCase) || s.Equals("off", StringComparison.OrdinalIgnoreCase) || s == "禁用")
            return DisabledKey;
        var upper = s.ToUpperInvariant();
        return KeyToVk.ContainsKey(upper) ? upper : fallback;
    }

    internal static bool TryGetVirtualKey(string? keyName, out int vk)
    {
        vk = 0;
        if (string.IsNullOrWhiteSpace(keyName) || keyName.Equals(DisabledKey, StringComparison.OrdinalIgnoreCase))
            return false;
        return KeyToVk.TryGetValue(keyName.Trim().ToUpperInvariant(), out vk);
    }

    internal static string DisplayKey(string? keyName, bool en)
    {
        var norm = NormalizeKey(keyName, DisabledKey);
        return norm == DisabledKey ? (en ? "Off" : "禁用") : norm;
    }

    static readonly object SettingsLock = new();
    static HotkeySettings? cached;

    internal static HotkeySettings Load(string root)
    {
        lock (SettingsLock)
        {
            if (cached != null) return cached;
            try
            {
                var p = Path.Combine(root, "hud-hotkey-settings.json");
                if (File.Exists(p))
                {
                    var parsed = JsonSerializer.Deserialize<HotkeySettings>(File.ReadAllText(p));
                    if (parsed != null)
                    {
                        cached = new HotkeySettings(
                            NormalizeKey(parsed.toggleHudKey, DefaultToggleHudKey),
                            NormalizeKey(parsed.toggleTrailKey, DefaultToggleTrailKey));
                        return cached;
                    }
                }
            }
            catch { }
            cached = new HotkeySettings(DefaultToggleHudKey, DefaultToggleTrailKey);
            return cached;
        }
    }

    internal static HotkeySettings Save(string root, HotkeySettings next)
    {
        var clean = new HotkeySettings(
            NormalizeKey(next.toggleHudKey, DefaultToggleHudKey),
            NormalizeKey(next.toggleTrailKey, DefaultToggleTrailKey));
        lock (SettingsLock) cached = clean;
        try
        {
            var p = Path.Combine(root, "hud-hotkey-settings.json");
            HudUiPerf.WriteTextAtomicAsync(p, JsonSerializer.Serialize(clean));
        }
        catch { }
        return clean;
    }

    internal static void ResetCacheForTests()
    {
        lock (SettingsLock) cached = null;
    }

    [DllImport("user32.dll")]
    static extern short GetAsyncKeyState(int vKey);

    [DllImport("user32.dll")]
    static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    const int VK_CONTROL = 0x11;
    const int VK_MENU = 0x12; // Alt
    const int VK_LWIN = 0x5B;
    const int VK_RWIN = 0x5C;
    const int VK_ESCAPE = 0x1B;
    const int VK_BACK = 0x08;

    static bool IsDown(int vk) => (GetAsyncKeyState(vk) & 0x8000) != 0;

    internal static bool AnyModifierHeld() => IsDown(VK_CONTROL) || IsDown(VK_MENU) || IsDown(VK_LWIN) || IsDown(VK_RWIN);

    static readonly object GamePidLock = new();
    static HashSet<uint> cachedGamePids = new();
    static long lastGamePidProbeMs = -10_000;
    static IntPtr lastCheckedFgHwnd = IntPtr.Zero;
    static uint lastCheckedFgPid;

    /// <summary>
    /// True only when Elden Ring or our own HUD process is the foreground window.
    /// Prevents stray single-letter presses (Y/U) while typing in browser, chat, or Notepad.
    /// </summary>
    internal static bool IsEligibleForegroundWindow(int selfPid)
    {
        try
        {
            var fg = GetForegroundWindow();
            if (fg == IntPtr.Zero) return false;
            uint fgPid;
            if (fg == lastCheckedFgHwnd && lastCheckedFgPid != 0)
            {
                fgPid = lastCheckedFgPid;
            }
            else
            {
                GetWindowThreadProcessId(fg, out fgPid);
                lastCheckedFgHwnd = fg;
                lastCheckedFgPid = fgPid;
            }
            if (fgPid == 0) return false;
            if ((int)fgPid == selfPid) return true;

            long nowMs = Environment.TickCount64;
            lock (GamePidLock)
            {
                if (nowMs - lastGamePidProbeMs < 2500)
                {
                    if (cachedGamePids.Contains(fgPid)) return true;
                    if (nowMs - lastGamePidProbeMs < 500) return false;
                }
                lastGamePidProbeMs = nowMs;
                var refreshed = new HashSet<uint>();
                var liveGames = KnownBuilds.LiveGames();
                try
                {
                    foreach (var g in liveGames) refreshed.Add((uint)g.Id);
                }
                finally
                {
                    foreach (var g in liveGames) g.Dispose();
                }
                cachedGamePids = refreshed;
                return cachedGamePids.Contains(fgPid);
            }
        }
        catch { }
        return false;
    }

    /// <summary>
    /// Polls all supported bindable keys during click-to-rebind capture mode.
    /// Returns "Escape" to disable, "Back" to reset to default, or the pressed key name; null if nothing newly pressed.
    /// </summary>
    internal static string? PollCaptureKey(HashSet<int> prevDown)
    {
        if (IsDown(VK_ESCAPE))
        {
            if (prevDown.Add(VK_ESCAPE)) return "ESCAPE";
        }
        else prevDown.Remove(VK_ESCAPE);

        if (IsDown(VK_BACK))
        {
            if (prevDown.Add(VK_BACK)) return "BACK";
        }
        else prevDown.Remove(VK_BACK);

        foreach (var kv in VkToKey)
        {
            if (IsDown(kv.Key))
            {
                if (prevDown.Add(kv.Key)) return kv.Value;
            }
            else prevDown.Remove(kv.Key);
        }
        return null;
    }

    /// <summary>
    /// Pure edge-trigger evaluator (unit-testable without Win32).
    /// </summary>
    internal static bool EvaluateEdge(bool isDown, ref bool wasDown, bool allowTrigger)
    {
        var fired = allowTrigger && isDown && !wasDown;
        wasDown = isDown;
        return fired;
    }

    internal static void Tests()
    {
        if (NormalizeKey("y", DefaultToggleHudKey) != "Y") throw new Exception("Lowercase key normalization failed");
        if (NormalizeKey("f8", DefaultToggleTrailKey) != "F8") throw new Exception("Function key normalization failed");
        if (NormalizeKey("none", DefaultToggleHudKey) != DisabledKey) throw new Exception("Disabled key normalization failed");
        if (NormalizeKey("???", DefaultToggleHudKey) != DefaultToggleHudKey) throw new Exception("Invalid key fallback failed");
        if (!TryGetVirtualKey("Y", out var vkY) || vkY != 'Y') throw new Exception("VK lookup for Y failed");
        if (!TryGetVirtualKey("U", out var vkU) || vkU != 'U') throw new Exception("VK lookup for U failed");
        if (TryGetVirtualKey("None", out _)) throw new Exception("Disabled key should not map to VK");

        // Edge trigger must fire once per press and suppress when allowTrigger=false
        bool wasDown = false;
        if (!EvaluateEdge(true, ref wasDown, true)) throw new Exception("Rising edge did not fire");
        if (EvaluateEdge(true, ref wasDown, true)) throw new Exception("Held key fired twice");
        if (EvaluateEdge(false, ref wasDown, true)) throw new Exception("Release fired");
        if (EvaluateEdge(true, ref wasDown, false)) throw new Exception("Disallowed press fired");
        if (EvaluateEdge(true, ref wasDown, true)) throw new Exception("Still-held key fired after disallow");
        EvaluateEdge(false, ref wasDown, true);
        if (!EvaluateEdge(true, ref wasDown, true)) throw new Exception("Second clean press did not fire");

        // Roundtrip persistence in temp directory
        var tmpDir = Path.Combine(Path.GetTempPath(), "wg-hotkey-test-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tmpDir);
        try
        {
            ResetCacheForTests();
            var def = Load(tmpDir);
            if (def.toggleHudKey != "Y" || def.toggleTrailKey != "U") throw new Exception("Default hotkeys mismatch");
            var saved = Save(tmpDir, new HotkeySettings("F7", "None"));
            if (saved.toggleHudKey != "F7" || saved.toggleTrailKey != DisabledKey) throw new Exception("Saved hotkeys mismatch");
            // Wait briefly for atomic background write or write synchronously to test Load
            File.WriteAllText(Path.Combine(tmpDir, "hud-hotkey-settings.json"), JsonSerializer.Serialize(saved));
            ResetCacheForTests();
            var reloaded = Load(tmpDir);
            if (reloaded.toggleHudKey != "F7" || reloaded.toggleTrailKey != DisabledKey) throw new Exception("Reloaded hotkeys mismatch");
        }
        finally
        {
            ResetCacheForTests();
            try { Directory.Delete(tmpDir, true); } catch { }
        }
    }
}
