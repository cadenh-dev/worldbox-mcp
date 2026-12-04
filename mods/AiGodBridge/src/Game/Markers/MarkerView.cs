using AiGodBridge.Core.Markers;
using UnityEngine;
using UnityEngine.UI;

namespace AiGodBridge.Game.Markers;

// The UI objects of one marker. Views are pooled per kind and reused, so showing a marker
// builds nothing once the pool has warmed up.
internal sealed class MarkerView
{
    private const float LabelFontSize = 18f;
    private const float BubbleFontSize = 15f;
    private const float BorderWidth = 2f;
    private const float MinBoxSize = 2f * MarkerTextures.BoxRadius;
    private static readonly Color BubbleFill = new Color(0.97f, 0.96f, 0.92f, 1f);
    private static readonly Color BubbleText = new Color(0.1f, 0.1f, 0.12f, 1f);
    private static readonly Color OutlineColor = new Color(0f, 0f, 0f, 0.9f);

    private readonly CanvasGroup _group;
    private readonly RectTransform _rect;

    private RectTransform? _ring;
    private RectTransform? _glow;
    private RectTransform? _wave;
    private Image? _waveImage;
    private Color _waveColor;

    private Text? _text;
    private RectTransform? _textRect;
    private Image? _borderImage;
    private Image? _fillImage;
    private RectTransform? _tailBorder;
    private RectTransform? _tailFill;

    private float _width;
    private float _height;
    private int _textureGeneration;
    private bool _active = true;

    public MarkerView(MarkerKind kind, Transform canvas, int layer)
    {
        Kind = kind;
        Root = NewObject("Marker " + MarkerKinds.NameOf(kind), canvas, layer);
        _rect = (RectTransform)Root.transform;
        _rect.anchorMin = Vector2.zero;
        _rect.anchorMax = Vector2.zero;
        _group = Root.AddComponent<CanvasGroup>();
        _group.interactable = false;
        _group.blocksRaycasts = false;
        switch (kind)
        {
            case MarkerKind.Sigil:
                BuildSigil(layer);
                break;
            case MarkerKind.Label:
                BuildLabel(layer);
                break;
            default:
                BuildBubble(layer);
                break;
        }
    }

    public MarkerKind Kind { get; }
    public GameObject Root { get; }
    private Vector2 _viewportOrigin;
    public void SetViewportOrigin(Vector2 origin) => _viewportOrigin = origin;
    public float HalfWidth => _width / 2f;
    public float HalfHeight => _height / 2f;
    public float Height => _height;

    public static GameObject NewObject(string name, Transform parent, int layer)
    {
        var go = new GameObject(name, typeof(RectTransform)) { layer = layer };
        go.transform.SetParent(parent, false);
        return go;
    }

    public void SetActive(bool active)
    {
        if (_active == active)
            return;
        _active = active;
        Root.SetActive(active);
    }

    public void RefreshSprites()
    {
        if (Kind == MarkerKind.Label)
            return;
        MarkerTextures.EnsureBuilt();
        if (_textureGeneration == MarkerTextures.Generation)
            return;
        _textureGeneration = MarkerTextures.Generation;
        if (Kind == MarkerKind.Sigil)
        {
            _ring!.GetComponent<Image>().sprite = MarkerTextures.Ring;
            _waveImage!.sprite = MarkerTextures.Ring;
            _glow!.GetComponent<Image>().sprite = MarkerTextures.Glow;
        }
        else
        {
            _borderImage!.sprite = _fillImage!.sprite = MarkerTextures.Box;
            _tailBorder!.GetComponent<Image>().sprite = MarkerTextures.Tail;
            _tailFill!.GetComponent<Image>().sprite = MarkerTextures.Tail;
        }
    }

    public void Configure(MarkerRequest request, Font font)
    {
        var color = ToColor(request.Rgb);
        switch (Kind)
        {
            case MarkerKind.Sigil:
                ConfigureSigil(color);
                break;
            case MarkerKind.Label:
                _text!.font = font;
                _text.color = color;
                MeasureLabel(request.Text!);
                break;
            default:
                _text!.font = font;
                _borderImage!.color = color;
                _tailBorder!.GetComponent<Image>().color = color;
                MeasureBubble(request.Text!);
                break;
        }
    }

