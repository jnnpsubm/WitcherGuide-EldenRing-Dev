using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace WitcherGuide.Installer;

internal static class WpfUi
{
    private static readonly BrushConverter BrushesConv = new();

    public static Brush Hex(string hex) => (Brush)BrushesConv.ConvertFromString(hex)!;

    public static Window CreateWindow(string title, double width, double height, string lang, double? minWidth = null, double? minHeight = null)
    {
        return new Window
        {
            Title = title,
            Width = width,
            Height = height,
            MinWidth = Math.Min(width, minWidth ?? 540),
            MinHeight = Math.Min(height, minHeight ?? 420),
            WindowStartupLocation = WindowStartupLocation.CenterScreen,
            Background = Hex("#182028"),
            Foreground = Brushes.White,
            FontFamily = new FontFamily(InstallerCore.UiFontName(lang))
        };
    }

    public static Border CreateCard(UIElement child, string borderHex = "#344658", string bgHex = "#1E2936", Thickness? margin = null)
    {
        return new Border
        {
            Background = Hex(bgHex),
            BorderBrush = Hex(borderHex),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(6),
            Padding = new Thickness(12, 10, 12, 10),
            Margin = margin ?? new Thickness(0, 0, 0, 10),
            Child = child
        };
    }

    public static Button CreateButton(string text, bool primary = false, string? accentBg = null, Thickness? margin = null, Thickness? padding = null)
    {
        var bg = primary ? "#2E6F40" : (accentBg ?? "#2B3A4A");
        var btn = new Button
        {
            Content = text,
            Padding = padding ?? new Thickness(14, 7, 14, 7),
            Margin = margin ?? new Thickness(0, 0, 8, 0),
            Background = Hex(bg),
            Foreground = Brushes.White,
            BorderBrush = Hex("#4B647D"),
            BorderThickness = new Thickness(1),
            Cursor = System.Windows.Input.Cursors.Hand,
            FontWeight = primary ? FontWeights.Bold : FontWeights.Normal
        };
        return btn;
    }

    public static TextBlock CreateHeaderTitle(string text)
    {
        return new TextBlock
        {
            Text = text,
            FontSize = 20,
            FontWeight = FontWeights.Bold,
            Foreground = Brushes.Khaki,
            TextWrapping = TextWrapping.Wrap
        };
    }

    public static TextBlock CreateSubText(string text, string colorHex = "#C8D6E5", double fontSize = 12)
    {
        return new TextBlock
        {
            Text = text,
            FontSize = fontSize,
            Foreground = Hex(colorHex),
            TextWrapping = TextWrapping.Wrap,
            Margin = new Thickness(0, 4, 0, 8)
        };
    }

    public static string? PickFolder(string title, string initialPath)
    {
        var dlg = new Microsoft.Win32.OpenFolderDialog
        {
            Title = title,
            Multiselect = false
        };
        if (!string.IsNullOrWhiteSpace(initialPath) && System.IO.Directory.Exists(initialPath))
            dlg.InitialDirectory = initialPath;
        return dlg.ShowDialog() == true ? dlg.FolderName : null;
    }
}
