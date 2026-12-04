using System.Collections.Generic;
using AiGodBridge.Core.Markers;
using BepInEx.Logging;
using UnityEngine;
using UnityEngine.UI;

namespace AiGodBridge.Game.Markers;

// Draws the markers of MarkerService.Store on one screen-space canvas, once per frame.
//
// Canvas order: the canvas copies the render mode, camera, sorting layer and plane distance of
// the game's windows canvas (CanvasMain.canvas_windows) and takes the sorting order one below the
// lowest of the windows and main UI canvases. The world is drawn by cameras and sprites, so any
// canvas is above it. Windows, popups and tooltips sit above our canvas.
public sealed class MarkerRenderer : MonoBehaviour
{
    private const float ReferenceHeight = 1080f;
    private const float LabelLift = 14f;

    private readonly Dictionary<long, MarkerView> _views = new Dictionary<long, MarkerView>();
    private readonly Stack<MarkerView>[] _pools =
    {
        new Stack<MarkerView>(), new Stack<MarkerView>(), new Stack<MarkerView>(),
    };
    private readonly List<long> _scratch = new List<long>();

    private Canvas? _canvas;
    private CanvasScaler? _scaler;
    private Canvas? _boundTo;
    private int _layer;
    private int _version = -1;
    private Font? _fallbackFont;

    internal ManualLogSource? Log { get; set; }

    private void Awake()
    {
        var go = MarkerView.NewObject("MarkerCanvas", transform, 5);
        _canvas = go.AddComponent<Canvas>();
        _canvas.renderMode = RenderMode.ScreenSpaceOverlay;
        _canvas.sortingOrder = 0;
        _scaler = go.AddComponent<CanvasScaler>();
        _scaler.uiScaleMode = CanvasScaler.ScaleMode.ConstantPixelSize;
        _canvas.enabled = false;
    }

    private void Update()
    {
        var store = MarkerService.Store;
        var now = MarkerService.Now;
        store.Expire(now);
        if (store.Count == 0)
        {
            Idle();
            return;
        }

        var world = WorldGuard.LoadedWorld();
        var camera = world?.camera;
        if (world == null || camera == null)
        {
            // A new world is loading or none exists: markers do not carry over.
            store.Clear(now);
            Idle();
            return;
        }

        BindCanvas();
        _canvas!.enabled = true;
        var canvasCamera = _canvas.renderMode == RenderMode.ScreenSpaceCamera ? _canvas.worldCamera : null;
        var canvasOrigin = canvasCamera != null ? canvasCamera.pixelRect.position : Vector2.zero;
        var viewport = camera.pixelRect;
        var scale = Mathf.Max(0.5f, camera.pixelHeight / ReferenceHeight);
        _scaler!.scaleFactor = scale;
        _canvas.scaleFactor = scale;
        Reconcile(store);
        var screenWidth = camera.pixelWidth / scale;
        var screenHeight = camera.pixelHeight / scale;
        var unitsPerTile = camera.pixelHeight / (2f * camera.orthographicSize) / scale;
        var mainUiHidden = global::Config.ui_main_hidden;
        var radius = SigilGeometry.Radius(unitsPerTile);
        _scratch.Clear();
        var active = store.Active;
        for (var i = 0; i < active.Count; i++)
        {
            var marker = active[i];
            if (!_views.TryGetValue(marker.Id, out var view))
                continue;
            if (!TryAnchor(world, marker.Request, out var anchor, out var head))
            {
                _scratch.Add(marker.Id);
                continue;
            }

            var screenPoint = camera.WorldToScreenPoint(marker.Kind == MarkerKind.Bubble ? head : anchor);
            var x = (screenPoint.x - viewport.x) / scale;
            var y = (screenPoint.y - viewport.y) / scale;
            var visible = screenPoint.z >= 0f
                && MarkerKinds.IsVisible(marker.Kind, mainUiHidden)
                && (marker.Kind == MarkerKind.Bubble
                    ? BubbleLayout.OverlapsViewport(x, y, view.Width, view.Height, screenWidth, screenHeight)
                    : ViewTest.Overlaps(x, y,
                        marker.Kind == MarkerKind.Sigil ? radius * 1.8f : view.Width / 2f,
                        marker.Kind == MarkerKind.Sigil ? radius * 1.8f : view.Height / 2f,
                        screenWidth, screenHeight));
            view.SetActive(visible);
            if (!visible)
                continue;

            view.RefreshSprites();
            view.SetViewportOrigin((viewport.position - canvasOrigin) / scale);
            var elapsed = now - marker.StartedAt;
            var alpha = marker.AlphaAt(now);
            switch (marker.Kind)
            {
                case MarkerKind.Sigil:
                    view.PlaceSigil(x, y, radius, elapsed, alpha);
                    break;
                case MarkerKind.Label:
                    view.PlaceLabel(x, y, marker.Request.ActorId.HasValue ? LabelLift + view.Height / 2f : 0f, alpha);
                    break;
                default:
                    view.PlaceBubble(x, y, screenWidth, screenHeight, alpha);
                    break;
            }
        }

        // The actor died or went away: its markers go with it.
        foreach (var id in _scratch)
            store.TryRemove(id);
    }

