using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace GameModeExtremeWin.Models;

/// <summary>One change to config.json: set the value at <see cref="Path"/>, or remove that key.</summary>
public sealed record ConfigEdit(string[] Path, JsonNode? Value, bool Remove);

/// <summary>config.json exists but is not a JSON object; it is left untouched instead of being overwritten.</summary>
public sealed class ConfigFileUnreadableException : IOException
{
    public ConfigFileUnreadableException(string message, Exception? inner = null) : base(message, inner) { }
}

/// <summary>
/// Field-level updates of config.json, the C# twin of daemon/gme_config_patch.py.
///
/// The daemon, the agents, this app and the user's editor all write the same file. A writer therefore
/// computes what it changed (<see cref="Diff"/>) and applies only that to the file as it is on disk right
/// now (<see cref="PatchFile"/>), so changes made elsewhere since it loaded the file are kept. A file that
/// cannot be parsed is never overwritten.
/// </summary>
public static class ConfigPatch
{
    private const int Retries = 5;

    private static readonly JsonSerializerOptions WriteOpts = new() { WriteIndented = true };

    /// <summary>Edits that turn <paramref name="before"/> into <paramref name="after"/>; nested objects are
    /// compared key by key, arrays and scalars are replaced as a whole.</summary>
    public static List<ConfigEdit> Diff(JsonObject before, JsonObject after)
    {
        var edits = new List<ConfigEdit>();
        DiffObjects(before, after, new List<string>(), edits);
        return edits;
    }

    private static void DiffObjects(JsonObject before, JsonObject after, List<string> path, List<ConfigEdit> edits)
    {
        foreach (var (key, afterValue) in after)
        {
            path.Add(key);
            if (!before.TryGetPropertyValue(key, out var beforeValue))
                edits.Add(new ConfigEdit(path.ToArray(), afterValue?.DeepClone(), false));
            else if (beforeValue is JsonObject bo && afterValue is JsonObject ao)
                DiffObjects(bo, ao, path, edits);
            else if (!JsonNode.DeepEquals(beforeValue, afterValue))
                edits.Add(new ConfigEdit(path.ToArray(), afterValue?.DeepClone(), false));
            path.RemoveAt(path.Count - 1);
        }
        foreach (var (key, _) in before)
        {
            if (!after.ContainsKey(key))
            {
                path.Add(key);
                edits.Add(new ConfigEdit(path.ToArray(), null, true));
                path.RemoveAt(path.Count - 1);
            }
        }
    }

    /// <summary>Applies <paramref name="edits"/> to <paramref name="root"/> in place.</summary>
    public static void Apply(JsonObject root, IEnumerable<ConfigEdit> edits)
    {
        foreach (var e in edits)
        {
            if (e.Path.Length == 0) throw new ArgumentException("config edit needs a non-empty path");
            JsonObject? node = root;
            for (int i = 0; i < e.Path.Length - 1 && node != null; i++)
            {
                if (node[e.Path[i]] is JsonObject child) { node = child; continue; }
                if (e.Remove) { node = null; break; }
                var created = new JsonObject();
                node[e.Path[i]] = created;
                node = created;
            }
            if (node == null) continue;
            string leaf = e.Path[^1];
            if (e.Remove) node.Remove(leaf);
            else node[leaf] = e.Value?.DeepClone();
        }
    }

    /// <summary>Last-write time and size of <paramref name="path"/>, or null when it does not exist.</summary>
    public static (DateTime WriteUtc, long Length)? Stamp(string path)
    {
        var fi = new FileInfo(path);
        return fi.Exists ? (fi.LastWriteTimeUtc, fi.Length) : null;
    }

    /// <summary>The JSON object stored in <paramref name="path"/>, or null when the file does not exist.</summary>
    public static JsonObject? ReadDocument(string path)
    {
        string raw;
        try { raw = File.ReadAllText(path); }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
        JsonNode? node;
        try { node = JsonNode.Parse(raw); }
        catch (JsonException ex) { throw new ConfigFileUnreadableException($"{Path.GetFileName(path)} is not valid JSON: {ex.Message}", ex); }
        return node as JsonObject
            ?? throw new ConfigFileUnreadableException($"{Path.GetFileName(path)} does not contain a JSON object");
    }

    /// <summary>
    /// Re-reads <paramref name="path"/>, applies <paramref name="edits"/>, writes it back atomically and
    /// returns the resulting document. <paramref name="seed"/> supplies the document when the file does not
    /// exist. Without edits nothing is written. If another process replaces the file between the read and
    /// the write, the edits are re-applied to its version.
    /// </summary>
    public static JsonObject PatchFile(string path, IReadOnlyCollection<ConfigEdit> edits, Func<JsonObject> seed)
    {
        for (int attempt = 0; attempt < Retries; attempt++)
        {
            var before = Stamp(path);
            var doc = (before == null ? null : ReadDocument(path)) ?? seed();
            Apply(doc, edits);
            if (edits.Count == 0) return doc;
            if (Stamp(path) != before)
            {
                Thread.Sleep(20);
                continue;
            }
            var dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            var tmp = path + ".tmp";
            File.WriteAllText(tmp, doc.ToJsonString(WriteOpts));
            File.Move(tmp, path, overwrite: true);
            return doc;
        }
        throw new IOException($"{Path.GetFileName(path)} kept changing while it was being saved; nothing was written");
    }
}
