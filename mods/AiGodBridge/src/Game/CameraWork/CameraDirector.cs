using AiGodBridge.Core.CameraWork;
using AiGodBridge.Game.Ui;
using UnityEngine;

namespace AiGodBridge.Game.CameraWork;

// Apply the pose after MapBox.Update, before MoveCamera.LateUpdate reads visible bounds.
[DefaultExecutionOrder(-100)]
internal sealed class CameraDirector : MonoBehaviour
{
    public static CameraDirector? Instance { get; private set; }

    private global::MapBox? _world;
    private int _worldGeneration;
    private Tween? _tween;
    private double _moveStarted;
    private global::Actor? _actor;
    private long _actorId;
    private float? _followZoom;
    private Shake? _shake;
    private double _shakeStarted;
    private uint _shakeSeed;
    private Transform? _shakenTransform;
    private Vector3 _appliedShakeOffset;

    private static double Now => Time.realtimeSinceStartupAsDouble;

    private void Awake() => Instance = this;

    private void OnDestroy()
    {
        RemoveShake();
        if (Instance == this)
            Instance = null;
    }

    public static CameraDirector Require(global::MapBox world)
    {
        var director = Instance;
        if (director == null || world.move_camera == null || world.camera == null)
            throw new WorldRejection("GAME_REJECTED", "camera unavailable");
        director.Bind(world);
        return director;
    }

    // Show a small border around the map, so the power bar and screen edges do not cover it.
    private const float FitMargin = 1.05f;

    public float LimitZoom(float zoom) => CameraFraming.LimitZoom(zoom,
        global::MoveCamera.ORTHOGRAPHIC_SIZE_MIN, _world!.move_camera.orthographic_size_max, FitZoom());

    public float FitZoom() => Mathf.Max(global::MoveCamera.ORTHOGRAPHIC_SIZE_MIN,
        CameraFraming.FitZoom(global::MapBox.width, global::MapBox.height, _world!.camera.aspect, FitMargin));

    public CameraPose ReadPose()
    {
        var world = _world!;
        var cameraTransform = world.move_camera.transform;
        var position = cameraTransform.position;
        if (cameraTransform == _shakenTransform)
            position -= _appliedShakeOffset;
        return new CameraPose(position.x, position.y, world.camera.orthographicSize);
    }

    public long? FollowActorId
    {
        get
        {
            if (_actor != null)
                return CameraFraming.IsFollowTarget(_actorId, LivingActorId(_actor)) ? _actorId : null;
            return LivingActorId(global::MoveCamera.getFocusUnit());
        }
    }

    private static long? LivingActorId(global::Actor? actor) =>
        actor != null && actor.isAlive() ? actor.getID() : null;

    public bool Moving => _tween != null;

    public void Move(CameraPose end, float duration, Ease ease)
    {
        YieldMotion();
        TakeControl();
        if (duration == 0f)
        {
            ApplyPose(end);
            return;
        }

        _tween = new Tween(ReadPose(), end, duration, ease);
        _moveStarted = Now;
    }

    public void Follow(global::Actor actor, float? zoom)
    {
        // The director follows with its own smoothing and never calls MoveCamera.focusOnAndFollow,
        // which would clear Config.ui_main_hidden. Re-apply the clean plate through g11 anyway
        // (CONTRACTS 2.10) in case anything on this path cleared the game flag.
        var cleanPlate = global::Config.ui_main_hidden && CleanPlate.Active;
        YieldMotion();
        TakeControl();
        _actor = actor;
        _actorId = actor.getID();
        _followZoom = zoom;

        if (cleanPlate)
            UiState.SetMainHidden(true);
    }

    public void Stop()
    {
        YieldMotion();
        TakeControl();
        _shake = null;
    }

    public void StartShake(float strength, float duration)
    {
        RemoveShake();
        _shake = strength > 0f && duration > 0f ? new Shake(unchecked(++_shakeSeed), strength, duration) : null;
        _shakeStarted = Now;
    }

    internal void YieldMotion()
    {
        _tween = null;
        _actor = null;
        _followZoom = null;
    }

    internal void RemoveShake()
    {
        // Keep any movement that has happened since the shake was applied.
        if (_shakenTransform != null)
            _shakenTransform.position -= _appliedShakeOffset;
        _shakenTransform = null;
    }

    private void Bind(global::MapBox? world)
    {
        var generation = global::MapBox.current_world_seed_id;
        if (world == _world && generation == _worldGeneration)
            return;
        RemoveShake();
        YieldMotion();
        _shake = null;
        _world = world;
        _worldGeneration = generation;
    }

    private void TakeControl()
    {
        RemoveShake();
        global::MoveCamera.clearFocusUnitOnly();
        var world = _world!;
        world.move_camera.setTargetZoom(world.camera.orthographicSize);
        // Discard motion left over from an earlier drag or camera hotkey.
        world.move_camera._move_velocity = Vector2.zero;
    }

    private void LateUpdate()
    {
        if (_tween == null && _actor == null && _shake == null)
            return;

        RemoveShake();
        var world = WorldGuard.LoadedWorld();
        Bind(world);
        if (world == null || world.move_camera == null || world.camera == null)
            return;

        // The drag flag can stay set while controls are locked and still cancel camera motion.
        if (global::MoveCamera.camera_drag_run || global::InputHelpers.touchCount > 0
            || global::MoveCamera.hasFocusUnit() || global::ControllableUnit.isControllingUnit())
            YieldMotion();

        var now = Now;
        if (_tween != null)
        {
            var elapsed = now - _moveStarted;
            ApplyPose(_tween.At(elapsed));
            if (elapsed >= _tween.Duration)
                _tween = null;
        }
        else if (_actor != null)
        {
            if (!CameraFraming.IsFollowTarget(_actorId, LivingActorId(_actor)))
            {
                YieldMotion();
            }
            else
            {
                var pose = ReadPose();
                var target = _actor.current_position;
                var end = new CameraPose(target.x, target.y, _followZoom ?? pose.Zoom);
                ApplyPose(pose.LerpTo(end, CameraFraming.FollowFactor(Time.unscaledDeltaTime)));
            }
        }

        if (_shake != null)
            ApplyShake(now - _shakeStarted, world.move_camera.transform, world.camera.orthographicSize);
    }

    private void ApplyPose(CameraPose pose)
    {
        var world = _world!;
        var mover = world.move_camera;
        var position = mover.transform.position;
        mover.transform.position = new Vector3(pose.X, pose.Y, position.z);

        // Sync both zoom values so the next native update does not interpolate a second time.
        mover.setTargetZoom(pose.Zoom);
        if (world.camera.orthographicSize != pose.Zoom)
        {
            world.camera.orthographicSize = pose.Zoom;
            world.setZoomOrthographic(pose.Zoom);
        }
    }

    private void ApplyShake(double elapsed, Transform cameraTransform, float zoom)
    {
        if (elapsed >= _shake!.Duration)
        {
            _shake = null;
            return;
        }

        var offset = _shake.At(elapsed);
        var scale = zoom * 0.05f;
        var position = cameraTransform.position;
        var shakenPosition = position + new Vector3(offset.X * scale, offset.Y * scale, 0f);
        cameraTransform.position = shakenPosition;
        _appliedShakeOffset = shakenPosition - position;
        _shakenTransform = cameraTransform;
    }
}
