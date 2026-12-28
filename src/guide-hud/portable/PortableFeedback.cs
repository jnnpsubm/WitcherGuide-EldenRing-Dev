using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace GuideTestHud;

/// <summary>
/// Portable / external-user feedback packager.
/// Writes sanitized, tamper-evident single-file .wgfb.zip packages to &lt;installDir&gt;\user-feedback\
/// (strictly isolated from developer local feedback directories and stripped of all SteamIDs,
/// save files, and local Windows username paths).
/// </summary>
static class PortableFeedback
{
    public const int SchemaVersion = 1;
    public const string FormatId = "witcherguide-external-feedback";
    public const string OriginId = "external_user";

    private static readonly UTF8Encoding Utf8NoBom = new(false);
    private static readonly JsonSerializerOptions ReadableJson = new()
    {
        WriteIndented = true,
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping
    };

    private static readonly Regex SteamIdRegex = new(@"\b76561(?:19|20)\d{10}\b", RegexOptions.Compiled);
    private static readonly Regex WinUserPathRegex = new(@"[A-Za-z]:(?:\\+|/)Users(?:\\+|/)(?:[^\\/'""\r\n,;]+?(?=(?:\\+|/))|[^\\/'""\s,;]+)", RegexOptions.Compiled | RegexOptions.IgnoreCase);
    private static readonly Regex UnixHomeRegex = new(@"/home/[A-Za-z0-9._-]+", RegexOptions.Compiled);
    private static readonly Regex SaveFileRegex = new(@"\b[A-Za-z0-9_.-]+\.(?:sl2|co2)\b", RegexOptions.Compiled | RegexOptions.IgnoreCase);
    private static readonly Regex AnsiEscapeRegex = new(@"\x1B\[[0-9;]*[A-Za-z]", RegexOptions.Compiled);
    private static readonly object LogLock = new();
    private static readonly string[] DiagnosticLogFiles =
    {
        "launcher.log",
        "me3-session.log",
        "me3-stderr.log",
        "me3-stdout.log",
        "hud.log",
        "hud-stderr.log",
        "route-server.log",
        "probe.log",
        "save-hotkeys.log",
    };
    private static readonly byte[] PngMagic = { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A };

    private static readonly string[] AllowedContextFiles =
    {
        "fixed-guide-status.json",
        "active-goal-contract.json",
        "hud-goal.json",
        "offline-navigation-status.json",
        "offline-navigation-request.json",
        "navigation-render-status.json",
        "last-active-navigation-render.json",
        "preparation-status.json",
        "nearby-collectibles-status.json",
        "native-status.json",
    };

    public static string ResolveOutputDir(string? hudRoot = null)
    {
        var env = Environment.GetEnvironmentVariable("WITCHERGUIDE_USER_FEEDBACK_DIR");
        if (!string.IsNullOrWhiteSpace(env))
            return Path.GetFullPath(env);
        var root = Path.GetFullPath(hudRoot ?? Hud.Root);
        var parent = Path.GetDirectoryName(root);
        // Portable layout: <installDir>\app (Hud.Root) -> <installDir>\user-feedback
        if (!string.IsNullOrWhiteSpace(parent)
            && (File.Exists(Path.Combine(parent, "release-meta.json"))
                || File.Exists(Path.Combine(parent, "WitcherGuide.exe"))
                || string.Equals(Path.GetFileName(root), "app", StringComparison.OrdinalIgnoreCase)))
        {
            return Path.Combine(parent, "user-feedback");
        }
        return Path.Combine(root, "user-feedback");
    }

    public static string ResolveLogsDir(string? hudRoot = null)
    {
        var root = Path.GetFullPath(hudRoot ?? Hud.Root);
        var parent = Path.GetDirectoryName(root);
        if (!string.IsNullOrWhiteSpace(parent)
            && (File.Exists(Path.Combine(parent, "release-meta.json"))
                || File.Exists(Path.Combine(parent, "WitcherGuide.exe"))
                || string.Equals(Path.GetFileName(root), "app", StringComparison.OrdinalIgnoreCase)))
        {
            return Path.Combine(parent, "runtime", "logs");
        }
        return Path.Combine(root, "runtime", "logs");
    }

