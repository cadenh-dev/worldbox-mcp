using System;

namespace AiGodBridge.Core.CameraWork;

internal static class CameraFraming
{
    private const double FollowResponse = 8.0;

    public static float FollowFactor(double seconds) =>
        (float)(1.0 - Math.Exp(-FollowResponse * Math.Max(0.0, seconds)));

    public static float FitZoom(int width, int height, float aspect) =>
        Math.Max(height / 2f, width / (2f * aspect));
}