    // Sigil: `radius` in canvas units, `elapsed` seconds since the marker started.
    public void PlaceSigil(float x, float y, float radius, double elapsed, float alpha)
    {
        _rect.anchoredPosition = _viewportOrigin + new Vector2(x, y);
        _group.alpha = alpha;
        var diameter = new Vector2(radius * 2f, radius * 2f);
        _glow!.sizeDelta = diameter;
        _ring!.sizeDelta = diameter;
        _wave!.sizeDelta = diameter;
        var breath = SigilPulse.BreathScale(elapsed);
        _ring.localScale = new Vector3(breath, breath, 1f);
        var wave = SigilPulse.WaveScale(elapsed);
        _wave.localScale = new Vector3(wave, wave, 1f);
        var color = _waveColor;
        color.a = SigilPulse.WaveAlpha(elapsed);
        _waveImage!.color = color;
    }

    // Label: centered on (x, y), lifted by `lift` units.
    public void PlaceLabel(float x, float y, float lift, float alpha)
    {
        _rect.anchoredPosition = _viewportOrigin + new Vector2(x, y + lift);
        _group.alpha = alpha;
    }

    public void PlaceBubble(float anchorX, float anchorY, float screenWidth, float screenHeight, float alpha)
    {
        var place = BubbleLayout.Place(anchorX, anchorY, _width, _height, screenWidth, screenHeight);
        _rect.anchoredPosition = _viewportOrigin + new Vector2(place.Left, place.Bottom);
        _group.alpha = alpha;
        var flip = place.TailDown ? 1f : -1f;
        var baseY = place.TailDown ? 0f : _height;
        var inward = place.TailDown ? BorderWidth : -BorderWidth;
        _tailBorder!.anchoredPosition = new Vector2(place.TailX, baseY);
        _tailBorder.localScale = new Vector3(1f, flip, 1f);
        _tailFill!.anchoredPosition = new Vector2(place.TailX, baseY + inward);
        _tailFill.localScale = new Vector3(1f, flip, 1f);
    }

    private static Color ToColor(int rgb) =>
        new Color32((byte)(rgb >> 16), (byte)(rgb >> 8), (byte)rgb, 255);

    private static Image NewImage(string name, Transform parent, int layer, Sprite sprite, bool sliced)
    {
        var go = NewObject(name, parent, layer);
        var image = go.AddComponent<Image>();
        image.sprite = sprite;
        image.type = sliced ? Image.Type.Sliced : Image.Type.Simple;
        image.raycastTarget = false;
        var rect = (RectTransform)go.transform;
        rect.anchorMin = new Vector2(0.5f, 0.5f);
        rect.anchorMax = new Vector2(0.5f, 0.5f);
        rect.anchoredPosition = Vector2.zero;
        return image;
    }

    private static Text NewText(string name, Transform parent, int layer, float fontSize)
    {
        var go = NewObject(name, parent, layer);
        var text = go.AddComponent<Text>();
        text.raycastTarget = false;
        text.supportRichText = false;
        text.alignment = TextAnchor.MiddleCenter;
        text.verticalOverflow = VerticalWrapMode.Overflow;
        text.fontSize = (int)fontSize;
        return text;
    }

    private void BuildSigil(int layer)
    {
        _rect.sizeDelta = Vector2.zero;
        _glow = (RectTransform)NewImage("Glow", Root.transform, layer, MarkerTextures.Glow, false).transform;
        _ring = (RectTransform)NewImage("Ring", Root.transform, layer, MarkerTextures.Ring, false).transform;
        _waveImage = NewImage("Wave", Root.transform, layer, MarkerTextures.Ring, false);
        _wave = (RectTransform)_waveImage.transform;
    }

    private void ConfigureSigil(Color color)
    {
        var glow = _glow!.GetComponent<Image>();
        glow.color = new Color(color.r, color.g, color.b, 0.3f);
        _ring!.GetComponent<Image>().color = color;
        _waveColor = color;
        _waveImage!.color = color;
    }