    public static void AppendLog(string fileName, string message, string? hudRoot = null, long maxBytes = 2 * 1024 * 1024, int maxBackups = 3)
    {
        try
        {
            var dir = ResolveLogsDir(hudRoot);
            Directory.CreateDirectory(dir);
            var path = Path.Combine(dir, fileName);
            var line = $"[{DateTimeOffset.Now:yyyy-MM-dd HH:mm:ss zzz}] {SanitizeText(message)}\r\n";
            lock (LogLock)
            {
                if (File.Exists(path) && new FileInfo(path).Length >= maxBytes)
                {
                    for (var i = maxBackups; i >= 1; i--)
                    {
                        var src = i == 1 ? path : $"{path}.{i - 1}";
                        var dst = $"{path}.{i}";
                        if (File.Exists(src))
                        {
                            try { File.Move(src, dst, overwrite: true); } catch { }
                        }
                    }
                }
                File.AppendAllText(path, line, Utf8NoBom);
            }
        }
        catch { }
    }

    private static string CollectSanitizedLogTail(string? hudRoot = null)
    {
        var dir = ResolveLogsDir(hudRoot);
        if (!Directory.Exists(dir)) return "";
        var sb = new StringBuilder();
        const int perFileTailBytes = 48 * 1024;
        const int totalMaxChars = 240 * 1024;
        foreach (var name in DiagnosticLogFiles)
        {
            var p = Path.Combine(dir, name);
            if (!File.Exists(p)) continue;
            try
            {
                using var fs = new FileStream(p, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
                var len = fs.Length;
                if (len <= 0) continue;
                var start = Math.Max(0, len - perFileTailBytes);
                fs.Seek(start, SeekOrigin.Begin);
                var buf = new byte[len - start];
                var read = fs.Read(buf, 0, buf.Length);
                var raw = Encoding.UTF8.GetString(buf, 0, read);
                var clean = SanitizeText(raw).Trim();
                if (string.IsNullOrEmpty(clean)) continue;
                var header = $"=== {name} (tail {read}/{len} bytes) ===\n";
                if (sb.Length + header.Length + clean.Length + 2 > totalMaxChars)
                {
                    var remain = totalMaxChars - sb.Length - header.Length - 2;
                    if (remain <= 256) break;
                    clean = clean[^remain..];
                }
                sb.Append(header).Append(clean).Append("\n\n");
            }
            catch { }
        }
        return sb.ToString().Trim();
    }

    public static string SanitizeText(string? text)
    {
        if (string.IsNullOrEmpty(text)) return "";
        var s = AnsiEscapeRegex.Replace(text, "");
        try
        {
            var profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrWhiteSpace(profile) && profile.Length >= 4)
            {
                s = s.Replace(profile, "<USER_DIR>", StringComparison.OrdinalIgnoreCase);
                s = s.Replace(profile.Replace('\\', '/'), "<USER_DIR>", StringComparison.OrdinalIgnoreCase);
                s = s.Replace(profile.Replace(@"\", @"\\"), "<USER_DIR>", StringComparison.OrdinalIgnoreCase);
            }
        }
        catch { }
        s = SteamIdRegex.Replace(s, "<REDACTED_STEAM_ID>");
        s = WinUserPathRegex.Replace(s, "<USER_DIR>");
        s = UnixHomeRegex.Replace(s, "<USER_DIR>");
        s = SaveFileRegex.Replace(s, "<REDACTED_SAVE>");
        return s;
    }

    public static (string guideRelease, string upstreamRelease) ReadReleaseVersion(string? hudRoot = null)
    {
        var root = Path.GetFullPath(hudRoot ?? Hud.Root);
        var guideRel = "";
        var upstreamRel = "";
        var parent = Path.GetDirectoryName(root);
        if (!string.IsNullOrWhiteSpace(parent))
        {
            var meta = Path.Combine(parent, "release-meta.json");
            if (File.Exists(meta))
            {
                try
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(meta));
                    var r = doc.RootElement;
                    if (r.TryGetProperty("portableContentRelease", out var pv) && pv.ValueKind == JsonValueKind.String)
                        guideRel = pv.GetString() ?? "";
                    else if (r.TryGetProperty("version", out var v) && v.ValueKind == JsonValueKind.String)
                        guideRel = v.GetString() ?? "";
                    if (r.TryGetProperty("guideRelease", out var gr) && gr.ValueKind == JsonValueKind.String)
                        upstreamRel = gr.GetString() ?? "";
                    else if (r.TryGetProperty("upstreamRelease", out var u) && u.ValueKind == JsonValueKind.String)
                        upstreamRel = u.GetString() ?? "";
                    if (string.IsNullOrEmpty(guideRel) && r.TryGetProperty("release", out var rel) && rel.ValueKind == JsonValueKind.String)
                        guideRel = rel.GetString() ?? "";
                }
                catch { }
            }
        }
        if (string.IsNullOrEmpty(upstreamRel))
        {
            var cr = Path.Combine(root, "data/guides/content-release.json");
            if (File.Exists(cr))
            {
                try
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(cr));
                    if (doc.RootElement.TryGetProperty("name", out var n) && n.ValueKind == JsonValueKind.String)
                        upstreamRel = n.GetString() ?? "";
                }
                catch { }
            }
        }
        if (string.IsNullOrEmpty(guideRel))
            guideRel = string.IsNullOrEmpty(upstreamRel) ? "portable-unknown" : upstreamRel;
        return (SanitizeText(guideRel), SanitizeText(upstreamRel));
    }

    private static bool IsValidPng(byte[]? data)
    {
        if (data == null || data.Length < PngMagic.Length) return false;
        for (var i = 0; i < PngMagic.Length; i++)
            if (data[i] != PngMagic[i]) return false;
        return true;
    }

    private static string Sha256Hex(byte[] bytes) =>
        Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();

    private static JsonObject SanitizeSnapshot(JsonElement snap)
    {
        var obj = new JsonObject();
        if (snap.ValueKind != JsonValueKind.Object) return obj;
        foreach (var key in new[] { "at", "map", "position", "hp", "maxHp", "level", "playthrough", "clearCount", "motion" })
        {
            if (snap.TryGetProperty(key, out var prop))
            {
                try
                {
                    var clean = SanitizeText(prop.GetRawText());
                    obj[key] = JsonNode.Parse(clean);
                }
                catch { }
            }
        }
        return obj;
    }

    private static (string map, double[]? pos) ExtractMapAndPos(JsonElement primary, JsonElement fallback)
    {
        static (string map, double[]? pos) One(JsonElement snap)
        {
            if (snap.ValueKind != JsonValueKind.Object) return ("", null);
            var map = snap.TryGetProperty("map", out var m) && m.ValueKind == JsonValueKind.String ? (m.GetString() ?? "") : "";
            double[]? pos = null;
            if (snap.TryGetProperty("position", out var p) && p.ValueKind == JsonValueKind.Object)
            {
                if (p.TryGetProperty("x", out var x) && p.TryGetProperty("y", out var y) && p.TryGetProperty("z", out var z)
                    && x.TryGetDouble(out var dx) && y.TryGetDouble(out var dy) && z.TryGetDouble(out var dz))
                    pos = new[] { Math.Round(dx, 3), Math.Round(dy, 3), Math.Round(dz, 3) };
            }
            return (map, pos);
        }
        var a = One(primary);
        if (!string.IsNullOrEmpty(a.map)) return a;
        return One(fallback);
    }

    public sealed record ExportResult(string PackageId, string ZipPath, int MemberCount, string GuideRelease);

    public static ExportResult ExportPackage(
        string kind,
        string description,
        FeedbackDraft draft,
        JsonElement currentSnapshot,
        string currentGoal,
        string? categoryId,
        string? categoryLabel,
        string priorityCode,
        byte[]? gamePngBytes,
        string? outputDirOverride = null,
        string? hudRootOverride = null,
        bool? saveAcceptanceRequested = null)
    {
        var hudRoot = hudRootOverride ?? Hud.Root;
        var outDir = outputDirOverride ?? ResolveOutputDir(hudRoot);
        Directory.CreateDirectory(outDir);

        var now = DateTimeOffset.Now;
        var randHex = Convert.ToHexString(RandomNumberGenerator.GetBytes(4)).ToLowerInvariant();
        var packageId = $"{now:yyyyMMdd-HHmmss}-{randHex}";

        var (guideRelease, upstreamRelease) = ReadReleaseVersion(hudRoot);
        var cleanKind = kind == "建议" ? "建议" : "问题";
        var cleanPrio = FeedbackStore.NormalizePriority(priorityCode);
        var cleanGoal = SanitizeText(string.IsNullOrWhiteSpace(currentGoal) ? draft.openedGoal : currentGoal);
        var cleanDesc = SanitizeText(description).Trim();
        var (playthrough, clearCount) = FeedbackStore.ExtractPlaythrough(currentSnapshot, draft.openedSnapshot);
        var (map, pos) = ExtractMapAndPos(currentSnapshot, draft.openedSnapshot);

        var reportObj = new JsonObject
        {
            ["id"] = packageId,
            ["origin"] = OriginId,
            ["guideRelease"] = guideRelease,
            ["upstreamRelease"] = upstreamRelease,
            ["createdAt"] = now.ToString("O"),
            ["kind"] = cleanKind,
            ["description"] = cleanDesc,
            ["status"] = "待处理",
            ["goal"] = cleanGoal,
            ["folder"] = "",
            ["priority"] = cleanPrio,
            ["categoryId"] = string.IsNullOrWhiteSpace(categoryId) ? null : categoryId,
            ["categoryLabel"] = string.IsNullOrWhiteSpace(categoryLabel) ? null : SanitizeText(categoryLabel),
        };
        if (saveAcceptanceRequested is bool reqSave) reportObj["saveAcceptanceRequested"] = reqSave;
        if (playthrough is int pt) reportObj["playthrough"] = pt;
        if (clearCount is int cc) reportObj["clearCount"] = cc;
        if (!string.IsNullOrEmpty(map)) reportObj["map"] = map;

        var members = new SortedDictionary<string, byte[]>(StringComparer.Ordinal);
        members["report.json"] = Utf8NoBom.GetBytes(reportObj.ToJsonString(ReadableJson));
        members["description.txt"] = Utf8NoBom.GetBytes(cleanDesc);
        var clickContextObj = new JsonObject
        {
            ["at"] = draft.openedAt.ToString("O"),
            ["goal"] = SanitizeText(draft.openedGoal),
            ["snapshot"] = SanitizeSnapshot(draft.openedSnapshot),
        };
        var submitContextObj = new JsonObject
        {
            ["at"] = now.ToString("O"),
            ["goal"] = cleanGoal,
            ["snapshot"] = SanitizeSnapshot(currentSnapshot),
        };
        members["click-context.json"] = Utf8NoBom.GetBytes(clickContextObj.ToJsonString(ReadableJson));
        members["submit-context.json"] = Utf8NoBom.GetBytes(submitContextObj.ToJsonString(ReadableJson));

        if (draft.openedFiles != null)
        {
            foreach (var name in AllowedContextFiles)
            {
                if (!draft.openedFiles.TryGetValue(name, out var raw) || raw == null || raw.Length == 0)
                    continue;
                if (raw.Length > 2 * 1024 * 1024) continue;
                var text = SanitizeText(Encoding.UTF8.GetString(raw));
                members[name] = Utf8NoBom.GetBytes(text);
            }
        }

        if (IsValidPng(draft.guideImage))
            members["guide.png"] = draft.guideImage!;
        if (IsValidPng(gamePngBytes))
            members["game.png"] = gamePngBytes!;

        var logTail = CollectSanitizedLogTail(hudRoot);
        if (!string.IsNullOrEmpty(logTail))
            members["guide-log-tail.txt"] = Utf8NoBom.GetBytes(logTail + "\n");

        var manifestMembers = new JsonObject();
        foreach (var kv in members)
        {
            manifestMembers[kv.Key] = new JsonObject
            {
                ["size"] = kv.Value.Length,
                ["sha256"] = Sha256Hex(kv.Value),
            };
        }

        var manifestObj = new JsonObject
        {
            ["schemaVersion"] = SchemaVersion,
            ["format"] = FormatId,
            ["origin"] = OriginId,
            ["packageId"] = packageId,
            ["createdAt"] = now.ToString("O"),
            ["guideRelease"] = guideRelease,
            ["upstreamRelease"] = upstreamRelease,
            ["kind"] = cleanKind,
            ["priority"] = cleanPrio,
            ["goal"] = cleanGoal,
            ["map"] = map,
            ["members"] = manifestMembers,
        };
        if (saveAcceptanceRequested is bool reqSaveM) manifestObj["saveAcceptanceRequested"] = reqSaveM;
        if (pos != null)
            manifestObj["position"] = new JsonArray(pos[0], pos[1], pos[2]);

        var zipPath = Path.Combine(outDir, packageId + ".wgfb.zip");
        var tmpPath = zipPath + ".tmp";
        try
        {
            using (var fs = new FileStream(tmpPath, FileMode.Create, FileAccess.Write, FileShare.None))
            using (var zip = new ZipArchive(fs, ZipArchiveMode.Create, leaveOpen: false))
            {
                var manifestBytes = Utf8NoBom.GetBytes(manifestObj.ToJsonString(ReadableJson));
                var me = zip.CreateEntry("manifest.json", CompressionLevel.Optimal);
                using (var s = me.Open()) s.Write(manifestBytes, 0, manifestBytes.Length);

                foreach (var kv in members)
                {
                    var comp = kv.Key.EndsWith(".png", StringComparison.OrdinalIgnoreCase)
                        ? CompressionLevel.NoCompression
                        : CompressionLevel.Optimal;
                    var e = zip.CreateEntry(kv.Key, comp);
                    using var s = e.Open();
                    s.Write(kv.Value, 0, kv.Value.Length);
                }
            }
            File.Move(tmpPath, zipPath, overwrite: true);
        }
        finally
        {
            if (File.Exists(tmpPath)) File.Delete(tmpPath);
        }

        if (hudRootOverride != null || outputDirOverride == null)
        {
            try { TrajectoryBuffer.FlushAsync(hudRoot, "feedback:" + packageId); } catch { }
        }

        return new ExportResult(packageId, zipPath, members.Count, guideRelease);
    }

    public static string ResolveWithdrawnDir(string? outputDirOverride = null, string? hudRootOverride = null) =>
        Path.Combine(outputDirOverride ?? ResolveOutputDir(hudRootOverride), "withdrawn");

    public static FeedbackEntry WithdrawPackage(string zipPath, string? outputDirOverride = null, string? hudRootOverride = null)
    {
        if (string.IsNullOrWhiteSpace(zipPath) || !File.Exists(zipPath))
            throw new FileNotFoundException("Feedback package not found", zipPath);
        var outDir = Path.GetFullPath(outputDirOverride ?? ResolveOutputDir(hudRootOverride));
        var withdrawnDir = ResolveWithdrawnDir(outDir, hudRootOverride);
        Directory.CreateDirectory(withdrawnDir);
        var fileName = Path.GetFileName(zipPath);
        var destPath = Path.Combine(withdrawnDir, fileName);
        if (!string.Equals(Path.GetFullPath(zipPath), Path.GetFullPath(destPath), StringComparison.OrdinalIgnoreCase))
            File.Move(zipPath, destPath, overwrite: true);
        var entry = ReadPackageEntry(destPath, isWithdrawn: true);
        return entry ?? throw new InvalidDataException("Unable to read withdrawn package metadata: " + destPath);
    }

    public static FeedbackEntry RestorePackage(string withdrawnZipPath, string? outputDirOverride = null, string? hudRootOverride = null)
    {
        if (string.IsNullOrWhiteSpace(withdrawnZipPath) || !File.Exists(withdrawnZipPath))
            throw new FileNotFoundException("Withdrawn feedback package not found", withdrawnZipPath);
        var outDir = Path.GetFullPath(outputDirOverride ?? ResolveOutputDir(hudRootOverride));
        Directory.CreateDirectory(outDir);
        var destPath = Path.Combine(outDir, Path.GetFileName(withdrawnZipPath));
        if (!string.Equals(Path.GetFullPath(withdrawnZipPath), Path.GetFullPath(destPath), StringComparison.OrdinalIgnoreCase))
            File.Move(withdrawnZipPath, destPath, overwrite: true);
        var entry = ReadPackageEntry(destPath, isWithdrawn: false);
        return entry ?? throw new InvalidDataException("Unable to read restored package metadata: " + destPath);
    }

    private static FeedbackEntry? ReadPackageEntry(string file, bool isWithdrawn)
    {
        try
        {
            using var zip = ZipFile.OpenRead(file);
            var repEntry = zip.GetEntry("report.json");
            if (repEntry == null) return null;
            using var sr = new StreamReader(repEntry.Open(), Encoding.UTF8);
            var rep = JsonSerializer.Deserialize<FeedbackEntry>(sr.ReadToEnd(),
                new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });
            if (rep == null) return null;
            return isWithdrawn
                ? rep with { folder = file, status = FeedbackStore.Withdrawn, statusBeforeUserMark = rep.status }
                : rep with { folder = file };
        }
        catch { return null; }
    }

    public static List<FeedbackEntry> ListPackages(string? outputDirOverride = null, string? hudRootOverride = null, bool includeWithdrawn = true)
    {
        var dir = outputDirOverride ?? ResolveOutputDir(hudRootOverride);
        var rows = new List<FeedbackEntry>();
        if (Directory.Exists(dir))
        {
            foreach (var file in Directory.EnumerateFiles(dir, "*.wgfb.zip"))
            {
                var rep = ReadPackageEntry(file, isWithdrawn: false);
                if (rep != null) rows.Add(rep);
            }
        }
        if (includeWithdrawn)
        {
            var wdir = ResolveWithdrawnDir(dir, hudRootOverride);
            if (Directory.Exists(wdir))
            {
                foreach (var file in Directory.EnumerateFiles(wdir, "*.wgfb.zip"))
                {
                    var rep = ReadPackageEntry(file, isWithdrawn: true);
                    if (rep != null) rows.Add(rep);
                }
            }
        }
        return rows.OrderByDescending(x => x.createdAt).ToList();
    }

    /// <summary>
    /// End-to-end self-test for portable .wgfb.zip creation, SHA256 integrity, and zero-PII redaction.
    /// Invoked via GuideTestHud.exe --test-portable-feedback [--out-dir &lt;path&gt;].
    /// </summary>
    public static int RunSelfTest(string? outDir = null)
    {
        var ownedTemp = string.IsNullOrWhiteSpace(outDir);
        var dir = ownedTemp
            ? Path.Combine(Path.GetTempPath(), "wg-portable-fb-test-" + Guid.NewGuid().ToString("N"))
            : Path.GetFullPath(outDir!);
        Directory.CreateDirectory(dir);
        try
        {
            // Minimal valid 1x1 PNG
            byte[] png1x1 = Convert.FromBase64String(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=");
            var fakeSteamId = string.Concat("7656", "1198", "099887766");
            var snap = JsonSerializer.SerializeToElement(new
            {
                at = DateTimeOffset.UtcNow,
                map = "m61_51_42_00",
                position = new { x = 12989.1, y = -552.0, z = 10847.2 },
                hp = 1800,
                maxHp = 2000,
                level = 150,
                playthrough = 2,
                clearCount = 1,
                savePath = $@"C:\Users\SecretPlayer\AppData\Roaming\EldenRing\{fakeSteamId}\ER0000.sl2",
            });
            var openedFiles = new Dictionary<string, byte[]>
            {
                ["offline-navigation-request.json"] = Utf8NoBom.GetBytes(
                    """{"goalId":"native.pickup.2051427000","map":"m61_51_42_00","debugPath":"C:\\Users\\John Doe\\foo","cjkPath":"C:\\Users\\张三 电脑\\bar"}"""),
                ["character-save.json"] = Utf8NoBom.GetBytes("""{"shouldNeverBePackaged":true}"""),
            };
            var draft = new FeedbackDraft(
                DateTimeOffset.Now, snap, "Shadow Realm Rune [7]", png1x1,
                System.Threading.Tasks.Task.FromResult(new FeedbackCapture(png1x1, "ok", DateTimeOffset.Now, 1, 1)),
                openedFiles);

            // Write synthetic launcher.log + me3-session.log containing sensitive tokens (incl. spaces & CJK usernames)
            var fakeHudRoot = Path.Combine(dir, "fake-dist", "app");
            Directory.CreateDirectory(fakeHudRoot);
            var realCr = Path.Combine(Hud.Root, "data", "guides", "content-release.json");
            if (File.Exists(realCr))
            {
                Directory.CreateDirectory(Path.Combine(fakeHudRoot, "data", "guides"));
                File.Copy(realCr, Path.Combine(fakeHudRoot, "data", "guides", "content-release.json"), true);
            }
            AppendLog("launcher.log", $@"me3 launch ok C:\Users\John Doe\AppData\Roaming\EldenRing\{fakeSteamId}\ER0000.sl2", fakeHudRoot);
            File.WriteAllText(
                Path.Combine(ResolveLogsDir(fakeHudRoot), "me3-session.log"),
                $@"INFO me3: profile=C:\Users\张三 电脑\Desktop\WitcherGuide\runtime\witcherguide.me3 save=ER0000.sl2 steam={fakeSteamId}" + "\n",
                Utf8NoBom);

            var res = ExportPackage(
                "问题",
                $@"Abyssal Woods route check from C:\Users\John Doe\Desktop and C:\Users\张三 电脑\Game (Steam {fakeSteamId})",
                draft, snap, "Shadow Realm Rune [7]", "route_wrong", "路线错误", "P2", png1x1,
                outputDirOverride: dir,
                hudRootOverride: fakeHudRoot);

            if (!File.Exists(res.ZipPath))
                throw new Exception("Exported .wgfb.zip missing: " + res.ZipPath);

            using var zip = ZipFile.OpenRead(res.ZipPath);
            if (zip.GetEntry("guide-log-tail.txt") == null)
                throw new Exception("Expected guide-log-tail.txt member missing from .wgfb.zip");
            var mEntry = zip.GetEntry("manifest.json") ?? throw new Exception("manifest.json missing");
            using var msr = new StreamReader(mEntry.Open(), Encoding.UTF8);
            using var mdoc = JsonDocument.Parse(msr.ReadToEnd());
            var mr = mdoc.RootElement;
            if (mr.GetProperty("schemaVersion").GetInt32() != SchemaVersion)
                throw new Exception("schemaVersion mismatch");
            if (mr.GetProperty("origin").GetString() != OriginId)
                throw new Exception("origin mismatch");
            if (mr.GetProperty("format").GetString() != FormatId)
                throw new Exception("format mismatch");
            if (zip.GetEntry("character-save.json") != null)
                throw new Exception("character-save.json must never be packaged");

            var membersEl = mr.GetProperty("members");
            foreach (var prop in membersEl.EnumerateObject())
            {
                var entry = zip.GetEntry(prop.Name) ?? throw new Exception("Missing member: " + prop.Name);
                using var ms = new MemoryStream();
                using (var es = entry.Open()) es.CopyTo(ms);
                var data = ms.ToArray();
                if (data.Length != prop.Value.GetProperty("size").GetInt32())
                    throw new Exception("Size mismatch for " + prop.Name);
                if (Sha256Hex(data) != prop.Value.GetProperty("sha256").GetString())
                    throw new Exception("SHA256 mismatch for " + prop.Name);
                if (!prop.Name.EndsWith(".png", StringComparison.OrdinalIgnoreCase))
                {
                    var text = Encoding.UTF8.GetString(data);
                    if (text.Contains(fakeSteamId, StringComparison.Ordinal))
                        throw new Exception("Steam64 leaked in " + prop.Name);
                    if (text.Contains("SecretPlayer", StringComparison.OrdinalIgnoreCase)
                        || text.Contains("John", StringComparison.OrdinalIgnoreCase)
                        || text.Contains("Doe", StringComparison.OrdinalIgnoreCase)
                        || text.Contains("张三", StringComparison.Ordinal)
                        || text.Contains("电脑", StringComparison.Ordinal))
                        throw new Exception("Username path leaked in " + prop.Name);
                    if (text.Contains(".sl2", StringComparison.OrdinalIgnoreCase)
                        || text.Contains(".co2", StringComparison.OrdinalIgnoreCase))
                        throw new Exception("Save file reference leaked in " + prop.Name);
                }
            }

            // R225 (Ticket ext-20261209-171058-cbfd6c56): verify withdraw moves .wgfb.zip out of active dir and restore brings it back
            zip.Dispose();
            var wEntry = WithdrawPackage(res.ZipPath, outputDirOverride: dir, hudRootOverride: fakeHudRoot);
            if (File.Exists(res.ZipPath) || !File.Exists(wEntry.folder) || wEntry.status != FeedbackStore.Withdrawn)
                throw new Exception("PortableFeedback.WithdrawPackage did not move package to withdrawn/");
            var listedAfterW = ListPackages(outputDirOverride: dir, hudRootOverride: fakeHudRoot);
            if (!listedAfterW.Any(x => x.id == res.PackageId && x.status == FeedbackStore.Withdrawn))
                throw new Exception("Withdrawn portable package missing from history list");
            var rEntry = RestorePackage(wEntry.folder, outputDirOverride: dir, hudRootOverride: fakeHudRoot);
            if (!File.Exists(res.ZipPath) || File.Exists(wEntry.folder) || rEntry.status == FeedbackStore.Withdrawn)
                throw new Exception("PortableFeedback.RestorePackage did not restore package");

            Console.WriteLine($"PORTABLE_FEEDBACK_TEST_OK {res.ZipPath}");
            return 0;
        }
        finally
        {
            if (ownedTemp) { try { Directory.Delete(dir, true); } catch { } }
        }
    }
}
