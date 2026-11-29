using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;

namespace GameModeExtremeWin.Services;

/// <summary>
/// Generates a clean Windows 11 Fluent icon (rounded dark slate tile + electric cyan/indigo lightning bolt)
/// embedded in GameModeExtreme.exe and used by the Start Menu shortcut.
/// </summary>
public static class IconGenerator
{
    public static void SaveIconFile(string outputPath)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(outputPath)!);
        int[] sizes = { 16, 24, 32, 48, 64, 128, 256 };
        var pngBlobs = new List<(int Size, byte[] Bytes)>();
        foreach (int s in sizes)
        {
            using var bmp = RenderTile(s);
            using var ms = new MemoryStream();
            bmp.Save(ms, ImageFormat.Png);
            pngBlobs.Add((s, ms.ToArray()));
        }

        using var fs = new FileStream(outputPath, FileMode.Create, FileAccess.Write);
        using var bw = new BinaryWriter(fs);
        // ICO header
        bw.Write((ushort)0);
        bw.Write((ushort)1);
        bw.Write((ushort)pngBlobs.Count);

        int offset = 6 + pngBlobs.Count * 16;
        foreach (var (sz, bytes) in pngBlobs)
        {
            bw.Write((byte)(sz >= 256 ? 0 : sz));
            bw.Write((byte)(sz >= 256 ? 0 : sz));
            bw.Write((byte)0);
            bw.Write((byte)0);
            bw.Write((ushort)1);
            bw.Write((ushort)32);
            bw.Write((uint)bytes.Length);
            bw.Write((uint)offset);
            offset += bytes.Length;
        }
        foreach (var (_, bytes) in pngBlobs)
        {
            bw.Write(bytes);
        }
    }

    private static Bitmap RenderTile(int size)
    {
        var bmp = new Bitmap(size, size, PixelFormat.Format32bppArgb);
        using var g = Graphics.FromImage(bmp);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        g.Clear(Color.Transparent);

        float pad = size * 0.06f;
        float w = size - pad * 2f;
        float r = size * 0.22f;
        using var tilePath = RoundedRect(new RectangleF(pad, pad, w, w), r);
        using var bgBrush = new LinearGradientBrush(
            new PointF(pad, pad),
            new PointF(pad + w, pad + w),
            Color.FromArgb(255, 22, 29, 44),
            Color.FromArgb(255, 11, 16, 26));
        g.FillPath(bgBrush, tilePath);

        // Subtle luminous cyan border
        using var borderPen = new Pen(Color.FromArgb(110, 96, 205, 255), Math.Max(1f, size * 0.032f));
        g.DrawPath(borderPen, tilePath);

        // Subtle radial glow behind bolt
        using var glowPath = new GraphicsPath();
        glowPath.AddEllipse(size * 0.16f, size * 0.16f, size * 0.68f, size * 0.68f);
        using var pgb = new PathGradientBrush(glowPath)
        {
            CenterColor = Color.FromArgb(72, 96, 205, 255),
            SurroundColors = new[] { Color.FromArgb(0, 96, 205, 255) }
        };
        g.FillPath(pgb, glowPath);

        // Crisp Fluent lightning bolt (Extreme Performance emblem)
        PointF[] bolt =
        {
            new(size * 0.56f, size * 0.17f),
            new(size * 0.27f, size * 0.54f),
            new(size * 0.48f, size * 0.54f),
            new(size * 0.42f, size * 0.84f),
            new(size * 0.74f, size * 0.44f),
            new(size * 0.52f, size * 0.44f),
        };
        using var boltBrush = new LinearGradientBrush(
            new PointF(size * 0.30f, size * 0.17f),
            new PointF(size * 0.72f, size * 0.84f),
            Color.FromArgb(255, 128, 226, 255),
            Color.FromArgb(255, 76, 175, 255));
        g.FillPolygon(boltBrush, bolt);

        return bmp;
    }

    private static GraphicsPath RoundedRect(RectangleF bounds, float radius)
    {
        float d = radius * 2f;
        var path = new GraphicsPath();
        path.AddArc(bounds.X, bounds.Y, d, d, 180, 90);
        path.AddArc(bounds.Right - d, bounds.Y, d, d, 270, 90);
        path.AddArc(bounds.Right - d, bounds.Bottom - d, d, d, 0, 90);
        path.AddArc(bounds.X, bounds.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }
}