    private void BuildLabel(int layer)
    {
        _rect.pivot = new Vector2(0.5f, 0.5f);
        _text = NewText("Text", Root.transform, layer, LabelFontSize);
        _textRect = (RectTransform)_text.transform;
        _textRect.anchorMin = Vector2.zero;
        _textRect.anchorMax = Vector2.one;
        _textRect.offsetMin = Vector2.zero;
        _textRect.offsetMax = Vector2.zero;
        var outline = _text.gameObject.AddComponent<Outline>();
        outline.effectColor = OutlineColor;
        outline.effectDistance = new Vector2(1.5f, -1.5f);
        outline.useGraphicAlpha = true;
    }

    private void BuildBubble(int layer)
    {
        _rect.pivot = Vector2.zero;
        _borderImage = NewImage("Border", Root.transform, layer, MarkerTextures.Box, true);
        Stretch((RectTransform)_borderImage.transform, 0f);
        _tailBorder = NewTail("TailBorder", layer, 1f);
        _fillImage = NewImage("Fill", Root.transform, layer, MarkerTextures.Box, true);
        _fillImage.color = BubbleFill;
        Stretch((RectTransform)_fillImage.transform, BorderWidth);
        _tailFill = NewTail("TailFill", layer, 1f);
        _tailFill.GetComponent<Image>().color = BubbleFill;
        _tailFill.sizeDelta = new Vector2(MarkerTextures.TailWidth - 2f * BorderWidth, MarkerTextures.TailHeight);

        _text = NewText("Text", Root.transform, layer, BubbleFontSize);
        _text.color = BubbleText;
        _textRect = (RectTransform)_text.transform;
        _textRect.anchorMin = Vector2.zero;
        _textRect.anchorMax = Vector2.zero;
        _textRect.pivot = new Vector2(0.5f, 0.5f);
    }

    private RectTransform NewTail(string name, int layer, float scale)
    {
        var image = NewImage(name, Root.transform, layer, MarkerTextures.Tail, false);
        var rect = (RectTransform)image.transform;
        rect.anchorMin = Vector2.zero;
        rect.anchorMax = Vector2.zero;
        rect.pivot = new Vector2(0.5f, 1f);
        rect.sizeDelta = new Vector2(MarkerTextures.TailWidth, MarkerTextures.TailHeight);
        rect.localScale = new Vector3(1f, scale, 1f);
        return rect;
    }

    private static void Stretch(RectTransform rect, float inset)
    {
        rect.anchorMin = Vector2.zero;
        rect.anchorMax = Vector2.one;
        rect.offsetMin = new Vector2(inset, inset);
        rect.offsetMax = new Vector2(-inset, -inset);
    }

    private void MeasureLabel(string value)
    {
        var size = MeasureText(value, BubbleLayout.MaxWidth);
        _width = size.x;
        _height = size.y;
        _rect.sizeDelta = size;
    }

    private void MeasureBubble(string value)
    {
        var natural = MeasureNaturalWidth(value);
        var boxWidth = Mathf.Max(MinBoxSize, BubbleLayout.BoxWidth(natural + 2f));
        var textWidth = boxWidth - 2f * BubbleLayout.Padding;
        _text!.horizontalOverflow = HorizontalWrapMode.Wrap;
        _textRect!.sizeDelta = new Vector2(textWidth, 0f);
        var textHeight = _text.preferredHeight;
        _textRect.sizeDelta = new Vector2(textWidth, textHeight);
        _width = boxWidth;
        _height = Mathf.Max(MinBoxSize, textHeight + 2f * BubbleLayout.Padding);
        _rect.sizeDelta = new Vector2(_width, _height);
        _textRect.anchoredPosition = new Vector2(_width / 2f, _height / 2f);
    }

    private float MeasureNaturalWidth(string value)
    {
        // Unwrapped width, so the box can shrink around short text.
        _text!.text = value;
        _text.horizontalOverflow = HorizontalWrapMode.Overflow;
        return _text.preferredWidth;
    }

    private Vector2 MeasureText(string value, float maxWidth)
    {
        var natural = MeasureNaturalWidth(value);
        var width = Mathf.Min(natural + 2f, maxWidth);
        _text!.horizontalOverflow = HorizontalWrapMode.Wrap;
        _rect.sizeDelta = new Vector2(width, 0f);
        return new Vector2(width, _text.preferredHeight);
    }
}