    private void OnDestroy()
    {
        if (ReferenceEquals(MarkerService.Renderer, this))
            MarkerService.Renderer = null;
        Log?.LogWarning("AiGodBridge markers: renderer destroyed");
    }

    private void Idle()
    {
        if (_views.Count > 0)
            Reconcile(MarkerService.Store);
        if (_canvas != null)
            _canvas.enabled = false;
    }

    // Anchor on the ground and the head position (bubbles). False when an actor is gone.
    private static bool TryAnchor(global::MapBox world, MarkerRequest request, out Vector3 ground, out Vector3 head)
    {
        if (request.ActorId is long id)
        {
            var actor = world.units.get(id);
            if (actor == null || !actor.isAlive())
            {
                ground = head = default;
                return false;
            }

            ground = actor.cur_transform_position;
            head = actor.getHeadOffsetPositionForFunRendering();
            return true;
        }

        // A tile's center, as the game positions things on a tile (WorldTile.posV3).
        ground = head = new Vector3(request.X!.Value + 0.5f, request.Y!.Value + 0.5f, 0f);
        return true;
    }

    private void Reconcile(MarkerStore store)
    {
        if (_version == store.Version && _views.Count == store.Count)
            return;
        _version = store.Version;

        _scratch.Clear();
        foreach (var pair in _views)
        {
            if (!store.Contains(pair.Key))
                _scratch.Add(pair.Key);
        }

        foreach (var id in _scratch)
        {
            var view = _views[id];
            _views.Remove(id);
            view.SetActive(false);
            _pools[(int)view.Kind].Push(view);
        }

        _scratch.Clear();
        var font = GameFont();
        var active = store.Active;
        for (var i = 0; i < active.Count; i++)
        {
            var marker = active[i];
            if (_views.ContainsKey(marker.Id))
                continue;
            var pool = _pools[(int)marker.Kind];
            var view = pool.Count > 0 ? pool.Pop() : new MarkerView(marker.Kind, _canvas!.transform, _layer);
            view.SetActive(true);
            view.Configure(marker.Request, font);
            view.Root.transform.SetAsLastSibling();
            _views[marker.Id] = view;
        }
    }

    // The game's own UI font: LocalizedTextManager.current_font is what LocalizedText gives every
    // translated Text in the game, tooltips and nameplates included. It follows the chosen language.
    private Font GameFont()
    {
        var manager = global::LocalizedTextManager.instance;
        if (manager != null && manager.initiated)
        {
            var font = global::LocalizedTextManager.current_font;
            if (font != null)
                return font;
        }

        if (_fallbackFont == null)
            _fallbackFont = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
        return _fallbackFont;
    }

    private void BindCanvas()
    {
        var main = global::CanvasMain.instance;
        var windows = main == null ? null : main.canvas_windows;
        if (windows == null)
        {
            _boundTo = null;
            return;
        }
        if (_boundTo == windows && _canvas!.renderMode == windows.renderMode
            && (windows.renderMode != RenderMode.ScreenSpaceCamera || _canvas.worldCamera == windows.worldCamera))
            return;
        _boundTo = windows;
        var lowest = windows.sortingOrder;
        if (main!.canvas_ui != null)
            lowest = Mathf.Min(lowest, main.canvas_ui.sortingOrder);

        _canvas!.renderMode = windows.renderMode;
        if (windows.renderMode == RenderMode.ScreenSpaceCamera)
        {
            _canvas.worldCamera = windows.worldCamera;
            _canvas.planeDistance = windows.planeDistance;
        }

        _canvas.sortingLayerID = windows.sortingLayerID;
        _canvas.sortingOrder = lowest - 1;
        _layer = windows.gameObject.layer;
        SetLayer(_canvas.transform, _layer);
        Log?.LogInfo($"AiGodBridge markers: canvas {windows.renderMode}, sorting order {_canvas.sortingOrder}");
    }

    private static void SetLayer(Transform root, int layer)
    {
        root.gameObject.layer = layer;
        for (var i = 0; i < root.childCount; i++)
            SetLayer(root.GetChild(i), layer);
    }
}
