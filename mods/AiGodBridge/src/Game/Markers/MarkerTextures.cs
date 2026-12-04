using AiGodBridge.Core.Markers;
using UnityEngine;

namespace AiGodBridge.Game.Markers;

// The sprites for every marker. Built once from the masks in Core and shared by all views.
internal static class MarkerTextures
{
    public const int RingSize = 128;
    public const float RingThickness = 8f;
    public const int GlowSize = 64;
    public const int BoxSize = 48;
    public const float BoxRadius = 16f;
    public const int TailWidth = 20;
    public const int TailHeight = 11;

    private static readonly Texture2D?[] Textures = new Texture2D?[4];
    private static Sprite? _ring;
    private static Sprite? _glow;
    private static Sprite? _box;
    private static Sprite? _tail;

    public static Sprite Ring
    {
        get
        {
            EnsureBuilt();
            return _ring!;
        }
    }

    public static Sprite Glow
    {
        get
        {
            EnsureBuilt();
            return _glow!;
        }
    }

    // 9-slice: set Image.type to Sliced.
    public static Sprite Box
    {
        get
        {
            EnsureBuilt();
            return _box!;
        }
    }

    // Tip at the bottom.
    public static Sprite Tail
    {
        get
        {
            EnsureBuilt();
            return _tail!;
        }
    }

    public static int Generation { get; private set; }

    public static void EnsureBuilt()
    {
        // Unity's null check: the sprite is gone if something unloaded its texture.
        if (_ring != null && _glow != null && _box != null && _tail != null
            && Textures[0] != null && Textures[1] != null && Textures[2] != null && Textures[3] != null)
            return;

        Generation++;
        UnityEngine.Object.Destroy(_ring);
        UnityEngine.Object.Destroy(_glow);
        UnityEngine.Object.Destroy(_box);
        UnityEngine.Object.Destroy(_tail);
        foreach (var texture in Textures)
            UnityEngine.Object.Destroy(texture);

        _ring = Make(0, ShapeMath.Ring(RingSize, RingThickness), RingSize, RingSize, Vector4.zero);
        _glow = Make(1, ShapeMath.Glow(GlowSize), GlowSize, GlowSize, Vector4.zero);
        var border = new Vector4(BoxRadius, BoxRadius, BoxRadius, BoxRadius);
        _box = Make(2, ShapeMath.RoundedBox(BoxSize, BoxRadius), BoxSize, BoxSize, border);
        _tail = Make(3, ShapeMath.Tail(TailWidth, TailHeight), TailWidth, TailHeight, Vector4.zero);
    }

    private static Sprite Make(int slot, byte[] mask, int width, int height, Vector4 border)
    {
        var pixels = new Color32[mask.Length];
        for (var i = 0; i < mask.Length; i++)
            pixels[i] = new Color32(255, 255, 255, mask[i]);

        var texture = new Texture2D(width, height, TextureFormat.RGBA32, false)
        {
            filterMode = FilterMode.Bilinear,
            wrapMode = TextureWrapMode.Clamp,
            hideFlags = HideFlags.HideAndDontSave,
        };
        Textures[slot] = texture;
        texture.SetPixels32(pixels);
        texture.Apply(false, true);
        var sprite = Sprite.Create(texture, new Rect(0, 0, width, height), new Vector2(0.5f, 0.5f),
            100f, 0, SpriteMeshType.FullRect, border);
        sprite.hideFlags = HideFlags.HideAndDontSave;
        return sprite;
    }
}
