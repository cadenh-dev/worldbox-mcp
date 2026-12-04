using System;

namespace AiGodBridge.Core.CameraWork;

internal static class CameraFraming
{
    private const double FollowResponse = 8.0;
    public const float MinTileCoordinate = -0.5f;

    public static float MaxTileCoordinate(int size) => size - 0.5f;

    public static bool IsOnMap(float coordinate, int size) =>
        coordinate >= MinTileCoordinate && coordinate <= MaxTileCoordinate(size);

    // WorldBox can reuse the same Actor object for a different actor.
    public static bool IsFollowTarget(long followedId, long? livingActorId) =>
        followedId == livingActorId;

    /// <summary>
    /// Share of the remaining distance a follow camera covers in one frame. It is frame-rate
    /// independent: two frames of dt/2 compose to one frame of dt.
    /// </summary>
    public static float FollowFactor(double seconds) =>
        (float)(1.0 - Math.Exp(-FollowResponse * Math.Max(0.0, seconds)));

    /// <summary>
    /// Orthographic size that shows a whole width x height map in a viewport with this aspect
    /// (width / height). The margin leaves a border around the map (1 = edge to edge).
    /// For wide maps at viewport aspects below about 0.48 with a 5% margin, the result can
    /// exceed orthographic_size_max. The game's zoom update clamps it back.
    /// </summary>
    public static float FitZoom(int width, int height, float aspect, float margin = 1f)
    {
        if (!(aspect > 0f))
            aspect = 1f;
        return Math.Max(height / 2f, width / (2f * aspect)) * margin;
    }

    /// <summary>
    /// Keep a requested zoom between the closest zoom and the farthest the camera may use.
    /// The farthest is the game's own limit, or the fit-world zoom when that is larger, so
    /// fit_world is never refused.
    /// </summary>
    public static float LimitZoom(float zoom, float min, float gameMax, float fit) =>
        Math.Min(Math.Max(gameMax, fit), Math.Max(min, zoom));
}
