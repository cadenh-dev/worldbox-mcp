using System;

namespace AiGodBridge.Core.Markers;

public enum MarkerKind
{
    Sigil,
    Label,
    Bubble,
}

public static class MarkerKinds
{
    // Order matches the enum. These are the strings of CONTRACTS.md 2.11.
    public static readonly string[] Names = { "sigil", "label", "bubble" };

    public static string NameOf(MarkerKind kind) => Names[(int)kind];

    public static MarkerKind Parse(string name)
    {
        var index = Array.IndexOf(Names, name);
        if (index < 0)
            throw new ArgumentException("unknown marker kind: " + name, nameof(name));
        return (MarkerKind)index;
    }

    // Labels stand in for UI text, so the clean plate (Config.ui_main_hidden) hides them.
    // Sigils and speech bubbles are content and stay visible.
    public static bool HidesWithMainUi(MarkerKind kind) => kind == MarkerKind.Label;

    public static bool IsVisible(MarkerKind kind, bool mainUiHidden) =>
        !(mainUiHidden && HidesWithMainUi(kind));

    public static bool NeedsText(MarkerKind kind) => kind != MarkerKind.Sigil;
}
